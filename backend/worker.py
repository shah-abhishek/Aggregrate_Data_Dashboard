from __future__ import annotations

import hashlib
import logging
from datetime import datetime

import asyncpg
from arq import cron, func
from minio.error import S3Error

from app.db import ensure_db_schema
from app.dld_ingest import DLD_SOURCE_BUCKET, DLD_ENDPOINTS, sync_all_dld_endpoints
from app.ingest import backfill_embeddings_for_object, process_csv_object, process_csv_object_stage_only
from app.minio_client import create_minio_client
from app.queue import redis_settings
from app.settings import settings
from app.training import export_training_dataset


async def purge_expired_memory(ctx: dict) -> dict:
    """Delete user_memory rows whose expires_at has passed.

    Runs daily via cron.  Expired entries are already filtered at read-time,
    but this job physically removes them to reclaim storage and honour the
    data-retention promise made to users.
    """
    conn = await asyncpg.connect(settings.postgres_dsn)
    try:
        result = await conn.execute(
            "DELETE FROM user_memory WHERE expires_at IS NOT NULL AND expires_at < now()"
        )
        deleted = int(result.split()[-1]) if result else 0
    finally:
        await conn.close()

    logger.info("purge_expired_memory deleted=%s", deleted)
    return {"status": "ok", "deleted": deleted}


logger = logging.getLogger(__name__)


def _job_id_for(function_name: str, bucket: str, object_key: str) -> str:
    raw = f"{function_name}:{bucket}:{object_key}".encode("utf-8", errors="ignore")
    return f"ingest:{hashlib.sha1(raw).hexdigest()}"


def _normalize_etag(etag: str | None) -> str | None:
    if etag is None:
        return None
    return etag.strip().strip('"').lower() or None


def _normalize_last_modified(value: datetime | None) -> int | None:
    if value is None:
        return None
    return int(value.timestamp())


async def _load_progress_for_prefix(bucket: str, prefix: str) -> dict[str, dict]:
    conn = await asyncpg.connect(settings.postgres_dsn)
    try:
        if prefix:
            rows = await conn.fetch(
                """
                SELECT source_object_key, status, source_etag, source_last_modified
                FROM ingestion_progress
                WHERE source_bucket = $1
                  AND source_object_key LIKE $2
                """,
                bucket,
                f"{prefix}%",
            )
        else:
            rows = await conn.fetch(
                """
                SELECT source_object_key, status, source_etag, source_last_modified
                FROM ingestion_progress
                WHERE source_bucket = $1
                """,
                bucket,
            )
    finally:
        await conn.close()

    out: dict[str, dict] = {}
    for row in rows:
        out[row["source_object_key"]] = {
            "status": str(row["status"] or ""),
            "etag": _normalize_etag(row["source_etag"]),
            "last_modified_ts": _normalize_last_modified(row["source_last_modified"]),
        }
    return out


async def schedule_prefix_stage_then_embed(ctx: dict) -> dict:
    if not settings.cron_ingest_enabled:
        return {"status": "disabled"}

    redis = ctx.get("redis")
    if redis is None:
        raise RuntimeError("ARQ redis connection missing in worker context")

    bucket = settings.cron_ingest_bucket
    prefix = settings.cron_ingest_prefix
    suffix = settings.cron_ingest_suffix.strip().lower()

    scanned = 0
    matched = 0
    enqueued_stage = 0
    enqueued_embed = 0
    skipped_unchanged = 0

    try:
        client = create_minio_client()
        if not client.bucket_exists(bucket):
            logger.warning("cron_ingest_bucket_not_found bucket=%s", bucket)
            return {"status": "bucket_not_found", "bucket": bucket}

        progress_by_key = await _load_progress_for_prefix(bucket, prefix)

        for obj in client.list_objects(bucket, prefix=prefix, recursive=settings.cron_ingest_recursive):
            scanned += 1
            object_key = obj.object_name
            if suffix and not object_key.lower().endswith(suffix):
                continue
            matched += 1
            object_etag = _normalize_etag(getattr(obj, "etag", None))
            object_last_modified_ts = _normalize_last_modified(getattr(obj, "last_modified", None))
            progress = progress_by_key.get(object_key)
            if progress:
                status = progress.get("status", "")
                # Skip files already being processed or queued
                if status in ("stage_in_progress", "embedding_in_progress", "in_progress"):
                    skipped_unchanged += 1
                    continue
                if status == "completed":
                    same_etag = bool(object_etag and progress.get("etag") == object_etag)
                    same_last_modified = bool(
                        object_last_modified_ts is not None
                        and progress.get("last_modified_ts") == object_last_modified_ts
                    )
                    if same_etag or same_last_modified:
                        skipped_unchanged += 1
                        continue

            stage_job = await redis.enqueue_job(
                "process_csv_object_stage_only",
                bucket,
                object_key,
                _job_id=_job_id_for("process_csv_object_stage_only", bucket, object_key),
            )
            if stage_job is not None:
                enqueued_stage += 1

            embed_job = await redis.enqueue_job(
                "backfill_embeddings_for_object",
                bucket,
                object_key,
                _job_id=_job_id_for("backfill_embeddings_for_object", bucket, object_key),
            )
            if embed_job is not None:
                enqueued_embed += 1
    except S3Error as exc:
        logger.exception(
            "cron_ingest_minio_error code=%s message=%s bucket=%s prefix=%s",
            exc.code,
            exc.message,
            bucket,
            prefix,
        )
        raise
    except ValueError:
        logger.exception("cron_ingest_minio_config_error bucket=%s prefix=%s", bucket, prefix)
        raise

    logger.info(
        "cron_ingest_scan_complete bucket=%s prefix=%s scanned=%s matched=%s skipped_unchanged=%s enqueued_stage=%s enqueued_embed=%s",
        bucket,
        prefix,
        scanned,
        matched,
        skipped_unchanged,
        enqueued_stage,
        enqueued_embed,
    )
    return {
        "status": "ok",
        "bucket": bucket,
        "prefix": prefix,
        "suffix": settings.cron_ingest_suffix,
        "scanned": scanned,
        "matched": matched,
        "skipped_unchanged": skipped_unchanged,
        "enqueued_stage": enqueued_stage,
        "enqueued_embed": enqueued_embed,
    }


