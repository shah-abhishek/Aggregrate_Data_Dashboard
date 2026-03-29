"""Debug: check DLD source_object_key vs what's in rag_documents_raw."""
import asyncio
import asyncpg
from app.settings import settings
from app.dld_ingest import DLD_ENDPOINTS

async def main():
    conn = await asyncpg.connect(settings.postgres_dsn)

    print("DLD_ENDPOINTS registered keys:")
    for ep in DLD_ENDPOINTS:
        print(f"  name={ep.name}  source_object_key={ep.source_object_key}")
        cnt = await conn.fetchval(
            "SELECT COUNT(*) FROM rag_documents_raw "
            "WHERE source_bucket = 'dld-api' AND source_object_key = $1",
            ep.source_object_key,
        )
        print(f"    raw rows with this key: {cnt}")

    print("\nActual distinct keys in rag_documents_raw (bucket=dld-api):")
    rows = await conn.fetch(
        "SELECT DISTINCT source_object_key FROM rag_documents_raw "
        "WHERE source_bucket = 'dld-api'"
    )
    for r in rows:
        print(f"  {r['source_object_key']}")

    # Also the job queue uses 'rents' — check that directly
    print("\nDirect check key='rents':")
    cnt = await conn.fetchval(
        "SELECT COUNT(*) FROM rag_documents_raw "
        "WHERE source_bucket = 'dld-api' AND source_object_key = 'rents'"
    )
    print(f"  raw rows: {cnt}")

    await conn.close()

asyncio.run(main())
