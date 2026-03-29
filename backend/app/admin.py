from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import time
from datetime import date
from typing import AsyncGenerator, Literal

import asyncpg
from arq.connections import ArqRedis
from arq.jobs import Job
from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from minio.error import S3Error
from pydantic import BaseModel, Field

from app.minio_client import create_minio_client
from app.observability import metrics
from app.settings import settings


router = APIRouter(prefix="/api/admin", tags=["admin"])


class BackfillRequest(BaseModel):
    bucket: str = Field(min_length=1)
    prefix: str = ""
    suffix: str = ".csv"
    recursive: bool = True
    dry_run: bool = False
    max_files: int = Field(default=0, ge=0)


class IngestObjectRequest(BaseModel):
    bucket: str = Field(min_length=1)
    object_key: str = Field(min_length=1)
    mode: str = Field(default="full", pattern="^(full|stage_only|stage_then_embed)$")
    # dry_run only validates object access and does not enqueue.
    dry_run: bool = False


class EmbedObjectRequest(BaseModel):
    bucket: str = Field(min_length=1)
    object_key: str = Field(min_length=1)
    dry_run: bool = False
    force: bool = False


class CancelObjectRequest(BaseModel):
    bucket: str = Field(min_length=1)
    object_key: str = Field(min_length=1)
    mode: str = Field(default="all", pattern="^(all|full|stage_only|embed_only)$")
    dry_run: bool = False


def _verify_admin_token(provided: str | None) -> None:
    expected = settings.admin_api_token
    if not expected:
        raise HTTPException(status_code=503, detail="ADMIN_API_TOKEN is not configured")
    if provided != expected:
        raise HTTPException(status_code=401, detail="Invalid admin token")


def _job_id_for(function_name: str, bucket: str, object_key: str) -> str:
    raw = f"{function_name}:{bucket}:{object_key}".encode("utf-8", errors="ignore")
    return f"ingest:{hashlib.sha1(raw).hexdigest()}"


async def _enqueue_unique(
    redis: ArqRedis,
    function_name: str,
    bucket: str,
    object_key: str,
) -> bool:
    job = await redis.enqueue_job(
        function_name,
        bucket,
        object_key,
        _job_id=_job_id_for(function_name, bucket, object_key),
    )
    return job is not None


async def _abort_by_id(redis: ArqRedis, job_id: str) -> bool:
    from arq.constants import default_queue_name, job_key_prefix

    # For queued jobs (not yet picked up by a worker), job.abort() won't work
    # because it relies on the worker polling the abort flag during execution.
    # Instead, remove the job directly from the queue sorted-set and delete its key.
    removed_from_queue = await redis.zrem(default_queue_name, job_id)
    if removed_from_queue:
        await redis.delete(f"{job_key_prefix}{job_id}")
        return True

    # Job is in-progress — use the normal abort signal and wait briefly.
    job = Job(job_id, redis)
    try:
        return await job.abort(timeout=5)
    except Exception:
        return False


def _normalize_mode(mode: str) -> str:
    value = mode.strip().lower()
    if value not in {"full", "stage_only", "stage_then_embed"}:
        raise HTTPException(
            status_code=400,
            detail="mode must be one of: full, stage_only, stage_then_embed",
        )
    return value


async def _enqueue_for_mode(
    redis: ArqRedis,
    *,
    mode: str,
    bucket: str,
    object_key: str,
) -> tuple[int, int]:
    enqueued = 0
    duplicates = 0

    if mode == "full":
        queued = await _enqueue_unique(redis, "process_csv_object", bucket, object_key)
        enqueued += int(queued)
        duplicates += int(not queued)
        return enqueued, duplicates

    if mode == "stage_only":
        queued = await _enqueue_unique(redis, "process_csv_object_stage_only", bucket, object_key)
        enqueued += int(queued)
        duplicates += int(not queued)
        return enqueued, duplicates

    queued_stage = await _enqueue_unique(redis, "process_csv_object_stage_only", bucket, object_key)
    queued_embed = await _enqueue_unique(redis, "backfill_embeddings_for_object", bucket, object_key)
    enqueued += int(queued_stage) + int(queued_embed)
    duplicates += int(not queued_stage) + int(not queued_embed)
    return enqueued, duplicates


