#!/usr/bin/env python3
"""
Embed all staged files one by one.

Queries ingestion_progress for status='staged', then calls POST /api/admin/embed-object
for each file and waits for it to complete before moving to the next.

Usage:
    python scripts/embed_staged_one_by_one.py [--dry-run] [--force] [--poll-interval 10]
"""

import argparse
import asyncio
import sys
import time
import urllib.parse

import asyncpg
import httpx

# ── config ─────────────────────────────────────────────────────────────────
import os as _os
API_BASE = _os.getenv("API_BASE_URL", "")
ADMIN_TOKEN = _os.getenv("ADMIN_API_TOKEN", "change-me")

# How often (seconds) to poll object-status while waiting for completion
DEFAULT_POLL_INTERVAL = 10
# Give up waiting after this many seconds
DEFAULT_TIMEOUT = 3600


async def get_staged_objects(dsn: str) -> list[tuple[str, str]]:
    """Return list of (bucket, object_key) with status='staged'."""
    conn = await asyncpg.connect(dsn)
    try:
        rows = await conn.fetch(
            """
            SELECT source_bucket, source_object_key, rows_total_estimate
            FROM ingestion_progress
            WHERE status = 'staged'
            ORDER BY rows_total_estimate ASC NULLS LAST
            """
        )
        return [(r["source_bucket"], r["source_object_key"], r["rows_total_estimate"]) for r in rows]
    finally:
        await conn.close()


async def trigger_embed(
    client: httpx.AsyncClient,
    api_base: str,
    token: str,
    bucket: str,
    object_key: str,
    dry_run: bool,
    force: bool,
) -> dict:
    resp = await client.post(
        f"{api_base}/api/admin/embed-object",
        headers={"X-Admin-Token": token},
        json={
            "bucket": bucket,
            "object_key": object_key,
            "dry_run": dry_run,
            "force": force,
        },
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()


async def wait_for_completion(
    client: httpx.AsyncClient,
    api_base: str,
    token: str,
    bucket: str,
    object_key: str,
    poll_interval: int,
    timeout: int,
) -> str:
    """Poll object-status until status is completed or failed. Returns final status."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = await client.get(
            f"{api_base}/api/admin/object-status",
            headers={"X-Admin-Token": token},
            params={"bucket": bucket, "object_key": object_key},
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
        status = (data.get("progress") or {}).get("status", "unknown")
        embedded = data.get("embedded_rows", 0)
        staged = data.get("staged_rows", 0)
        print(f"    status={status}  embedded={embedded}  staged={staged}")
        if status in ("completed", "failed"):
            return status
        await asyncio.sleep(poll_interval)
    return "timeout"


async def main():
    import os

    parser = argparse.ArgumentParser(description="Embed staged files one by one.")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be done without enqueuing")
    parser.add_argument("--force", action="store_true", help="Bypass job deduplication")
    parser.add_argument("--token", default=os.getenv("ADMIN_API_TOKEN", ADMIN_TOKEN), help="Admin API token")
    parser.add_argument("--api", default=os.getenv("API_BASE", API_BASE), help="API base URL")
    parser.add_argument("--dsn", default=os.getenv("POSTGRES_DSN"), help="PostgreSQL DSN")
    parser.add_argument("--poll-interval", type=int, default=DEFAULT_POLL_INTERVAL, help="Poll interval in seconds")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="Per-file timeout in seconds")
    parser.add_argument("--no-wait", action="store_true", help="Enqueue all without waiting for each to complete")
    args = parser.parse_args()

    if not args.dsn:
        # Try loading from .env file
        env_path = os.path.join(os.path.dirname(__file__), "..", ".env")
        if os.path.exists(env_path):
            with open(env_path) as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("POSTGRES_DSN="):
                        args.dsn = line.split("=", 1)[1].strip()
                        # asyncpg needs postgresql:// not postgresql+asyncpg://
                        args.dsn = args.dsn.replace("postgresql+asyncpg://", "postgresql://")
                        break

    if not args.dsn:
        print("ERROR: --dsn or POSTGRES_DSN env var required", file=sys.stderr)
        sys.exit(1)

    # Ensure asyncpg-compatible DSN
    dsn = args.dsn.replace("postgresql+asyncpg://", "postgresql://")

    print("Fetching staged objects from DB...")
    staged = await get_staged_objects(dsn)
    if not staged:
        print("No staged objects found. Nothing to do.")
        return

    print(f"Found {len(staged)} staged object(s) (ordered by row count asc):\n")
    for b, k, est in staged:
        est_str = str(est) if est is not None else "unknown"
        print(f"  [{est_str} rows]  {b}/{k}")
    print()

    if args.dry_run:
        print("[DRY RUN] Would trigger embedding for the above files.")
        return

    api_base = args.api

    async with httpx.AsyncClient() as client:
        for i, (bucket, object_key, est) in enumerate(staged, 1):
            est_str = str(est) if est is not None else "unknown"
            print(f"[{i}/{len(staged)}] ({est_str} rows) {bucket}/{object_key}")
            result = await trigger_embed(
                client, api_base, args.token, bucket, object_key,
                dry_run=False, force=args.force,
            )
            status = result.get("status", "unknown")
            print(f"  enqueue status: {status}")

            if status == "duplicate_or_already_present":
                print("  → already queued or completed, skipping wait")
                continue

            if args.no_wait:
                print("  → enqueued (not waiting for completion)")
                continue

            print(f"  → waiting for completion (poll every {args.poll_interval}s, timeout {args.timeout}s)...")
            final = await wait_for_completion(
                client, api_base, args.token, bucket, object_key,
                args.poll_interval, args.timeout,
            )
            if final == "completed":
                print(f"  ✓ completed\n")
            elif final == "failed":
                print(f"  ✗ FAILED — check ingestion_progress for error\n")
            else:
                print(f"  ✗ timed out after {args.timeout}s\n")

    print("Done.")


if __name__ == "__main__":
    asyncio.run(main())
