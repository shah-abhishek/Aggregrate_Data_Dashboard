"""Check if cron jobs ran yesterday (March 18, 2026)."""
import asyncio
import os
import asyncpg
from dotenv import load_dotenv

load_dotenv()


async def check():
    dsn = os.getenv("POSTGRES_DSN", "").replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(dsn)

    print("=== Ingestion Progress (updated yesterday March 18) ===")
    rows = await conn.fetch(
        "SELECT source_object_key, status, updated_at "
        "FROM ingestion_progress "
        "WHERE updated_at::date = '2026-03-18' "
        "ORDER BY updated_at DESC LIMIT 20"
    )
    for r in rows:
        print(f"  key={r['source_object_key']}  status={r['status']}  updated={r['updated_at']}")
    if not rows:
        print("  (no records updated yesterday)")

    print()
    print("=== Latest ingestion_progress updates (any date) ===")
    latest = await conn.fetch(
        "SELECT source_object_key, status, updated_at "
        "FROM ingestion_progress ORDER BY updated_at DESC LIMIT 10"
    )
    for r in latest:
        print(f"  key={r['source_object_key']}  status={r['status']}  updated={r['updated_at']}")

    print()
    print("=== Expired user_memory rows still in DB ===")
    mem_count = await conn.fetchval(
        "SELECT COUNT(*) FROM user_memory "
        "WHERE expires_at IS NOT NULL AND expires_at < now()"
    )
    print(f"  Count: {mem_count}")

    await conn.close()


asyncio.run(check())