@router.post("/backfill")
async def backfill_existing_objects(
    payload: BackfillRequest,
    request: Request,
    x_admin_token: str | None = Header(default=None),
):
    _verify_admin_token(x_admin_token)

    redis: ArqRedis | None = getattr(request.app.state, "arq_redis", None)
    if redis is None:
        raise HTTPException(status_code=503, detail="Queue unavailable")

    scanned = 0
    matched = 0
    enqueued = 0
    suffix = payload.suffix.lower()

    try:
        client = create_minio_client()
        if not client.bucket_exists(payload.bucket):
            raise HTTPException(status_code=404, detail=f"Bucket not found: {payload.bucket}")

        for obj in client.list_objects(
            payload.bucket,
            prefix=payload.prefix,
            recursive=payload.recursive,
        ):
            scanned += 1
            name = obj.object_name
            if not name.lower().endswith(suffix):
                continue

            matched += 1
            if payload.max_files and matched > payload.max_files:
                break

            if not payload.dry_run:
                queued = await _enqueue_unique(redis, "process_csv_object", payload.bucket, name)
                if queued:
                    enqueued += 1
    except S3Error as exc:
        raise HTTPException(
            status_code=502,
            detail=f"MinIO error ({exc.code}): {exc.message}",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=f"MinIO config error: {exc}") from exc

    return {
        "bucket": payload.bucket,
        "prefix": payload.prefix,
        "suffix": payload.suffix,
        "dry_run": payload.dry_run,
        "scanned": scanned,
        "matched": matched if not payload.max_files else min(matched, payload.max_files),
        "enqueued": enqueued,
    }


@router.post("/backfill-csv")
async def backfill_from_csv_payload(
    request: Request,
    x_admin_token: str | None = Header(default=None),
    mode: str = Query(default="full"),
    default_bucket: str | None = Query(default=None),
    dry_run: bool = Query(default=False),
    max_rows: int = Query(default=0, ge=0),
):
    _verify_admin_token(x_admin_token)
    selected_mode = _normalize_mode(mode)

    redis: ArqRedis | None = getattr(request.app.state, "arq_redis", None)
    if redis is None:
        raise HTTPException(status_code=503, detail="Queue unavailable")

    raw = await request.body()
    if not raw:
        raise HTTPException(status_code=400, detail="CSV payload is empty")

    text = raw.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise HTTPException(status_code=400, detail="CSV header is missing")

    field_map = {name.strip().lower(): name for name in reader.fieldnames if name and name.strip()}
    bucket_col = field_map.get("bucket")
    key_col = field_map.get("object_key") or field_map.get("key") or field_map.get("file_key")

    if not key_col:
        raise HTTPException(
            status_code=400,
            detail="CSV must include one of these headers: object_key, key, file_key",
        )

    if not bucket_col and not default_bucket:
        raise HTTPException(
            status_code=400,
            detail="CSV missing 'bucket' column; provide ?default_bucket=<bucket>",
        )

    scanned = 0
    parsed = 0
    enqueued = 0
    duplicates = 0
    invalid_rows: list[dict[str, object]] = []

    for row_index, row in enumerate(reader, start=2):
        if max_rows and parsed >= max_rows:
            break

        scanned += 1
        bucket = (row.get(bucket_col) if bucket_col else default_bucket) or ""
        object_key = (row.get(key_col) or "").strip()
        bucket = bucket.strip()

        if not object_key:
            invalid_rows.append({"row": row_index, "error": "object_key is empty"})
            continue
        if not bucket:
            invalid_rows.append({"row": row_index, "error": "bucket is empty"})
            continue

        parsed += 1
        if dry_run:
            continue

        row_enqueued, row_duplicates = await _enqueue_for_mode(
            redis,
            mode=selected_mode,
            bucket=bucket,
            object_key=object_key,
        )
        enqueued += row_enqueued
        duplicates += row_duplicates

    return {
        "status": "validated" if dry_run else "accepted",
        "mode": selected_mode,
        "dry_run": dry_run,
        "max_rows": max_rows,
        "default_bucket": default_bucket,
        "scanned": scanned,
        "parsed": parsed,
        "enqueued": enqueued,
        "duplicates": duplicates,
        "invalid_rows": invalid_rows[:20],
    }


