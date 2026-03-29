"""Quick script to check DLD data and embedding progress."""
import asyncio
import asyncpg


async def main():
    conn = await asyncpg.connect("postgresql://web_ai_analyst_user:varaisys%2312@192.168.29.58:5432/web_ai_analyst_db")

    # 1. Ingestion progress status
    try:
        rows = await conn.fetch(
            "SELECT source_object_key, status, updated_at "
            "FROM ingestion_progress "
            "WHERE source_bucket = 'dld-api' "
            "ORDER BY updated_at DESC"
        )
        print("=== Ingestion Progress (DLD) ===")
        if rows:
            for r in rows:
                print(f"  {r['source_object_key']}: {r['status']}  (updated: {r['updated_at']})")
        else:
            print("  No ingestion_progress records for dld-api")
    except Exception as e:
        print(f"  (ingestion_progress table not found or error: {e})")

    print()

    # 2. Staged vs Embedded counts
    raw_rows = await conn.fetch(
        "SELECT source_object_key, COUNT(1) as cnt "
        "FROM rag_documents_raw "
        "WHERE source_bucket = 'dld-api' "
        "GROUP BY source_object_key ORDER BY source_object_key"
    )
    emb_rows = await conn.fetch(
        "SELECT source_object_key, COUNT(1) as cnt "
        "FROM rag_documents "
        "WHERE source_bucket = 'dld-api' "
        "GROUP BY source_object_key ORDER BY source_object_key"
    )
    raw_map = {r['source_object_key']: r['cnt'] for r in raw_rows}
    emb_map = {r['source_object_key']: r['cnt'] for r in emb_rows}
    all_keys = sorted(set(raw_map) | set(emb_map))

    print("=== Staged vs Embedded (DLD) ===")
    print(f"  {'Endpoint':<25} {'Staged':>10} {'Embedded':>10} {'Status'}")
    print(f"  {'-'*25} {'-'*10} {'-'*10} {'-'*15}")
    for key in all_keys:
        staged = raw_map.get(key, 0)
        embedded = emb_map.get(key, 0)
        if embedded == 0:
            status = "NOT STARTED"
        elif embedded < staged:
            status = f"IN PROGRESS ({embedded*100//staged}%)"
        else:
            status = "DONE"
        print(f"  {key:<25} {staged:>10} {embedded:>10} {status}")

    total_raw = sum(raw_map.values())
    total_emb = sum(emb_map.values())
    print(f"  {'TOTAL':<25} {total_raw:>10} {total_emb:>10}")

    await conn.close()


asyncio.run(main())
