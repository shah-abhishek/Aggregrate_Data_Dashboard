from __future__ import annotations

import hashlib
from typing import Any

from arq.connections import ArqRedis
from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel


router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])


class MinIOEvent(BaseModel):
    Records: list[dict[str, Any]]


def _extract_bucket_and_key(payload: MinIOEvent) -> tuple[str, str]:
    try:
        record = payload.Records[0]
        bucket = record["s3"]["bucket"]["name"]
        key = record["s3"]["object"]["key"]
        return bucket, key
    except (KeyError, IndexError, TypeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid MinIO event payload") from exc


def _job_id_for(function_name: str, bucket: str, object_key: str) -> str:
    raw = f"{function_name}:{bucket}:{object_key}".encode("utf-8", errors="ignore")
    return f"ingest:{hashlib.sha1(raw).hexdigest()}"


@router.post("/minio", status_code=status.HTTP_202_ACCEPTED)
async def minio_webhook(payload: MinIOEvent, request: Request):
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


# ---------------------------------------------------------------------------
# Market Events Webhook — proactive agentic trigger
# ---------------------------------------------------------------------------

class MarketEventPayload(BaseModel):
    """Payload sent by the ingestion engine when significant market data arrives."""
    event_type: str  # e.g. "DUBAIPULSE_SYNC_COMPLETE", "TRANSACTION_SPIKE"
    source_key: str  # MinIO object key of the new data
    data: dict[str, Any] = {}  # optional structured metadata


@router.post("/market-events", status_code=status.HTTP_202_ACCEPTED)
async def market_events_webhook(payload: MarketEventPayload, request: Request):
    """
    Internal trigger: allows the ingestion engine to wake the
    proactive agent when significant commercial transaction trends
    are detected and new market data has been downloaded.
    """
    redis: ArqRedis | None = getattr(request.app.state, "arq_redis", None)
    if redis is None:
        raise HTTPException(status_code=503, detail="Queue unavailable")

    job = await redis.enqueue_job(
        "proactive_analysis",
        payload.event_type,
        payload.source_key,
        payload.data,
    )
    return {
        "status": "accepted",
        "event_type": payload.event_type,
        "source_key": payload.source_key,
        "job_enqueued": job is not None,
    }
