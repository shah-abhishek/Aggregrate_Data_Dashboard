"""Quick check: is the sync API pushing data into rag_documents_raw?"""
import asyncio
import sys
sys.path.insert(0, ".")

from app.settings import settings

async def check():
    import asyncpg
    dsn = settings.postgres_dsn
    if not dsn:
        print("ERROR: POSTGRES_DSN is empty")
        return
    dsn_clean = dsn.replace("postgresql+asyncpg://", "postgresql://")
    print(f"Connecting to: {dsn_clean[:50]}...")
    conn = await asyncpg.connect(dsn_clean)
    try:
        total = await conn.fetchval("SELECT COUNT(*) FROM rag_documents_raw")
        print(f"\nTotal rows in rag_documents_raw: {total}")

        recent = await conn.fetchval(
            "SELECT COUNT(*) FROM rag_documents_raw "
            "WHERE created_at > now() - interval '24 hours'"
        )
        print(f"Rows added in last 24 hours: {recent}")

        buckets = await conn.fetch(
            "SELECT source_bucket, COUNT(*) AS cnt "
            "FROM rag_documents_raw GROUP BY source_bucket ORDER BY cnt DESC LIMIT 10"
        )
        print("\nRows by source_bucket:")
        for r in buckets:
            print(f"  {r['source_bucket']}: {r['cnt']}")

        keys = await conn.fetch(
            "SELECT source_object_key, COUNT(*) AS cnt "
            "FROM rag_documents_raw GROUP BY source_object_key ORDER BY cnt DESC LIMIT 10"
        )
        print("\nTop source_object_keys:")
        for r in keys:
            print(f"  {r['source_object_key']}: {r['cnt']}")

        last5 = await conn.fetch(
            "SELECT id, source_bucket, source_object_key, "
            "LEFT(content, 100) AS snippet, created_at "
            "FROM rag_documents_raw ORDER BY id DESC LIMIT 5"
        )
        print("\nLast 5 rows inserted:")
        for r in last5:
            print(f"  id={r['id']} bucket={r['source_bucket']} "
                  f"key={r['source_object_key']} created={r['created_at']}")
            print(f"    snippet: {r['snippet']}")

        dld_count = await conn.fetchval(
            "SELECT COUNT(*) FROM rag_documents_raw WHERE source_bucket = 'dld-api'"
        )
        print(f"\nDLD API rows in rag_documents_raw: {dld_count}")

        if dld_count > 0:
            dld_detail = await conn.fetch(
                "SELECT source_object_key, COUNT(*) AS cnt, "
                "MAX(created_at) AS last_sync "
                "FROM rag_documents_raw WHERE source_bucket = 'dld-api' "
                "GROUP BY source_object_key ORDER BY last_sync DESC"
            )
            print("DLD endpoints breakdown:")
            for r in dld_detail:
                print(f"  {r['source_object_key']}: {r['cnt']} rows, "
                      f"last sync: {r['last_sync']}")
    finally:
        await conn.close()

asyncio.run(check())