async def sync_dld_data(ctx: dict) -> dict:
    """Fetch all DLD open-data endpoints (yesterday → today) and stage for RAG.

    After staging, enqueues a ``backfill_embeddings_for_object`` job per
    endpoint that produced new records — same embedding pipeline as CSV ingest.
    """
    if not settings.dld_cron_enabled:
        return {"status": "disabled"}

    redis = ctx.get("redis")
    if redis is None:
        raise RuntimeError("ARQ redis connection missing in worker context")

    all_stats = await sync_all_dld_endpoints()

    # Always check for un-embedded rows, not just newly-staged ones.
    # Previous embedding runs may have been interrupted or the job dedup
    # window may have prevented re-enqueue while rows were still pending.
    conn = await asyncpg.connect(settings.postgres_dsn)
    try:
        for ep in DLD_ENDPOINTS:
            ep_stats = all_stats.get(ep.name, {})
            has_new = ep_stats.get("staged", 0) > 0
            # Check if there are un-embedded raw rows for this endpoint
            pending = await conn.fetchval(
                "SELECT EXISTS("
                "  SELECT 1 FROM rag_documents_raw rr"
                "  LEFT JOIN rag_documents rd"
                "    ON rd.source_bucket = rr.source_bucket"
                "   AND rd.source_object_key = rr.source_object_key"
                "   AND rd.row_hash = rr.row_hash"
                "   AND rd.chunk_index = rr.chunk_index"
                "  WHERE rr.source_bucket = $1"
                "    AND rr.source_object_key = $2"
                "    AND rd.id IS NULL"
                "  LIMIT 1"
                ")",
                DLD_SOURCE_BUCKET,
                ep.source_object_key,
            )
            if has_new or pending:
                embed_job = await redis.enqueue_job(
                    "backfill_embeddings_for_object",
                    DLD_SOURCE_BUCKET,
                    ep.source_object_key,
                    _job_id=_job_id_for(
                        "backfill_embeddings_for_object",
                        DLD_SOURCE_BUCKET,
                        ep.source_object_key,
                    ),
                )
                logger.info(
                    "dld_embed_enqueued endpoint=%s job_id=%s new_staged=%s pending=%s",
                    ep.name,
                    getattr(embed_job, "job_id", None),
                    has_new,
                    pending,
                )
            else:
                logger.info("dld_no_pending_rows endpoint=%s skipping embed", ep.name)
    finally:
        await conn.close()

    return {"status": "ok", "endpoints": all_stats}


async def _worker_startup(ctx: dict) -> None:
    _ = ctx
    await ensure_db_schema()


class WorkerSettings:
    functions = [
        func(process_csv_object, timeout=settings.worker_stage_timeout_seconds),
        func(process_csv_object_stage_only, timeout=settings.worker_stage_timeout_seconds),
        func(backfill_embeddings_for_object, timeout=settings.worker_embed_timeout_seconds),
        func(sync_dld_data, timeout=settings.worker_dld_sync_timeout_seconds),
        schedule_prefix_stage_then_embed,
        export_training_dataset,
        purge_expired_memory,
    ]
    cron_jobs = [
        cron(
            schedule_prefix_stage_then_embed,
            hour=settings.cron_ingest_hour,
            minute=settings.cron_ingest_minute,
            second=0,
        ),
        # BE-WORK-05: daily purge of expired user_memory entries (runs at 02:00)
        cron(
            purge_expired_memory,
            hour=2,
            minute=0,
            second=0,
        ),
    ] + (
        [
            cron(
                export_training_dataset,
                weekday=settings.training_cron_day_of_week,
                hour=settings.training_cron_hour,
                minute=0,
                second=0,
            ),
        ]
        if settings.training_cron_enabled
        else []
    ) + (
        [
            cron(
                sync_dld_data,
                hour=settings.dld_cron_hour,
                minute=settings.dld_cron_minute,
                second=0,
            ),
        ]
        if settings.dld_cron_enabled
        else []
    )
    redis_settings = redis_settings()
    on_startup = _worker_startup
    # CSV ingestion does network I/O (MinIO, DB, embeddings) and can exceed
    # ARQ defaults on larger files, so keep concurrency conservative and allow
    # longer per-job runtime.
    max_jobs = 1
    job_timeout = max(60, settings.worker_job_timeout_seconds)
    # Reduce result retention so embedding jobs can be re-enqueued sooner
    # (default 3600s blocks re-enqueue for 1 hour after completion)
    keep_result = 60
