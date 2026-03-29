from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import socket
import threading
import time
import uuid
from datetime import datetime
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import asyncpg
from fastapi import APIRouter, HTTPException
from minio.error import S3Error
from sqlalchemy import select

from app import ckan
from app.config import settings
from app.db import JobsSessionLocal
from app.downloader import download_with_resume, is_csv_resource, safe_name, short_url_hash
from app.minio_client import create_minio_client
from app.models import DownloadJob
from app.schemas import (
    AddSourceLinksRequest,
    DatasetDetailResponse,
    DatasetListResponse,
    DatasetSummary,
    JobStatusResponse,
    ResourceInfo,
    StartDownloadRequest,
    StartDownloadResponse,
)
from app.settings import settings as runtime_settings


router = APIRouter(tags=["dubaipulse"])
logger = logging.getLogger(__name__)

_worker_stop_event = threading.Event()
_worker_thread: threading.Thread | None = None
_next_source_sync_run_ts: float | None = None


def _now() -> datetime:
    return datetime.utcnow()


def _extract_csv_links_from_markdown(markdown_path: str) -> list[str]:
    try:
        with open(markdown_path, "r", encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return []

    matches = re.findall(r"https?://[^\s<>\"]+?\.csv(?:\?[^\s<>\"]*)?", text, flags=re.IGNORECASE)
    links: list[str] = []
    for match in matches:
        cleaned = match.rstrip(".,;)]|")
        if cleaned not in links:
            links.append(cleaned)
    return links


def _is_supported_source_url(link: str) -> bool:
    cleaned = (link or "").strip()
    if not cleaned:
        return False
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"}:
        return False
    return ".csv" in cleaned.lower()


def _derive_source_name(url: str) -> str:
    parsed = urlparse(url)
    name = os.path.basename(parsed.path or "").strip()
    if name.lower().endswith(".csv"):
        name = name[:-4]
    return safe_name(name, fallback="dataset")


def _build_source_minio_object_key(url: str) -> str:
    name = _derive_source_name(url)
    suffix = short_url_hash(url)
    filename = f"{name}__{suffix}.csv"
    prefix = settings.minio_prefix.strip("/")
    source_prefix = "sources"
    if prefix:
        return f"{prefix}/{source_prefix}/{filename}"
    return f"{source_prefix}/{filename}"


def _build_source_minio_object_key_for_date(url: str, dt: datetime) -> str:
    date_folder = dt.strftime("%d-%m-%Y")
    name = _derive_source_name(url)
    suffix = short_url_hash(url)
    filename = f"{name}__{suffix}.csv"
    prefix = settings.minio_prefix.strip("/")
    source_prefix = f"sources/{date_folder}"
    if prefix:
        return f"{prefix}/{source_prefix}/{filename}"
    return f"{source_prefix}/{filename}"


def _normalize_etag(value: str | None) -> str | None:
    if not value:
        return None
    normalized = value.strip().strip('"').strip("'")
    return normalized.lower() or None


def _build_remote_signature(etag: str | None, last_modified: str | None, content_length: int | None) -> str | None:
    parts = [etag or "", (last_modified or "").strip(), "" if content_length is None else str(content_length)]
    if not any(parts):
        return None
    return "|".join(parts)


def _probe_source_headers(url: str) -> tuple[str | None, str | None, int | None]:
    headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) CSVSyncBot/1.0",
        "Accept": "text/csv,text/plain,application/octet-stream,*/*",
    }

    def _run_probe(method: str, include_range: bool) -> tuple[str | None, str | None, int | None]:
        request_headers = dict(headers)
        if include_range:
            request_headers["Range"] = "bytes=0-0"
        request = Request(url=url, headers=request_headers, method=method)
        with urlopen(request, timeout=30) as response:
            etag = _normalize_etag(response.headers.get("ETag"))
            last_modified = (response.headers.get("Last-Modified") or "").strip() or None
            length_raw = response.headers.get("Content-Length")
            try:
                content_length = int(length_raw) if length_raw else None
            except ValueError:
                content_length = None
            return etag, last_modified, content_length

    try:
        return _run_probe("HEAD", include_range=False)
    except HTTPError as exc:
        if exc.code in {405, 501}:
            return _run_probe("GET", include_range=True)
        if exc.code in {401, 403}:
            return None, None, None
        raise
    except (URLError, TimeoutError, socket.timeout):
        return None, None, None


def _command_affected_rows(tag: str) -> int:
    try:
        return int(tag.rsplit(" ", 1)[-1])
    except Exception:
        return 0


