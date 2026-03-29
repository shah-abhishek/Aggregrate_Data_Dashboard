"""Debug: compare source_object_key in rag_documents_raw vs DLD_ENDPOINTS."""
import asyncio
import asyncpg
from app.settings import settings
from app.dld_ingest import DLD_ENDPOINTS

async def main():
    conn = await asyncpg.connect(settings.postgres_dsn)

    rows = await conn.fetch(
        "SELECT source_bucket, source_object_key, COUNT(*) as cnt "
        "FROM rag_documents_raw "
        "WHERE source_bucket = $1 "
        "GROUP BY source_bucket, source_object_key "
        "ORDER BY cnt DESC",
        "dld-api",
    )
    print("=== rag_documents_raw (bucket=dld-api) ===")
    for r in rows:
        print(f"  bucket={r['source_bucket']}  key={r['source_object_key']}  count={r['cnt']}")

    print("\n=== DLD_ENDPOINTS ===")
    for ep in DLD_ENDPOINTS:
        print(f"  name={ep.name}  source_object_key={ep.source_object_key}")

    # Check if any rents rows exist at all
    total_raw = await conn.fetchval("SELECT COUNT(*) FROM rag_documents_raw")
    total_embedded = await conn.fetchval("SELECT COUNT(*) FROM rag_documents")
    print(f"\nTotal rag_documents_raw: {total_raw}")
    print(f"Total rag_documents: {total_embedded}")

    # Check last 5 dld-api entries
    recent = await conn.fetch(
        "SELECT id, source_object_key, created_at FROM rag_documents_raw "
        "WHERE source_bucket = 'dld-api' ORDER BY id DESC LIMIT 5"
    )
    print("\nLatest 5 dld-api raw entries:")
    for r in recent:
        print(f"  id={r['id']}  key={r['source_object_key']}  created={r['created_at']}")

    await conn.close()

asyncio.run(main())
