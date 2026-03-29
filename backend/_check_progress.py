import asyncio, asyncpg, os
from dotenv import load_dotenv
load_dotenv()

async def main():
    dsn = os.getenv("POSTGRES_DSN", "").replace("+asyncpg", "")
    conn = await asyncpg.connect(dsn)
    rows = await conn.fetch("""
        SELECT source_bucket, source_object_key, status,
               COALESCE(raw.cnt, 0) AS raw_rows,
               COALESCE(emb.cnt, 0) AS embedded_rows
        FROM ingestion_progress ip
        LEFT JOIN (
            SELECT source_bucket, source_object_key, COUNT(*) cnt
            FROM rag_documents_raw GROUP BY 1, 2
        ) raw USING (source_bucket, source_object_key)
        LEFT JOIN (
            SELECT source_bucket, source_object_key, COUNT(*) cnt
            FROM rag_documents GROUP BY 1, 2
        ) emb USING (source_bucket, source_object_key)
        ORDER BY ip.status, ip.updated_at
    """)
    print(f"{'object_key':<45} {'status':<25} {'embedded/raw':>15} {'pct':>6}")
    print("-" * 95)
    for r in rows:
        pct = round(r["embedded_rows"] / r["raw_rows"] * 100, 1) if r["raw_rows"] else 0
        key = r["source_object_key"][-44:] if len(r["source_object_key"]) > 44 else r["source_object_key"]
        print(f"{key:<45} {r['status']:<25} {str(r['embedded_rows'])+'/'+str(r['raw_rows']):>15} {str(pct)+'%':>6}")
    await conn.close()

asyncio.run(main())
