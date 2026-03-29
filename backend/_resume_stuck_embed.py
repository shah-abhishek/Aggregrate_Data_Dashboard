"""Force-re-enqueue embedding jobs that are stuck at embedding_in_progress.

Usage:
    python _resume_stuck_embed.py          # dry-run (shows what would be enqueued)
    python _resume_stuck_embed.py --run    # actually enqueue
"""
import asyncio
import hashlib
import sys
import time

import asyncpg
from arq import create_pool
from dotenv import load_dotenv

load_dotenv()

from app.queue import redis_settings
from app.settings import settings

DRY_RUN = "--run" not in sys.argv


def _job_id_for(function_name: str, bucket: str, object_key: str) -> str:
    raw = f"{function_name}:{bucket}:{object_key}".encode("utf-8", errors="ignore")
    return f"ingest:{hashlib.sha1(raw).hexdigest()}"


async def main():
    dsn = settings.postgres_dsn.replace("+asyncpg", "")
    conn = await asyncpg.connect(dsn)

    print("=== Stuck / in-progress jobs ===")
    rows = await conn.fetch(
        """
        SELECT source_bucket, source_object_key, status, updated_at
        FROM ingestion_progress
        WHERE status IN ('embedding_in_progress', 'stage_in_progress', 'in_progress', 'failed')
        ORDER BY updated_at
        """
    )

    if not rows:
        print("  Nothing stuck. All jobs are either completed, staged, or failed.")
        await conn.close()
        return

    for r in rows:
        print(
            f"  bucket={r['source_bucket']:15s}  "
            f"key={r['source_object_key']}  "
            f"status={r['status']}  "
            f"since={r['updated_at']}"
        )

    print()
    if DRY_RUN:
        print("DRY RUN — pass --run to actually enqueue.")
        await conn.close()
        return

    redis = await create_pool(redis_settings())
    ts = int(time.time())

    for r in rows:
        bucket = r["source_bucket"]
        object_key = r["source_object_key"]
        status = r["status"]

        func_name = "backfill_embeddings_for_object"
        if status == "stage_in_progress":
            func_name = "process_csv_object_stage_only"

        # Skip pending count — rag_documents requires pgvector which may not
        # be available immediately after a container restart.
        pending = "(skipped)"

        # Force mode: append timestamp to bypass ARQ dedup
        force_job_id = f"{_job_id_for(func_name, bucket, object_key)}:{ts}"
        job = await redis.enqueue_job(func_name, bucket, object_key, _job_id=force_job_id)
        result = "ENQUEUED" if job else "FAILED"
        print(
            f"  [{result}] {func_name}  bucket={bucket}  "
            f"key={object_key}  pending_rows={pending}"
        )

    await conn.close()
    await redis.aclose()
    print()
    print("Done. The running worker will pick up the jobs shortly.")


asyncio.run(main())
