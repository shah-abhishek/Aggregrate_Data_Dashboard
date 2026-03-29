"""Manually enqueue embedding jobs for all DLD endpoints with pending rows."""
import asyncio
import hashlib
import asyncpg
from arq import create_pool
from dotenv import load_dotenv

load_dotenv()

from app.settings import settings
from app.dld_ingest import DLD_SOURCE_BUCKET, DLD_ENDPOINTS
from app.queue import redis_settings


def _job_id_for(function_name: str, bucket: str, object_key: str) -> str:
    raw = f"{function_name}:{bucket}:{object_key}".encode("utf-8", errors="ignore")
    return f"ingest:{hashlib.sha1(raw).hexdigest()}"


async def main():
    dsn = settings.postgres_dsn.replace("+asyncpg", "")
    conn = await asyncpg.connect(dsn)
    redis = await create_pool(redis_settings())

    for ep in DLD_ENDPOINTS:
        raw_count = await conn.fetchval(
            "SELECT count(*) FROM rag_documents_raw "
            "WHERE source_bucket = $1 AND source_object_key = $2",
            DLD_SOURCE_BUCKET, ep.source_object_key,
        )
        embed_count = await conn.fetchval(
            "SELECT count(*) FROM rag_documents "
            "WHERE source_bucket = $1 AND source_object_key = $2",
            DLD_SOURCE_BUCKET, ep.source_object_key,
        )
        pending = raw_count - embed_count
        if pending > 0:
            job = await redis.enqueue_job(
                "backfill_embeddings_for_object",
                DLD_SOURCE_BUCKET,
                ep.source_object_key,
                _job_id=_job_id_for(
                    "backfill_embeddings_for_object",
                    DLD_SOURCE_BUCKET,
                    ep.source_object_key,
                ),
            )
            status = "ENQUEUED" if job else "ALREADY_IN_QUEUE"
            print(f"  {ep.name:20s}  raw={raw_count:>7}  embedded={embed_count:>7}  pending={pending:>7}  → {status}")
        else:
            print(f"  {ep.name:20s}  raw={raw_count:>7}  embedded={embed_count:>7}  pending={pending:>7}  → SKIP (done)")

    await conn.close()
    await redis.close()


asyncio.run(main())