@router.post("/ingest-object")
async def ingest_single_object(
    payload: IngestObjectRequest,
    request: Request,
    x_admin_token: str | None = Header(default=None),
):
    _verify_admin_token(x_admin_token)

    redis: ArqRedis | None = getattr(request.app.state, "arq_redis", None)
    if redis is None:
        raise HTTPException(status_code=503, detail="Queue unavailable")

    try:
        client = create_minio_client()
        if not client.bucket_exists(payload.bucket):
            raise HTTPException(status_code=404, detail=f"Bucket not found: {payload.bucket}")
        client.stat_object(payload.bucket, payload.object_key)
    except S3Error as exc:
        if exc.code in {"NoSuchBucket", "NoSuchKey", "NoSuchObject"}:
            raise HTTPException(
                status_code=404,
                detail=f"Object not found: {payload.bucket}/{payload.object_key}",
            ) from exc
        raise HTTPException(
            status_code=502,
            detail=f"MinIO error ({exc.code}): {exc.message}",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=f"MinIO config error: {exc}") from exc

    if not payload.dry_run:
        _ = await _enqueue_for_mode(
            redis,
            mode=payload.mode,
            bucket=payload.bucket,
            object_key=payload.object_key,
        )

    return {
        "status": "accepted" if not payload.dry_run else "validated",
        "bucket": payload.bucket,
        "object_key": payload.object_key,
        "mode": payload.mode,
        "dry_run": payload.dry_run,
        "enqueued": not payload.dry_run,
    }


@router.post("/embed-object")
async def embed_single_object(
    payload: EmbedObjectRequest,
    request: Request,
    x_admin_token: str | None = Header(default=None),
):
    _verify_admin_token(x_admin_token)

    redis: ArqRedis | None = getattr(request.app.state, "arq_redis", None)
    if redis is None:
        raise HTTPException(status_code=503, detail="Queue unavailable")

    queued = False
    if not payload.dry_run:
        if payload.force:
            # Force mode bypasses deterministic job-id de-duplication.
            job = await redis.enqueue_job(
                "backfill_embeddings_for_object",
                payload.bucket,
                payload.object_key,
                _job_id=(
                    f"{_job_id_for('backfill_embeddings_for_object', payload.bucket, payload.object_key)}"
                    f":{int(time.time())}"
                ),
            )
            queued = job is not None
        else:
            queued = await _enqueue_unique(
                redis, "backfill_embeddings_for_object", payload.bucket, payload.object_key,
            )

    return {
        "status": (
            "accepted"
            if payload.dry_run
            else ("accepted" if queued else "duplicate_or_already_present")
        ),
        "bucket": payload.bucket,
        "object_key": payload.object_key,
        "dry_run": payload.dry_run,
        "force": payload.force,
        "enqueued": queued if not payload.dry_run else False,
    }


@router.post("/cancel-object")
async def cancel_object_jobs(
    payload: CancelObjectRequest,
    request: Request,
    x_admin_token: str | None = Header(default=None),
):
    _verify_admin_token(x_admin_token)

    redis: ArqRedis | None = getattr(request.app.state, "arq_redis", None)
    if redis is None:
        raise HTTPException(status_code=503, detail="Queue unavailable")

    targets: list[tuple[str, str]] = []
    if payload.mode in {"all", "full"}:
        targets.append(("process_csv_object", _job_id_for("process_csv_object", payload.bucket, payload.object_key)))
    if payload.mode in {"all", "stage_only"}:
        targets.append(
            (
                "process_csv_object_stage_only",
                _job_id_for("process_csv_object_stage_only", payload.bucket, payload.object_key),
            )
        )
    if payload.mode in {"all", "embed_only"}:
        targets.append(
            (
                "backfill_embeddings_for_object",
                _job_id_for("backfill_embeddings_for_object", payload.bucket, payload.object_key),
            )
        )

    cancelled: list[dict] = []
    if not payload.dry_run:
        for fn_name, job_id in targets:
            ok = await _abort_by_id(redis, job_id)
            cancelled.append({"function": fn_name, "job_id": job_id, "cancelled": ok})
    else:
        for fn_name, job_id in targets:
            cancelled.append({"function": fn_name, "job_id": job_id, "cancelled": False})

    any_cancelled = any(item["cancelled"] for item in cancelled)
    return {
        "status": "cancel_requested" if not payload.dry_run else "validated",
        "bucket": payload.bucket,
        "object_key": payload.object_key,
        "mode": payload.mode,
        "dry_run": payload.dry_run,
        "any_cancelled": any_cancelled,
        "jobs": cancelled,
    }


