from __future__ import annotations

import hashlib
import io
import logging
import uuid
from datetime import datetime

import asyncpg
from arq.connections import ArqRedis
from fastapi import APIRouter, Header, HTTPException, Request, UploadFile
from minio.error import S3Error

from app.auth_utils import get_active_session
from app.minio_client import create_minio_client
from app.settings import settings

router = APIRouter(prefix="/api/files", tags=["file-chat"])
logger = logging.getLogger("uvicorn.error")

USER_UPLOADS_BUCKET = "user-uploads"
_JOB_FUNCTION = "process_csv_object"


def _job_id_for(bucket: str, object_key: str) -> str:
    raw = f"{_JOB_FUNCTION}:{bucket}:{object_key}".encode("utf-8", errors="ignore")
    return f"ingest:{hashlib.sha1(raw).hexdigest()}"


def _ensure_bucket(client) -> None:
    if not client.bucket_exists(USER_UPLOADS_BUCKET):
        client.make_bucket(USER_UPLOADS_BUCKET)


@router.post("/upload")
async def upload_file_for_chat(
    file: UploadFile,
    request: Request,
    authorization: str | None = Header(default=None),
):
    """
    Upload a CSV file and ingest it so the user can chat specifically about it.
    Returns the source_object_key to pass in subsequent /api/query requests.
    """
    pool = getattr(request.app.state, "db_pool", None)
    redis: ArqRedis | None = getattr(request.app.state, "arq_redis", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    if redis is None:
        raise HTTPException(status_code=503, detail="Queue unavailable")

    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided")

    filename = file.filename
    if not filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only CSV files are supported")

    # Optionally validate the user is authenticated
    current_user_id: str | None = None
    if authorization:
        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, authorization)
            current_user_id = str(session["user_id"])

    # Build a unique object key scoped to user (if authenticated) or a random UUID
    scope = current_user_id or str(uuid.uuid4())
    object_key = f"user-uploads/{scope}/{filename}"

    # Read file content
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")

    # Upload to MinIO
    try:
        client = create_minio_client()
        _ensure_bucket(client)
        client.put_object(
            USER_UPLOADS_BUCKET,
            object_key,
            io.BytesIO(content),
            length=len(content),
            content_type="text/csv",
        )
    except (S3Error, ValueError) as exc:
        logger.exception("file_upload_minio_error filename=%s", filename)
        raise HTTPException(status_code=502, detail=f"Storage error: {exc}") from exc

    # Enqueue ingestion job
    job = await redis.enqueue_job(
        _JOB_FUNCTION,
        USER_UPLOADS_BUCKET,
        object_key,
        _job_id=_job_id_for(USER_UPLOADS_BUCKET, object_key),
    )
    enqueued = job is not None

    logger.info(
        "file_upload_accepted bucket=%s object_key=%s size_bytes=%d enqueued=%s user=%s",
        USER_UPLOADS_BUCKET,
        object_key,
        len(content),
        enqueued,
        current_user_id or "anonymous",
    )

    return {
        "status": "accepted",
        "filename": filename,
        "bucket": USER_UPLOADS_BUCKET,
        "source_object_key": object_key,
        "size_bytes": len(content),
        "enqueued": enqueued,
        "message": (
            "File uploaded and ingestion queued. "
            "Use source_object_key in /api/query to chat about this file. "
            "Ingestion may take a moment — check /api/files/status for readiness."
        ),
    }


@router.get("/status")
async def file_ingestion_status(
    source_object_key: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    """Check ingestion progress for an uploaded file."""
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    try:
        async with pool.acquire() as conn:
            embedded_rows = await conn.fetchval(
                """
                SELECT count(*)
                FROM rag_documents
                WHERE source_bucket = $1 AND source_object_key = $2
                """,
                USER_UPLOADS_BUCKET,
                source_object_key,
            )
            progress = await conn.fetchrow(
                """
                SELECT status, last_processed_row, rows_total_estimate, error, updated_at
                FROM ingestion_progress
                WHERE source_bucket = $1 AND source_object_key = $2
                """,
                USER_UPLOADS_BUCKET,
                source_object_key,
            )
    except asyncpg.PostgresError as exc:
        raise HTTPException(status_code=503, detail=f"Database error: {exc}") from exc

    ready = int(embedded_rows or 0) > 0
    return {
        "source_object_key": source_object_key,
        "bucket": USER_UPLOADS_BUCKET,
        "ready_to_chat": ready,
        "embedded_rows": int(embedded_rows or 0),
        "progress": {
            "status": progress["status"] if progress else None,
            "last_processed_row": int(progress["last_processed_row"] or 0) if progress else 0,
            "rows_total_estimate": (
                int(progress["rows_total_estimate"]) if progress and progress["rows_total_estimate"] else None
            ),
            "error": progress["error"] if progress else None,
            "updated_at": (
                progress["updated_at"].isoformat() if progress and progress["updated_at"] else None
            ),
        } if progress else None,
    }


@router.get("/list")
async def list_uploaded_files(
    request: Request,
    authorization: str | None = Header(default=None),
):
    """List files uploaded to the user-uploads bucket with their ingestion status."""
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    # Build prefix filter — if authenticated, show only that user's files
    prefix_filter: str | None = None
    if authorization:
        try:
            async with pool.acquire() as conn:
                session, _ = await get_active_session(conn, authorization)
                prefix_filter = f"user-uploads/{session['user_id']}/"
        except HTTPException:
            pass

    try:
        client = create_minio_client()
        if not client.bucket_exists(USER_UPLOADS_BUCKET):
            return {"files": []}

        objects = list(
            client.list_objects(
                USER_UPLOADS_BUCKET,
                prefix=prefix_filter or "user-uploads/",
                recursive=True,
            )
        )
    except (S3Error, ValueError) as exc:
        raise HTTPException(status_code=502, detail=f"Storage error: {exc}") from exc

    if not objects:
        return {"files": []}

    object_keys = [obj.object_name for obj in objects]

    try:
        async with pool.acquire() as conn:
            progress_rows = await conn.fetch(
                """
                SELECT
                    source_object_key,
                    status,
                    last_processed_row,
                    rows_total_estimate,
                    error,
                    updated_at
                FROM ingestion_progress
                WHERE source_bucket = $1
                  AND source_object_key = ANY($2::text[])
                """,
                USER_UPLOADS_BUCKET,
                object_keys,
            )
            embedded_counts = await conn.fetch(
                """
                SELECT source_object_key, count(*) AS cnt
                FROM rag_documents
                WHERE source_bucket = $1
                  AND source_object_key = ANY($2::text[])
                GROUP BY source_object_key
                """,
                USER_UPLOADS_BUCKET,
                object_keys,
            )
    except asyncpg.PostgresError as exc:
        raise HTTPException(status_code=503, detail=f"Database error: {exc}") from exc

    progress_map = {row["source_object_key"]: row for row in progress_rows}
    count_map = {row["source_object_key"]: int(row["cnt"]) for row in embedded_counts}

    files = []
    for obj in objects:
        key = obj.object_name
        prog = progress_map.get(key)
        embedded = count_map.get(key, 0)
        files.append(
            {
                "filename": key.split("/")[-1],
                "source_object_key": key,
                "bucket": USER_UPLOADS_BUCKET,
                "size_bytes": obj.size,
                "last_modified": obj.last_modified.isoformat() if obj.last_modified else None,
                "ready_to_chat": embedded > 0,
                "embedded_rows": embedded,
                "ingestion_status": prog["status"] if prog else "not_started",
                "ingestion_error": prog["error"] if prog else None,
            }
        )

    return {"files": files}