async def _ensure_postgres_sources_table(conn: asyncpg.Connection) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS dubaipulse_download_sources (
            id BIGSERIAL PRIMARY KEY,
            source_url TEXT NOT NULL UNIQUE,
            source_name TEXT,
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            minio_object_key TEXT,
            remote_etag TEXT,
            remote_last_modified TEXT,
            remote_content_length BIGINT,
            last_signature TEXT,
            last_status TEXT,
            last_error TEXT,
            last_checked_at TIMESTAMPTZ,
            last_downloaded_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX IF NOT EXISTS dubaipulse_download_sources_active_idx
        ON dubaipulse_download_sources (is_active, updated_at DESC);
        """
    )


async def _upsert_source_links_postgres_async(
    links: list[str], *, activate: bool, deactivate_missing: bool
) -> dict[str, int | list[str]]:
    unique_links: list[str] = []
    invalid: list[str] = []
    for raw in links:
        value = str(raw or "").strip()
        if not value:
            continue
        if value in unique_links:
            continue
        if not _is_supported_source_url(value):
            invalid.append(value)
            continue
        unique_links.append(value)

    conn = await asyncpg.connect(runtime_settings.postgres_dsn)
    try:
        await _ensure_postgres_sources_table(conn)
        existing_rows = await conn.fetch("SELECT source_url, is_active FROM dubaipulse_download_sources")
        existing_by_url = {str(row["source_url"]): bool(row["is_active"]) for row in existing_rows}

        inserted = 0
        reactivated = 0
        updated = 0

        for link in unique_links:
            existed = link in existing_by_url
            was_active = existing_by_url.get(link, False)
            await conn.execute(
                """
                INSERT INTO dubaipulse_download_sources
                    (source_url, source_name, is_active, minio_object_key, created_at, updated_at)
                VALUES ($1, $2, TRUE, $3, now(), now())
                ON CONFLICT (source_url) DO UPDATE
                SET source_name = EXCLUDED.source_name,
                    is_active = CASE
                        WHEN $4::boolean THEN TRUE
                        ELSE dubaipulse_download_sources.is_active
                    END,
                    minio_object_key = COALESCE(dubaipulse_download_sources.minio_object_key, EXCLUDED.minio_object_key),
                    updated_at = now()
                """,
                link,
                _derive_source_name(link),
                _build_source_minio_object_key(link),
                activate,
            )
            if not existed:
                inserted += 1
            else:
                updated += 1
                if activate and not was_active:
                    reactivated += 1

        deactivated = 0
        valid_links = unique_links
        if links:
            if deactivate_missing:
                tag = await conn.execute(
                    """
                    UPDATE dubaipulse_download_sources
                    SET is_active = FALSE, updated_at = now()
                    WHERE is_active = TRUE
                      AND source_url <> ALL($1::text[])
                    """,
                    valid_links,
                )
                deactivated = _command_affected_rows(tag)
        elif deactivate_missing:
            tag = await conn.execute(
                """
                UPDATE dubaipulse_download_sources
                SET is_active = FALSE, updated_at = now()
                WHERE is_active = TRUE
                """,
            )
            deactivated = _command_affected_rows(tag)

        return {
            "received": len(links),
            "accepted": len(unique_links),
            "inserted": inserted,
            "updated": updated,
            "reactivated": reactivated,
            "deactivated": deactivated,
            "invalid_count": len(invalid),
            "invalid_links": invalid,
        }
    finally:
        await conn.close()


def _upsert_source_links_postgres(
    links: list[str], *, activate: bool = True, deactivate_missing: bool = False
) -> dict[str, int | list[str]]:
    try:
        return asyncio.run(
            _upsert_source_links_postgres_async(links, activate=activate, deactivate_missing=deactivate_missing)
        )
    except Exception as exc:
        logger.exception("postgres_source_links_upsert_failed error=%s", exc)
        raise


def _sync_sources_from_markdown() -> dict[str, int | list[str]]:
    links = _extract_csv_links_from_markdown(settings.source_links_file)
    result = _upsert_source_links_postgres(links, activate=True, deactivate_missing=True)
    return {
        "links_found": len(links),
        "inserted": int(result.get("inserted", 0)),
        "updated": int(result.get("updated", 0)),
        "reactivated": int(result.get("reactivated", 0)),
        "deactivated": int(result.get("deactivated", 0)),
        "invalid_count": int(result.get("invalid_count", 0)),
    }


async def _sync_sources_from_markdown_async() -> dict[str, int | list[str]]:
    links = _extract_csv_links_from_markdown(settings.source_links_file)
    result = await _upsert_source_links_postgres_async(links, activate=True, deactivate_missing=True)
    return {
        "links_found": len(links),
        "inserted": int(result.get("inserted", 0)),
        "updated": int(result.get("updated", 0)),
        "reactivated": int(result.get("reactivated", 0)),
        "deactivated": int(result.get("deactivated", 0)),
        "invalid_count": int(result.get("invalid_count", 0)),
    }


async def _startup_sync_sources_task() -> None:
    try:
        await _sync_sources_from_markdown_async()
    except Exception as exc:
        logger.exception("startup_source_sync_failed error=%s", exc)


async def _upsert_source_state_postgres_async(
    *,
    source_url: str,
    source_name: str | None = None,
    is_active: bool | None = None,
    minio_object_key: str | None = None,
    remote_etag: str | None = None,
    remote_last_modified: str | None = None,
    remote_content_length: int | None = None,
    last_signature: str | None = None,
    last_status: str | None = None,
    last_error: str | None = None,
    last_checked_at: datetime | None = None,
    last_downloaded_at: datetime | None = None,
) -> None:
    conn = await asyncpg.connect(runtime_settings.postgres_dsn)
    try:
        await _ensure_postgres_sources_table(conn)
        await conn.execute(
            """
            INSERT INTO dubaipulse_download_sources (
                source_url, source_name, is_active, minio_object_key,
                remote_etag, remote_last_modified, remote_content_length,
                last_signature, last_status, last_error, last_checked_at, last_downloaded_at,
                created_at, updated_at
            )
            VALUES (
                $1, $2, $3, $4,
                $5, $6, $7,
                $8, $9, $10, $11, $12,
                now(), now()
            )
            ON CONFLICT (source_url) DO UPDATE
            SET source_name = COALESCE(EXCLUDED.source_name, dubaipulse_download_sources.source_name),
                is_active = COALESCE(EXCLUDED.is_active, dubaipulse_download_sources.is_active),
                minio_object_key = COALESCE(EXCLUDED.minio_object_key, dubaipulse_download_sources.minio_object_key),
                remote_etag = COALESCE(EXCLUDED.remote_etag, dubaipulse_download_sources.remote_etag),
                remote_last_modified = COALESCE(EXCLUDED.remote_last_modified, dubaipulse_download_sources.remote_last_modified),
                remote_content_length = COALESCE(EXCLUDED.remote_content_length, dubaipulse_download_sources.remote_content_length),
                last_signature = COALESCE(EXCLUDED.last_signature, dubaipulse_download_sources.last_signature),
                last_status = COALESCE(EXCLUDED.last_status, dubaipulse_download_sources.last_status),
                last_error = EXCLUDED.last_error,
                last_checked_at = COALESCE(EXCLUDED.last_checked_at, dubaipulse_download_sources.last_checked_at),
                last_downloaded_at = COALESCE(EXCLUDED.last_downloaded_at, dubaipulse_download_sources.last_downloaded_at),
                updated_at = now()
            """,
            source_url,
            source_name,
            is_active,
            minio_object_key,
            remote_etag,
            remote_last_modified,
            remote_content_length,
            last_signature,
            last_status,
            last_error,
            last_checked_at,
            last_downloaded_at,
        )
    finally:
        await conn.close()


def _upsert_source_state_postgres(**kwargs) -> None:
    try:
        asyncio.run(_upsert_source_state_postgres_async(**kwargs))
    except Exception as exc:
        logger.exception("postgres_source_state_upsert_failed error=%s payload=%s", exc, kwargs)


async def _fetch_sources_postgres_async(active_only: bool = False) -> list[dict]:
    conn = await asyncpg.connect(runtime_settings.postgres_dsn)
    try:
        await _ensure_postgres_sources_table(conn)
        query = """
            SELECT
                id,
                source_url,
                source_name,
                is_active,
                minio_object_key,
                remote_etag,
                remote_last_modified,
                remote_content_length,
                last_signature,
                last_status,
                last_error,
                last_checked_at,
                last_downloaded_at,
                updated_at
            FROM dubaipulse_download_sources
        """
        params: list[object] = []
        if active_only:
            query += " WHERE is_active = TRUE"
        query += " ORDER BY id ASC"
        rows = await conn.fetch(query, *params)
        return [dict(row) for row in rows]
    finally:
        await conn.close()


def _fetch_sources_postgres(active_only: bool = False) -> list[dict]:
    return asyncio.run(_fetch_sources_postgres_async(active_only=active_only))


def _process_source_update(minio_client, source: dict) -> str:
    source_url = str(source.get("source_url") or "").strip()
    source_name = str(source.get("source_name") or _derive_source_name(source_url))
    is_active = bool(source.get("is_active", True))
    object_key = str(source.get("minio_object_key") or _build_source_minio_object_key(source_url))
    last_signature = str(source.get("last_signature") or "") or None
    checked_at = _now()
    try:
        remote_etag, remote_last_modified, remote_content_length = _probe_source_headers(source_url)
        remote_signature = _build_remote_signature(remote_etag, remote_last_modified, remote_content_length)
        if remote_signature and last_signature == remote_signature:
            _upsert_source_state_postgres(
                source_url=source_url,
                source_name=source_name,
                is_active=is_active,
                minio_object_key=object_key,
                remote_etag=remote_etag,
                remote_last_modified=remote_last_modified,
                remote_content_length=remote_content_length,
                last_signature=remote_signature,
                last_status="unchanged",
                last_error=None,
                last_checked_at=checked_at,
            )
            return "unchanged"

        temp_path = _build_temp_resource_path("sources", source_name or "source", source_url)
        dated_object_key = _build_source_minio_object_key_for_date(source_url, checked_at)
        status, _byte_count = download_with_resume(
            url=source_url,
            destination=temp_path,
            chunk_size=settings.chunk_size_bytes,
            retry_max=settings.retry_max,
        )

        if status != "ok":
            _upsert_source_state_postgres(
                source_url=source_url,
                source_name=source_name,
                is_active=is_active,
                minio_object_key=dated_object_key,
                remote_etag=remote_etag,
                remote_last_modified=remote_last_modified,
                remote_content_length=remote_content_length,
                last_signature=last_signature,
                last_status=status,
                last_error=f"download_failed:{status}",
                last_checked_at=checked_at,
            )
            return status

        file_size = os.path.getsize(temp_path)
        with open(temp_path, "rb") as file_obj:
            minio_client.put_object(
                settings.minio_bucket,
                dated_object_key,
                file_obj,
                length=file_size,
                content_type="text/csv",
            )
        os.remove(temp_path)
        part_path = f"{temp_path}.part"
        if os.path.exists(part_path):
            os.remove(part_path)

        downloaded_at = _now()
        _upsert_source_state_postgres(
            source_url=source_url,
            source_name=source_name,
            is_active=is_active,
            minio_object_key=dated_object_key,
            remote_etag=remote_etag,
            remote_last_modified=remote_last_modified,
            remote_content_length=remote_content_length,
            last_signature=remote_signature or f"size:{file_size}",
            last_status="downloaded",
            last_error=None,
            last_checked_at=checked_at,
            last_downloaded_at=downloaded_at,
        )
        return "downloaded"
    except Exception as exc:
        _upsert_source_state_postgres(
            source_url=source_url,
            source_name=source_name,
            is_active=is_active,
            minio_object_key=object_key,
            last_signature=last_signature,
            last_status="failed",
            last_error=str(exc),
            last_checked_at=checked_at,
        )
        return "failed"


def _run_daily_source_sync() -> dict[str, int]:
    try:
        minio_client = create_minio_client()
        if not minio_client.bucket_exists(settings.minio_bucket):
            minio_client.make_bucket(settings.minio_bucket)

        sources = _fetch_sources_postgres(active_only=True)

        downloaded = 0
        unchanged = 0
        failed = 0

        for source in sources:
            result = _process_source_update(minio_client, source)
            if result == "downloaded":
                downloaded += 1
            elif result == "unchanged":
                unchanged += 1
            else:
                failed += 1
            time.sleep(max(0, settings.throttle_ms) / 1000.0)

        return {
            "active_sources": len(sources),
            "downloaded": downloaded,
            "unchanged": unchanged,
            "failed": failed,
        }
    except Exception as exc:
        logger.exception("daily_source_sync_failed error=%s", exc)
        raise


def _seconds_until_next_sync(now_ts: float | None = None) -> float:
    current = datetime.fromtimestamp(now_ts if now_ts is not None else time.time())
    target = current.replace(
        hour=max(0, min(23, settings.source_sync_hour)),
        minute=max(0, min(59, settings.source_sync_minute)),
        second=0,
        microsecond=0,
    )
    if target <= current:
        target = datetime.fromtimestamp(target.timestamp() + 86400)
    return max(1.0, target.timestamp() - current.timestamp())


def _is_time_to_run_source_sync(now_ts: float) -> bool:
    global _next_source_sync_run_ts
    if _next_source_sync_run_ts is None:
        _next_source_sync_run_ts = now_ts + _seconds_until_next_sync(now_ts)
        return False
    return now_ts >= _next_source_sync_run_ts


def _mark_source_sync_completed(now_ts: float) -> None:
    global _next_source_sync_run_ts
    _next_source_sync_run_ts = now_ts + _seconds_until_next_sync(now_ts)


def _parse_manifest(manifest_json: str | None) -> list[dict]:
    if not manifest_json:
        return []
    try:
        data = json.loads(manifest_json)
        if isinstance(data, list):
            return data
    except json.JSONDecodeError:
        pass
    return []


def _manifest_counts(manifest: list[dict]) -> dict[str, int]:
    counts = {"ok": 0, "skip": 0, "forbidden": 0, "error": 0}
    for item in manifest:
        status = str(item.get("status") or "")
        if status == "ok":
            counts["ok"] += 1
        elif status == "skip":
            counts["skip"] += 1
        elif status.startswith("forbidden("):
            counts["forbidden"] += 1
        elif status.startswith("error"):
            counts["error"] += 1
    return counts


def _build_resource_filename(resource_name: str, url: str) -> str:
    safe_resource = safe_name(resource_name, fallback="resource")
    hash8 = short_url_hash(url)
    return f"{safe_resource}__{hash8}.csv"


def _build_temp_resource_path(dataset_name: str, resource_name: str, url: str) -> str:
    safe_dataset = safe_name(dataset_name, fallback="dataset")
    filename = _build_resource_filename(resource_name, url)
    return os.path.join(settings.download_dir, "_tmp", safe_dataset, filename)


def _build_minio_object_key(dataset_name: str, resource_name: str, url: str) -> str:
    safe_dataset = safe_name(dataset_name, fallback="dataset")
    filename = _build_resource_filename(resource_name, url)
    prefix = settings.minio_prefix.strip("/")
    if prefix:
        return f"{prefix}/{safe_dataset}/{filename}"
    return f"{safe_dataset}/{filename}"


def _job_manifest_path(job_id: str) -> str:
    folder = os.path.join(settings.download_dir, "_jobs", job_id)
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "manifest.json")


def _update_job(
    session,
    job_id: str,
    *,
    status: str | None = None,
    progress_bytes: int | None = None,
    progress_total: int | None = None,
    manifest_json: str | None = None,
    error: str | None = None,
) -> None:
    job = session.get(DownloadJob, job_id)
    if job is None:
        return
    if status is not None:
        job.status = status
    if progress_bytes is not None:
        job.progress_bytes = progress_bytes
    if progress_total is not None:
        job.progress_total = progress_total
    if manifest_json is not None:
        job.manifest_json = manifest_json
    job.error = error
    job.updated_at = _now()
    session.commit()


def _enqueue_download_job(
    session,
    dataset_id: str,
    overwrite: bool,
    only_formats: list[str],
) -> str:
    job_id = str(uuid.uuid4())
    job = DownloadJob(
        id=job_id,
        dataset_id=dataset_id,
        status="queued",
        created_at=_now(),
        updated_at=_now(),
        progress_bytes=0,
        progress_total=None,
        manifest_json="[]",
        error=None,
        overwrite=overwrite,
        only_formats_json=json.dumps(only_formats),
    )
    session.add(job)
    session.commit()
    return job_id


def _process_job(job_id: str) -> None:
    session = JobsSessionLocal()
    try:
        job = session.get(DownloadJob, job_id)
        if job is None:
            return

        _update_job(session, job_id, status="running", error=None)
        minio_client = create_minio_client()
        if not minio_client.bucket_exists(settings.minio_bucket):
            minio_client.make_bucket(settings.minio_bucket)

        dataset_id = job.dataset_id
        overwrite = bool(job.overwrite)
        try:
            only_formats = {
                str(item).strip().lower()
                for item in json.loads(job.only_formats_json or '["csv"]')
                if str(item).strip()
            }
        except json.JSONDecodeError:
            only_formats = {"csv"}
        if not only_formats:
            only_formats = {"csv"}

        response = ckan.package_show(dataset_id)
        dataset = response.get("result") or {}
        resources = dataset.get("resources") or []

        selected_resources: list[dict] = []
        for resource in resources:
            url = (resource.get("url") or "").strip()
            if not url:
                continue
            if not is_csv_resource(resource):
                continue
            if "csv" not in only_formats:
                continue
            selected_resources.append(resource)

        progress_total = 0
        has_total = False
        for resource in selected_resources:
            size_value = resource.get("size")
            if isinstance(size_value, int) and size_value > 0:
                progress_total += size_value
                has_total = True

        manifest: list[dict] = []
        progress_bytes = 0
        progress_since_flush = 0

        for resource in selected_resources:
            url = str(resource.get("url") or "").strip()
            resource_name = str(resource.get("name") or resource.get("id") or "resource")
            temp_path = _build_temp_resource_path(
                dataset.get("name") or dataset_id,
                resource_name,
                url,
            )
            object_key = _build_minio_object_key(dataset.get("name") or dataset_id, resource_name, url)
            minio_uri = f"minio://{settings.minio_bucket}/{object_key}"

            if overwrite:
                if os.path.exists(temp_path):
                    os.remove(temp_path)
                part_path = f"{temp_path}.part"
                if os.path.exists(part_path):
                    os.remove(part_path)
                try:
                    minio_client.remove_object(settings.minio_bucket, object_key)
                except S3Error:
                    pass
            else:
                try:
                    stat = minio_client.stat_object(settings.minio_bucket, object_key)
                    entry = {
                        "dataset_id": dataset_id,
                        "dataset_title": dataset.get("title"),
                        "resource_id": resource.get("id"),
                        "resource_name": resource_name,
                        "format": "csv",
                        "url": url,
                        "local_path": minio_uri,
                        "status": "skip",
                        "bytes": int(getattr(stat, "size", 0) or 0),
                    }
                    manifest.append(entry)
                    continue
                except S3Error as exc:
                    if exc.code not in {"NoSuchKey", "NoSuchObject", "NoSuchBucket"}:
                        raise

            if not overwrite and os.path.exists(temp_path):
                # Continue from partial local temp if previous run was interrupted.
                pass
            elif overwrite and os.path.exists(temp_path):
                os.remove(temp_path)
            elif overwrite:
                part_path = f"{temp_path}.part"
                if os.path.exists(part_path):
                    os.remove(part_path)

            def on_progress(increment: int) -> None:
                nonlocal progress_bytes, progress_since_flush
                progress_bytes += increment
                progress_since_flush += increment
                if progress_since_flush >= settings.chunk_size_bytes * 2:
                    _update_job(
                        session,
                        job_id,
                        progress_bytes=progress_bytes,
                        progress_total=progress_total if has_total else None,
                    )
                    progress_since_flush = 0

            status, byte_count = download_with_resume(
                url=url,
                destination=temp_path,
                chunk_size=settings.chunk_size_bytes,
                retry_max=settings.retry_max,
                progress_callback=on_progress,
            )

            if status == "ok":
                file_size = os.path.getsize(temp_path)
                with open(temp_path, "rb") as file_obj:
                    minio_client.put_object(
                        settings.minio_bucket,
                        object_key,
                        file_obj,
                        length=file_size,
                        content_type="text/csv",
                    )
                os.remove(temp_path)
                part_path = f"{temp_path}.part"
                if os.path.exists(part_path):
                    os.remove(part_path)
            else:
                file_size = byte_count

            entry = {
                "dataset_id": dataset_id,
                "dataset_title": dataset.get("title"),
                "resource_id": resource.get("id"),
                "resource_name": resource_name,
                "format": "csv",
                "url": url,
                "local_path": minio_uri,
                "status": status,
                "bytes": file_size,
            }
            manifest.append(entry)

            _update_job(
                session,
                job_id,
                progress_bytes=progress_bytes,
                progress_total=progress_total if has_total else None,
            )

            time.sleep(max(0, settings.throttle_ms) / 1000.0)

        manifest_text = json.dumps(manifest)
        _update_job(
            session,
            job_id,
            status="done",
            progress_bytes=progress_bytes,
            progress_total=progress_total if has_total else None,
            manifest_json=manifest_text,
            error=None,
        )

        manifest_path = _job_manifest_path(job_id)
        with open(manifest_path, "w", encoding="utf-8") as manifest_file:
            json.dump(manifest, manifest_file, indent=2)

    except Exception as exc:
        _update_job(session, job_id, status="failed", error=str(exc))
    finally:
        session.close()


def _worker_loop() -> None:
    while not _worker_stop_event.is_set():
        now_ts = time.time()
        if settings.source_sync_enabled and _is_time_to_run_source_sync(now_ts):
            try:
                _run_daily_source_sync()
            finally:
                _mark_source_sync_completed(time.time())

        session = JobsSessionLocal()
        try:
            queued_job = session.execute(
                select(DownloadJob)
                .where(DownloadJob.status == "queued")
                .order_by(DownloadJob.created_at.asc())
                .limit(1)
            ).scalar_one_or_none()

            if queued_job is None:
                time.sleep(1)
                continue

            _process_job(queued_job.id)
        except Exception:
            time.sleep(1)
        finally:
            session.close()

        time.sleep(1)


def start_download_worker() -> None:
    global _worker_thread
    if _worker_thread and _worker_thread.is_alive():
        return
    if settings.source_sync_enabled:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            _sync_sources_from_markdown()
        else:
            loop.create_task(_startup_sync_sources_task())
    _worker_stop_event.clear()
    _worker_thread = threading.Thread(target=_worker_loop, daemon=True, name="dubaipulse-worker")
    _worker_thread.start()


def stop_download_worker() -> None:
    _worker_stop_event.set()
    global _worker_thread
    if _worker_thread and _worker_thread.is_alive():
        _worker_thread.join(timeout=3)


@router.get("/dubaipulse/ckan/status")
def ckan_status() -> dict:
    try:
        return ckan.status_show()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/dubaipulse/ckan/datasets", response_model=DatasetListResponse)
def ckan_datasets(rows: int = 100, start: int = 0, q: str = "*:*") -> DatasetListResponse:
    safe_rows = max(1, min(rows, 1000))
    safe_start = max(0, start)
    try:
        payload = ckan.package_search(q=q, rows=safe_rows, start=safe_start)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    result = payload.get("result") or {}
    entries = []
    for dataset in result.get("results") or []:
        org = dataset.get("organization") or {}
        entries.append(
            DatasetSummary(
                name=dataset.get("name") or "",
                title=dataset.get("title"),
                organization=org.get("title") or org.get("name"),
                resource_count=len(dataset.get("resources") or []),
            )
        )

    return DatasetListResponse(
        count=int(result.get("count") or 0),
        start=safe_start,
        rows=safe_rows,
        datasets=entries,
    )


@router.get("/dubaipulse/ckan/datasets/{dataset_id}", response_model=DatasetDetailResponse)
def ckan_dataset_detail(dataset_id: str) -> DatasetDetailResponse:
    try:
        payload = ckan.package_show(dataset_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    dataset = payload.get("result") or {}
    org = dataset.get("organization") or {}

    resources: list[ResourceInfo] = []
    for resource in dataset.get("resources") or []:
        resources.append(
            ResourceInfo(
                id=resource.get("id"),
                name=resource.get("name"),
                format=resource.get("format"),
                url=resource.get("url"),
            )
        )

    return DatasetDetailResponse(
        name=dataset.get("name"),
        title=dataset.get("title"),
        notes=dataset.get("notes"),
        organization=org.get("title") or org.get("name"),
        resources=resources,
    )


@router.post("/dubaipulse/download/dataset/{dataset_id}", response_model=StartDownloadResponse)
def start_download_job(
    dataset_id: str,
    payload: StartDownloadRequest | None = None,
) -> StartDownloadResponse:
    body = payload or StartDownloadRequest()
    only_formats = [fmt.strip().lower() for fmt in body.only_formats if fmt.strip()]
    if not only_formats:
        only_formats = ["csv"]

    session = JobsSessionLocal()
    try:
        job_id = _enqueue_download_job(session, dataset_id, body.overwrite, only_formats)
    finally:
        session.close()

    return StartDownloadResponse(job_id=job_id, status="queued")


@router.post("/dubaipulse/download/all")
def start_download_all_jobs(
    payload: StartDownloadRequest | None = None,
    q: str = "*:*",
    rows: int = 100,
) -> dict:
    body = payload or StartDownloadRequest()
    only_formats = [fmt.strip().lower() for fmt in body.only_formats if fmt.strip()]
    if not only_formats:
        only_formats = ["csv"]

    safe_rows = max(1, min(rows, 1000))
    dataset_ids: list[str] = []
    start = 0

    try:
        while True:
            response = ckan.package_search(q=q, rows=safe_rows, start=start)
            result = response.get("result") or {}
            page = result.get("results") or []
            if not page:
                break

            for dataset in page:
                dataset_id = (dataset.get("name") or "").strip()
                if dataset_id:
                    dataset_ids.append(dataset_id)

            start += safe_rows
            if start >= int(result.get("count") or 0):
                break
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    job_ids: list[str] = []
    session = JobsSessionLocal()
    try:
        for dataset_id in dataset_ids:
            job_ids.append(_enqueue_download_job(session, dataset_id, body.overwrite, only_formats))
    finally:
        session.close()

    return {
        "status": "queued",
        "dataset_count": len(dataset_ids),
        "job_count": len(job_ids),
        "job_ids": job_ids,
    }


@router.get("/dubaipulse/download/jobs/{job_id}", response_model=JobStatusResponse)
def get_download_job(job_id: str) -> JobStatusResponse:
    session = JobsSessionLocal()
    try:
        job = session.get(DownloadJob, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")

        manifest = _parse_manifest(job.manifest_json)
        counts = _manifest_counts(manifest)

        return JobStatusResponse(
            id=job.id,
            dataset_id=job.dataset_id,
            status=job.status,
            created_at=job.created_at,
            updated_at=job.updated_at,
            progress_bytes=job.progress_bytes,
            progress_total=job.progress_total,
            manifest_counts=counts,
            error=job.error,
        )
    finally:
        session.close()


@router.get("/dubaipulse/download/jobs/{job_id}/manifest")
def get_download_manifest(job_id: str) -> list[dict]:
    session = JobsSessionLocal()
    try:
        job = session.get(DownloadJob, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        return _parse_manifest(job.manifest_json)
    finally:
        session.close()


@router.get("/dubaipulse/sources")
def list_download_sources(active_only: bool = False) -> list[dict]:
    try:
        sources = _fetch_sources_postgres(active_only=active_only)
        return [
            {
                "id": source.get("id"),
                "source_url": source.get("source_url"),
                "source_name": source.get("source_name"),
                "is_active": source.get("is_active"),
                "minio_object_key": source.get("minio_object_key"),
                "last_status": source.get("last_status"),
                "last_error": source.get("last_error"),
                "last_checked_at": source.get("last_checked_at"),
                "last_downloaded_at": source.get("last_downloaded_at"),
                "updated_at": source.get("updated_at"),
            }
            for source in sources
        ]
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/dubaipulse/sources/sync-links")
def sync_download_sources_table() -> dict[str, int | list[str]]:
    try:
        return _sync_sources_from_markdown()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/dubaipulse/sources/run-now")
def run_download_sources_now() -> dict[str, int]:
    return _run_daily_source_sync()


@router.post("/dubaipulse/sources/add")
def add_download_source_links(payload: AddSourceLinksRequest) -> dict[str, int | list[str]]:
    try:
        return _upsert_source_links_postgres(payload.links, activate=payload.activate, deactivate_missing=False)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Proactive ARQ Worker — market-event driven agent
# ---------------------------------------------------------------------------

async def proactive_analysis(
    ctx: dict,
    event_type: str,
    source_key: str,
    event_data: dict | None = None,
) -> dict:
    """
    ARQ background worker that wakes the agentic pipeline when new
    market data arrives (triggered by POST /api/webhooks/market-events).

    Steps:
    1. Connect to Postgres.
    2. Load all user_memory_profiles.
    3. For each user whose tracked_entities overlap the event source,
       invoke the LangGraph agent with a tailored market-alert question.
    4. Store the checkpoint and log results.
    """
    from app.agent.graph import get_graph
    from app.agent.state import AgentState
    from app.agent.memory_loader import store_checkpoint
    import uuid as _uuid

    event_data = event_data or {}
    logger.info(
        "proactive_analysis_start event_type=%s source_key=%s",
        event_type,
        source_key,
    )

    conn = await asyncpg.connect(runtime_settings.postgres_dsn)
    try:
        profiles = await conn.fetch(
            """
            SELECT user_id, compressed_history, risk_tolerance_score, tracked_entities
            FROM user_memory_profiles
            WHERE tracked_entities IS NOT NULL
              AND jsonb_array_length(tracked_entities) > 0
            """
        )
    finally:
        await conn.close()

    if not profiles:
        logger.info("proactive_analysis_no_profiles_found event_type=%s", event_type)
        return {"processed": 0, "event_type": event_type}

    graph = get_graph()
    processed = 0
    errors = 0

    for profile_row in profiles:
        user_id = str(profile_row["user_id"])
        tracked_entities = profile_row["tracked_entities"] or []
        risk_score = float(profile_row["risk_tolerance_score"] or 0.5)

        # Simple heuristic: check if any tracked entity value appears in the source_key
        matched = any(
            str(e.get("value", e) if isinstance(e, dict) else e).lower() in source_key.lower()
            for e in tracked_entities
        )
        if not matched:
            continue

        thread_id = str(_uuid.uuid4())
        entity_labels = ", ".join(
            str(e.get("value", e)) if isinstance(e, dict) else str(e)
            for e in tracked_entities[:5]
        )
        question = (
            f"New market data has been published (source: {source_key}, event: {event_type}). "
            f"Based on this data, what are the profitability implications for my tracked "
            f"portfolio entities ({entity_labels})? Please provide a proactive risk assessment."
        )

        initial_state: AgentState = {
            "question": question,
            "conversation_id": None,
            "user_id": user_id,
            "user_profile": None,
            "memory_profile": {
                "user_id": user_id,
                "risk_tolerance_score": risk_score,
                "tracked_entities": tracked_entities,
                "compressed_history": profile_row["compressed_history"],
            },
            "history": [],
            "answer_style": "short_summary",
            "top_k": 6,
            "thread_id": thread_id,
            "reasoning_trace": [],
            "timings_ms": {},
            "db_pool": None,           # no pool in ARQ worker — retrieval uses direct connect
            "intent": "semantic",
            "context_rows": [],
            "counterfactual_questions": [],
            "counterfactual_contexts": [],
            "answer": "",
            "citations": [],
            "coverage": "none",
            "safe_notice": None,
            "guardrail_notice": None,
        }

        try:
            final_state: AgentState = await graph.ainvoke(initial_state)
            answer = final_state.get("answer", "")

            # Persist checkpoint
            conn2 = await asyncpg.connect(runtime_settings.postgres_dsn)
            try:
                await store_checkpoint(
                    conn2,
                    thread_id=thread_id,
                    conversation_id=None,
                    state_data=dict(final_state),
                )
            finally:
                await conn2.close()

            logger.info(
                "proactive_analysis_done user_id=%s thread_id=%s answer_chars=%d",
                user_id,
                thread_id,
                len(answer),
            )
            processed += 1
        except Exception as exc:
            logger.warning(
                "proactive_analysis_user_failed user_id=%s error=%s",
                user_id,
                exc,
            )
            errors += 1

    logger.info(
        "proactive_analysis_complete event_type=%s processed=%d errors=%d",
        event_type,
        processed,
        errors,
    )
    return {"processed": processed, "errors": errors, "event_type": event_type}