@router.get("/stats")
async def ingestion_stats(
    request: Request,
    x_admin_token: str | None = Header(default=None),
):
    _verify_admin_token(x_admin_token)

    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    try:
        async with pool.acquire() as conn:
            rag_total_documents = await conn.fetchval("SELECT count(*) FROM rag_documents")
            rag_with_embedding = await conn.fetchval(
                "SELECT count(embedding) FROM rag_documents"
            )
            rag_unique_sources = await conn.fetchval(
                """
                SELECT count(*) FROM (
                    SELECT DISTINCT source_bucket, source_object_key
                    FROM rag_documents
                    WHERE source_bucket IS NOT NULL
                      AND source_object_key IS NOT NULL
                ) AS source_pairs
                """
            )
            legacy_table_exists = await conn.fetchval(
                "SELECT to_regclass('public.documents') IS NOT NULL"
            )
            if legacy_table_exists:
                legacy_total_documents = await conn.fetchval("SELECT count(*) FROM documents")
                legacy_with_embedding = await conn.fetchval(
                    "SELECT count(embedding) FROM documents"
                )
            else:
                legacy_total_documents = 0
                legacy_with_embedding = 0

            progress_counts = await conn.fetch(
                """
                SELECT status, count(*) AS total
                FROM ingestion_progress
                GROUP BY status
                """
            )
            latest_checkpoints_rows = await conn.fetch(
                """
                SELECT
                    source_bucket,
                    source_object_key,
                    status,
                    last_processed_row,
                    rows_total_estimate,
                    updated_at,
                    error
                FROM ingestion_progress
                ORDER BY updated_at DESC
                LIMIT 20
                """
            )
    except (asyncpg.PostgresError, asyncio.TimeoutError) as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc

    by_status = {"in_progress": 0, "failed": 0, "completed": 0}
    for row in progress_counts:
        key = str(row["status"])
        if key in by_status:
            by_status[key] = int(row["total"] or 0)

    latest_checkpoints: list[dict] = []
    for row in latest_checkpoints_rows:
        latest_checkpoints.append(
            {
                "bucket": row["source_bucket"],
                "object_key": row["source_object_key"],
                "status": row["status"],
                "last_processed_row": int(row["last_processed_row"] or 0),
                "rows_total_estimate": (
                    int(row["rows_total_estimate"])
                    if row["rows_total_estimate"] is not None
                    else None
                ),
                "updated_at": row["updated_at"].isoformat() if row["updated_at"] else None,
                "error": row["error"],
            }
        )

    return {
        "documents_total": int(rag_total_documents or 0),
        "documents_with_embedding": int(rag_with_embedding or 0),
        "source_objects_indexed": int(rag_unique_sources or 0),
        "legacy_documents_total": int(legacy_total_documents or 0),
        "legacy_documents_with_embedding": int(legacy_with_embedding or 0),
        "ingestion_progress": {
            "in_progress": by_status["in_progress"],
            "failed": by_status["failed"],
            "completed": by_status["completed"],
            "latest_checkpoints": latest_checkpoints,
        },
    }


