import asyncio, asyncpg, os
from dotenv import load_dotenv
load_dotenv()

async def check():
    dsn = os.getenv("POSTGRES_DSN", "").replace("+asyncpg", "")
    conn = await asyncpg.connect(dsn)
    row = await conn.fetchrow(
        "SELECT extname, extversion FROM pg_extension WHERE extname = 'vector'"
    )
    if row:
        print(f"pgvector OK: version={row['extversion']}")
    else:
        print("pgvector NOT FOUND — run: CREATE EXTENSION IF NOT EXISTS vector;")

    try:
        count = await conn.fetchval("SELECT COUNT(*) FROM rag_documents")
        print(f"rag_documents accessible, rows: {count}")
    except Exception as e:
        print(f"rag_documents ERROR: {e}")

    await conn.close()

asyncio.run(check())
