from __future__ import annotations

import hashlib
from typing import Any

from arq.connections import ArqRedis
from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel


router = APIRouter(tags=["legacy-ingestion"])


class LegacyTrustedIngestPayload(BaseModel):
    # Direct form
    bucket: str | None = None
    object_key: str | None = None
    key: str | None = None
    file_key: str | None = None
    # MinIO event form
    Records: list[dict[str, Any]] | None = None


def _job_id_for(function_name: str, bucket: str, object_key: str) -> str:
    raw = f"{function_name}:{bucket}:{object_key}".encode("utf-8", errors="ignore")
    return f"ingest:{hashlib.sha1(raw).hexdigest()}"


def _extract_bucket_and_key(payload: LegacyTrustedIngestPayload) -> tuple[str, str]:
    # Accept several legacy payload variants to keep old producers working.
    if payload.bucket:
        object_key = payload.object_key or payload.key or payload.file_key
        if object_key:
            return payload.bucket, object_key

    if payload.Records:
        try:
            record = payload.Records[0]
            bucket = record["s3"]["bucket"]["name"]
            key = record["s3"]["object"]["key"]
            return bucket, key
        except (KeyError, IndexError, TypeError) as exc:
            raise HTTPException(status_code=400, detail="Invalid MinIO event payload") from exc

    raise HTTPException(
        status_code=400,
        detail="Expected one of: {bucket + object_key|key|file_key} or MinIO Records payload",
    )


@router.post("/ingestion/step1/trusted-ingest", status_code=status.HTTP_202_ACCEPTED)
async def trusted_ingest(payload: LegacyTrustedIngestPayload, request: Request):
    bucket, key = _extract_bucket_and_key(payload)

    redis: ArqRedis | None = getattr(request.app.state, "arq_redis", None)
    if redis is None:
        raise HTTPException(status_code=503, detail="Queue unavailable")

    job = await redis.enqueue_job(
        "process_csv_object",
        bucket,
        key,
        _job_id=_job_id_for("process_csv_object", bucket, key),
    )
    return {
        "status": "accepted",
        "bucket": bucket,
        "object_key": key,
        "enqueued": job is not None,
    }