@router.get("/object-status")
async def object_status(
    bucket: str,
    object_key: str,
    request: Request,
    x_admin_token: str | None = Header(default=None),
):
    _verify_admin_token(x_admin_token)

    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    try:
        async with pool.acquire() as conn:
            embedded_rows = await conn.fetchval(
                """
                SELECT count(*)
                FROM rag_documents
                WHERE source_bucket = $1
                  AND source_object_key = $2
                """,
                bucket,
                object_key,
            )
            staged_rows = await conn.fetchval(
                """
                SELECT count(*)
                FROM rag_documents_raw
                WHERE source_bucket = $1
                  AND source_object_key = $2
                """,
                bucket,
                object_key,
            )
            progress = await conn.fetchrow(
                """
                SELECT
                    status,
                    last_processed_row,
                    rows_total_estimate,
                    error,
                    started_at,
                    updated_at
                FROM ingestion_progress
                WHERE source_bucket = $1
                  AND source_object_key = $2
                """,
                bucket,
                object_key,
            )
    except (asyncpg.PostgresError, asyncio.TimeoutError) as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc

    out = {
        "bucket": bucket,
        "object_key": object_key,
        "embedded_rows": int(embedded_rows or 0),
        "staged_rows": int(staged_rows or 0),
        "has_embeddings": int(embedded_rows or 0) > 0,
        "has_staged_rows": int(staged_rows or 0) > 0,
        "progress_found": progress is not None,
    }
    if progress is not None:
        out["progress"] = {
            "status": progress["status"],
            "last_processed_row": int(progress["last_processed_row"] or 0),
            "rows_total_estimate": (
                int(progress["rows_total_estimate"])
                if progress["rows_total_estimate"] is not None
                else None
            ),
            "error": progress["error"],
            "started_at": progress["started_at"].isoformat() if progress["started_at"] else None,
            "updated_at": progress["updated_at"].isoformat() if progress["updated_at"] else None,
        }
    else:
        out["progress"] = None

    return out


