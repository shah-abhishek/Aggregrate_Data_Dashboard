"""Quick diagnostic: check ingestion progress for dld-api bucket."""
import asyncio
import asyncpg
import os
from dotenv import load_dotenv

load_dotenv()


async def main():
    dsn = os.getenv("POSTGRES_DSN", "").replace("+asyncpg", "")
    conn = await asyncpg.connect(dsn)

    print("--- Ingestion progress ---")
    rows4 = await conn.fetch(
        "SELECT source_object_key, status, last_processed_row, error "
        "FROM ingestion_progress WHERE source_bucket = 'dld-api' "
        "ORDER BY source_object_key"
    )
    for r in rows4:
        key = r['source_object_key']
        status = r['status'] or ''
        processed = r['last_processed_row']
        error = r['error']
        print(f"  {key:25s}  status={status:20s}  processed={processed}  error={error}")
    if not rows4:
        print("  (none)")

    await conn.close()


asyncio.run(main())
