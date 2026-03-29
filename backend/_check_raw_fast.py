"""Fast check of rag_documents_raw using pg_class estimate."""
import asyncio
import sys
sys.path.insert(0, ".")

from app.settings import settings

async def main():
    import asyncpg
    dsn = settings.postgres_dsn.replace("postgresql+asyncpg://", "postgresql://")
    print(f"Connecting to: {dsn[:50]}...")
    conn = await asyncpg.connect(dsn, timeout=15)
    try:
        # Fast row estimate (no full table scan)
        est = await conn.fetchval(
            "SELECT reltuples::bigint FROM pg_class WHERE relname = 'rag_documents_raw'"
        )
        print(f"\nEstimated rows in rag_documents_raw: {est}")

        # Last 5 rows inserted
        rows = await conn.fetch(
            "SELECT id, source_bucket, source_object_key, "
            "LEFT(content, 80) AS snippet, created_at "
            "FROM rag_documents_raw ORDER BY id DESC LIMIT 5"
        )
        print(f"\nLast 5 rows:")
        for r in rows:
            print(f"  id={r['id']}  bucket={r['source_bucket']}  key={r['source_object_key']}  created={r['created_at']}")
            print(f"    snippet: {r['snippet']}")

        # Top object keys by count
        keys = await conn.fetch(
            "SELECT source_object_key, COUNT(*) AS cnt "
            "FROM rag_documents_raw GROUP BY source_object_key ORDER BY cnt DESC LIMIT 10"
        )
        print(f"\nTop source_object_keys:")
        for r in keys:
            print(f"  {r['source_object_key']}: {r['cnt']}")

    finally:
        await conn.close()

asyncio.run(main())