@router.get("/embed-progress/stream")
async def stream_embed_progress(
    request: Request,
    x_admin_token: str | None = Header(default=None),
    interval: float = Query(default=2.0, ge=0.5, le=30.0, description="Poll interval in seconds"),
):
    """
    SSE stream of live embedding progress.

    Each event contains:
    - active:    files currently being embedded (embedding_in_progress)
    - queued:    files staged but not yet started (staged)
    - summary:   total embedded chunks and overall counts

    Connect with:
        curl -N $API_BASE_URL/api/admin/embed-progress/stream \\
             -H "X-Admin-Token: $ADMIN_API_TOKEN"
    """
    _verify_admin_token(x_admin_token)

    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    async def _generate() -> AsyncGenerator[str, None]:
        while True:
            try:
                async with pool.acquire(timeout=10.0) as conn:
                    # Active embedding jobs
                    active_rows = await conn.fetch(
                        """
                        SELECT
                            source_bucket,
                            source_object_key,
                            last_processed_row,
                            rows_total_estimate,
                            started_at,
                            updated_at
                        FROM ingestion_progress
                        WHERE status IN ('embedding_in_progress', 'stage_in_progress', 'in_progress')
                        ORDER BY updated_at DESC
                        LIMIT 20
                        """
                    )
                    # Queued (staged, waiting for embedding)
                    queued_rows = await conn.fetch(
                        """
                        SELECT source_bucket, source_object_key, updated_at
                        FROM ingestion_progress
                        WHERE status = 'staged'
                        ORDER BY updated_at ASC
                        LIMIT 50
                        """
                    )
                    # Fast approximate counts (avoids full table scan on large tables)
                    total_embedded = await conn.fetchval(
                        "SELECT reltuples::bigint FROM pg_class WHERE relname = 'rag_documents'"
                    )
                    total_staged = await conn.fetchval(
                        "SELECT reltuples::bigint FROM pg_class WHERE relname = 'rag_documents_raw'"
                    )
                    counts = await conn.fetch(
                        """
                        SELECT status, count(*) AS n
                        FROM ingestion_progress
                        GROUP BY status
                        """
                    )

                active = []
                for r in active_rows:
                    processed = int(r["last_processed_row"] or 0)
                    total_est = r["rows_total_estimate"]
                    pct = None
                    if total_est and int(total_est) > 0:
                        pct = round(processed / int(total_est) * 100, 1)
                    active.append({
                        "bucket": r["source_bucket"],
                        "object_key": r["source_object_key"],
                        "rows_processed": processed,
                        "rows_total_estimate": int(total_est) if total_est else None,
                        "percent": pct,
                        "started_at": r["started_at"].isoformat() if r["started_at"] else None,
                        "last_updated": r["updated_at"].isoformat() if r["updated_at"] else None,
                    })

                queued = [
                    {
                        "bucket": r["source_bucket"],
                        "object_key": r["source_object_key"],
                        "queued_since": r["updated_at"].isoformat() if r["updated_at"] else None,
                    }
                    for r in queued_rows
                ]

                status_map: dict[str, int] = {}
                for r in counts:
                    status_map[str(r["status"])] = int(r["n"] or 0)

                payload = {
                    "active": active,
                    "queued_count": len(queued_rows),
                    "queued": queued[:10],  # first 10 in queue
                    "summary": {
                        "total_embedded_chunks": int(total_embedded or 0),
                        "total_staged_chunks": int(total_staged or 0),
                        "jobs_by_status": status_map,
                    },
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }
                yield f"data: {json.dumps(payload)}\n\n"

            except (asyncpg.PostgresError, asyncio.TimeoutError) as exc:
                yield f"data: {json.dumps({'error': str(exc)})}\n\n"

            await asyncio.sleep(interval)

    return StreamingResponse(
        _generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


# --------------------------------------------------------------------------- #
# Training pipeline endpoints                                                  #
# --------------------------------------------------------------------------- #

class TrainingExportRequest(BaseModel):
    dataset_type: Literal["finetune", "intent_classifier", "reranker"] = "finetune"
    name: str | None = None


@router.post("/training/export")
async def trigger_training_export(
    payload: TrainingExportRequest,
    request: Request,
    x_admin_token: str | None = Header(default=None),
):
    """Enqueue a consent-filtered training dataset export job."""
    _verify_admin_token(x_admin_token)

    redis: ArqRedis | None = getattr(request.app.state, "arq_redis", None)
    if redis is None:
        raise HTTPException(status_code=503, detail="Queue unavailable")

    job = await redis.enqueue_job(
        "export_training_dataset",
        payload.dataset_type,
        payload.name,
    )
    return {
        "status": "accepted" if job is not None else "duplicate",
        "dataset_type": payload.dataset_type,
        "name": payload.name,
    }


@router.get("/training/datasets")
async def list_training_datasets(
    request: Request,
    x_admin_token: str | None = Header(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
):
    """List training dataset exports."""
    _verify_admin_token(x_admin_token)

    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    async with pool.acquire() as conn:
        if status:
            rows = await conn.fetch(
                """
                SELECT id, name, status, dataset_type, record_count,
                       consented_users, intent_distribution, feedback_summary,
                       output_path, error, created_at, completed_at
                FROM training_datasets
                WHERE status = $1
                ORDER BY created_at DESC
                LIMIT $2
                """,
                status,
                limit,
            )
        else:
            rows = await conn.fetch(
                """
                SELECT id, name, status, dataset_type, record_count,
                       consented_users, intent_distribution, feedback_summary,
                       output_path, error, created_at, completed_at
                FROM training_datasets
                ORDER BY created_at DESC
                LIMIT $1
                """,
                limit,
            )

    return [
        {
            "id": str(r["id"]),
            "name": r["name"],
            "status": r["status"],
            "dataset_type": r["dataset_type"],
            "record_count": r["record_count"],
            "consented_users": r["consented_users"],
            "intent_distribution": r["intent_distribution"],
            "feedback_summary": r["feedback_summary"],
            "output_path": r["output_path"],
            "error": r["error"],
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            "completed_at": r["completed_at"].isoformat() if r["completed_at"] else None,
        }
        for r in rows
    ]


@router.get("/training/datasets/{dataset_id}/logs")
async def get_training_logs(
    dataset_id: str,
    request: Request,
    x_admin_token: str | None = Header(default=None),
    limit: int = Query(default=100, ge=1, le=500),
):
    """Get logs for a specific training dataset export."""
    _verify_admin_token(x_admin_token)

    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT level, message, created_at
            FROM training_logs
            WHERE dataset_id = $1
            ORDER BY created_at ASC
            LIMIT $2
            """,
            dataset_id,
            limit,
        )

    return [
        {
            "level": r["level"],
            "message": r["message"],
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
        }
        for r in rows
    ]


# --------------- BE-OBS-01: Observability Metrics ---------------


@router.get("/observability/metrics")
async def get_observability_metrics(
    last_n: int = Query(default=1000, ge=1, le=50000),
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
):
    """Return aggregated AI observability metrics over recent queries."""
    _verify_admin_token(x_admin_token)
    return metrics.aggregate(last_n=last_n)


@router.post("/observability/reset")
async def reset_observability_metrics(
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
):
    """Clear the in-memory metrics buffer."""
    _verify_admin_token(x_admin_token)
    metrics.clear()
    return {"status": "ok", "message": "Metrics buffer cleared."}


# --------------- Cancel all ingestion jobs ---------------

_INGEST_FUNCTIONS = {
    "process_csv_object",
    "process_csv_object_stage_only",
    "backfill_embeddings_for_object",
}


@router.post("/cancel-embeddings")
async def cancel_all_embedding_jobs(
    request: Request,
    dry_run: bool = Query(default=False),
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
):
    """Cancel every queued or in-progress ingestion job (staging + embedding).

    Scans the ARQ queue (sorted set) and all ``arq:in-progress:*`` keys,
    decodes each job via pickle, and aborts any ingestion jobs:
    - ``process_csv_object``
    - ``process_csv_object_stage_only``
    - ``backfill_embeddings_for_object``

    Set ``dry_run=true`` to preview without cancelling.
    """
    import pickle
    from arq.constants import default_queue_name, in_progress_key_prefix, job_key_prefix

    _verify_admin_token(x_admin_token)

    redis: ArqRedis | None = getattr(request.app.state, "arq_redis", None)
    if redis is None:
        raise HTTPException(status_code=503, detail="Queue unavailable")

    # 1. Queued job IDs (sorted set)
    queued_raw = await redis.zrange(default_queue_name, 0, -1)
    queued_ids = {jid.decode() if isinstance(jid, bytes) else jid for jid in queued_raw}

    # 2. In-progress job IDs (individual keys: arq:in-progress:{job_id})
    in_progress_keys = await redis.keys(f"{in_progress_key_prefix}*")
    prefix_len = len(in_progress_key_prefix)
    in_progress_ids = {
        (k.decode() if isinstance(k, bytes) else k)[prefix_len:]
        for k in in_progress_keys
    }

    all_ids = queued_ids | in_progress_ids

    found: list[dict] = []
    for job_id in all_ids:
        raw = await redis.get(f"{job_key_prefix}{job_id}")
        if not raw:
            continue
        try:
            data = pickle.loads(raw)  # noqa: S301 — data is from our own Redis
            fn_name = data.get("f", "")
        except Exception:
            continue

        if fn_name not in _INGEST_FUNCTIONS:
            continue

        args = data.get("a", ())
        bucket = args[0] if len(args) > 0 else None
        object_key = args[1] if len(args) > 1 else None
        state = "in_progress" if job_id in in_progress_ids else "queued"

        cancelled = False
        if not dry_run:
            cancelled = await _abort_by_id(redis, job_id)

        found.append({
            "job_id": job_id,
            "function": fn_name,
            "bucket": bucket,
            "object_key": object_key,
            "state": state,
            "cancelled": cancelled,
        })

    # Also reset DB records that are stuck in active/staged states.
    # - 'staged': embedding job not yet queued by cron — must be blocked in DB
    # - 'stage_in_progress' / 'embedding_in_progress': worker was aborted mid-run
    #   and never got to write the final status, so the record stays stuck.
    _CANCELLABLE_DB_STATUSES = ("staged", "stage_in_progress", "embedding_in_progress")
    db_cancelled: list[dict] = []
    pool = getattr(request.app.state, "db_pool", None)
    if pool is not None:
        try:
            async with pool.acquire() as conn:
                db_rows = await conn.fetch(
                    """
                    SELECT source_bucket, source_object_key, status
                    FROM ingestion_progress
                    WHERE status = ANY($1::text[])
                    """,
                    list(_CANCELLABLE_DB_STATUSES),
                )
                if db_rows and not dry_run:
                    await conn.execute(
                        """
                        UPDATE ingestion_progress
                        SET status = 'failed',
                            error  = 'Cancelled by admin via /cancel-embeddings'
                        WHERE status = ANY($1::text[])
                        """,
                        list(_CANCELLABLE_DB_STATUSES),
                    )
                for row in db_rows:
                    db_cancelled.append({
                        "bucket": row["source_bucket"],
                        "object_key": row["source_object_key"],
                        "previous_status": row["status"],
                        "cancelled": not dry_run,
                    })
        except Exception:
            pass  # Non-fatal: queue cancellation above still applies

    return {
        "status": "dry_run" if dry_run else "cancelled",
        "total_found": len(found) + len(db_cancelled),
        "jobs": found,
        "db_reset": db_cancelled,
    }


# --------------- DLD Open-Data sync ---------------

class DLDSyncRequest(BaseModel):
    from_date: date | None = Field(
        default=None,
        description="Start date (YYYY-MM-DD). Defaults to yesterday.",
        examples=["2026-03-17"],
    )
    to_date: date | None = Field(
        default=None,
        description="End date (YYYY-MM-DD). Defaults to today.",
        examples=["2026-03-18"],
    )
    endpoints: list[str] | None = Field(
        default=None,
        description="Subset of endpoint names to sync. Omit to sync all.",
        examples=[["transactions", "rents"]],
    )


@router.post("/dld/sync")
async def trigger_dld_sync(
    request: Request,
    payload: DLDSyncRequest,
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
):
    """Manually trigger a DLD open-data fetch for a specific date range.

    Runs synchronously and returns per-endpoint stats. Useful for backfills
    or re-syncing a specific day without waiting for the nightly cron.

    After staging, each endpoint with new records is queued for embedding
    via the normal ``backfill_embeddings_for_object`` worker job.

    Example:
        POST /api/admin/dld/sync
        {\"from_date\": \"2026-03-01\", \"to_date\": \"2026-03-17\"}
    """
    from app.dld_ingest import DLD_ENDPOINTS, DLD_SOURCE_BUCKET, sync_all_dld_endpoints

    _verify_admin_token(x_admin_token)

    # Filter endpoints if caller requested a subset
    requested = {e.lower() for e in payload.endpoints} if payload.endpoints else None
    if requested:
        unknown = requested - {ep.name for ep in DLD_ENDPOINTS}
        if unknown:
            raise HTTPException(
                status_code=422,
                detail=f"Unknown endpoints: {sorted(unknown)}. "
                       f"Valid: {sorted(ep.name for ep in DLD_ENDPOINTS)}",
            )

    results = await sync_all_dld_endpoints(
        from_date=payload.from_date,
        to_date=payload.to_date,
    )

    # Filter results to requested subset (sync_all_dld_endpoints always runs all)
    if requested:
        results = {k: v for k, v in results.items() if k in requested}

    # Enqueue embedding jobs for endpoints that staged new records
    redis: ArqRedis = request.app.state.arq_redis
    enqueued_embeds: list[str] = []
    target_endpoints = [ep for ep in DLD_ENDPOINTS if (requested is None or ep.name in requested)]
    for ep in target_endpoints:
        ep_stats = results.get(ep.name, {})
        if ep_stats.get("staged", 0) > 0:
            await _enqueue_unique(
                redis,
                "backfill_embeddings_for_object",
                DLD_SOURCE_BUCKET,
                ep.source_object_key,
            )
            enqueued_embeds.append(ep.name)

    from datetime import timedelta
    effective_to = payload.to_date or date.today()
    effective_from = payload.from_date or (effective_to - timedelta(days=1))

    return {
        "status": "ok",
        "from_date": str(effective_from),
        "to_date": str(effective_to),
        "endpoints": results,
        "enqueued_embeds": enqueued_embeds,
    }
