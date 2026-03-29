"""
upload_data.py — Upload local CSV / PDF files to MinIO so the ARQ worker
                 automatically indexes them into the vector database.

Usage examples:
    python scripts/upload_data.py --file data/my_properties.csv
    python scripts/upload_data.py --folder data/raw/ --prefix raw-docs/my-data/2026-03-03
    python scripts/upload_data.py --help
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

# --------------------------------------------------------------------------- #
# Allow running from any directory inside the project                          #
# --------------------------------------------------------------------------- #
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from app.settings import settings  # noqa: E402 — must come after sys.path patch


SUPPORTED_EXTENSIONS = {".csv", ".pdf", ".txt", ".json", ".jsonl"}


# --------------------------------------------------------------------------- #
# Helpers                                                                      #
# --------------------------------------------------------------------------- #

def _build_client():
    """Create and return a MinIO client using app settings."""
    from minio import Minio
    return Minio(
        settings.minio_endpoint,
        access_key=settings.minio_access_key,
        secret_key=settings.minio_secret_key,
        secure=settings.minio_secure,
    )


def _ensure_bucket(client, bucket: str) -> None:
    if not client.bucket_exists(bucket):
        client.make_bucket(bucket)
        print(f"  [created bucket] {bucket}")


def _object_key(prefix: str, file_path: Path) -> str:
    prefix = prefix.rstrip("/")
    if prefix:
        return f"{prefix}/{file_path.name}"
    return file_path.name


def _human_size(n_bytes: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n_bytes < 1024:
            return f"{n_bytes:.1f} {unit}"
        n_bytes /= 1024  # type: ignore[assignment]
    return f"{n_bytes:.1f} TB"


# --------------------------------------------------------------------------- #
# Core upload logic                                                             #
# --------------------------------------------------------------------------- #

def upload_file(
    client,
    file_path: Path,
    bucket: str,
    prefix: str,
    *,
    dry_run: bool = False,
) -> dict:
    """Upload a single file and return a status record."""
    object_key = _object_key(prefix, file_path)
    size = file_path.stat().st_size

    if dry_run:
        return {
            "file": file_path.name,
            "size": _human_size(size),
            "destination": f"{bucket}/{object_key}",
            "status": "DRY-RUN (not uploaded)",
        }

    try:
        client.fput_object(bucket, object_key, str(file_path))
        return {
            "file": file_path.name,
            "size": _human_size(size),
            "destination": f"{bucket}/{object_key}",
            "status": "✓ uploaded",
        }
    except Exception as exc:
        return {
            "file": file_path.name,
            "size": _human_size(size),
            "destination": f"{bucket}/{object_key}",
            "status": f"✗ ERROR: {exc}",
        }


def collect_files(args: argparse.Namespace) -> list[Path]:
    """Gather all files to upload from --file and --folder args."""
    files: list[Path] = []

    if args.file:
        for f in args.file:
            p = Path(f)
            if not p.is_file():
                print(f"  [skip] --file {f} does not exist or is not a file")
                continue
            if p.suffix.lower() not in SUPPORTED_EXTENSIONS:
                print(f"  [skip] {p.name} — unsupported extension (supported: {', '.join(SUPPORTED_EXTENSIONS)})")
                continue
            files.append(p)

    if args.folder:
        for folder in args.folder:
            d = Path(folder)
            if not d.is_dir():
                print(f"  [skip] --folder {folder} does not exist or is not a directory")
                continue
            for child in sorted(d.rglob("*")):
                if child.is_file() and child.suffix.lower() in SUPPORTED_EXTENSIONS:
                    files.append(child)

    return files


# --------------------------------------------------------------------------- #
# Pretty-print results table                                                   #
# --------------------------------------------------------------------------- #

def print_table(results: list[dict]) -> None:
    if not results:
        return
    col_widths = {
        "file": max(len(r["file"]) for r in results),
        "size": max(len(r["size"]) for r in results),
        "destination": max(len(r["destination"]) for r in results),
        "status": max(len(r["status"]) for r in results),
    }
    header = (
        f"{'File':<{col_widths['file']}}  "
        f"{'Size':>{col_widths['size']}}  "
        f"{'MinIO Destination':<{col_widths['destination']}}  "
        f"Status"
    )
    print("\n" + header)
    print("-" * (len(header) + 10))
    for r in results:
        print(
            f"{r['file']:<{col_widths['file']}}  "
            f"{r['size']:>{col_widths['size']}}  "
            f"{r['destination']:<{col_widths['destination']}}  "
            f"{r['status']}"
        )


# --------------------------------------------------------------------------- #
# CLI                                                                          #
# --------------------------------------------------------------------------- #

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="upload_data",
        description=(
            "Upload local data files to MinIO so the agent's ARQ worker can ingest them.\n\n"
            "Supported formats: " + ", ".join(sorted(SUPPORTED_EXTENSIONS))
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--file", "-f",
        nargs="+",
        metavar="PATH",
        help="One or more file paths to upload.",
    )
    parser.add_argument(
        "--folder", "-d",
        nargs="+",
        metavar="DIR",
        help="One or more directories — all supported files inside are uploaded recursively.",
    )
    parser.add_argument(
        "--bucket", "-b",
        default=settings.cron_ingest_bucket,
        help=f"MinIO bucket name (default from .env: '{settings.cron_ingest_bucket}').",
    )
    parser.add_argument(
        "--prefix", "-p",
        default=settings.cron_ingest_prefix,
        help=f"Object prefix / folder path inside the bucket (default from .env: '{settings.cron_ingest_prefix}').",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be uploaded without actually uploading.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    if not args.file and not args.folder:
        print("Error: provide at least --file <path> or --folder <dir>.")
        print("Run with --help for usage information.")
        sys.exit(1)

    files = collect_files(args)
    if not files:
        print("No supported files found. Nothing to upload.")
        sys.exit(0)

    print(f"\nMinIO endpoint : {settings.minio_endpoint}")
    print(f"Bucket         : {args.bucket}")
    print(f"Prefix         : {args.prefix}")
    print(f"Files found    : {len(files)}")
    if args.dry_run:
        print("Mode           : DRY RUN (no files will be uploaded)\n")
    else:
        print()

    if not args.dry_run:
        try:
            client = _build_client()
            _ensure_bucket(client, args.bucket)
        except Exception as exc:
            print(f"Failed to connect to MinIO: {exc}")
            print("\nCheck MINIO_ENDPOINT, MINIO_ACCESS_KEY, MINIO_SECRET_KEY in your .env file.")
            sys.exit(1)
    else:
        client = None  # type: ignore[assignment]

    results = []
    for file_path in files:
        result = upload_file(client, file_path, args.bucket, args.prefix, dry_run=args.dry_run)
        results.append(result)

    print_table(results)

    succeeded = sum(1 for r in results if r["status"].startswith("✓"))
    failed = sum(1 for r in results if r["status"].startswith("✗"))
    print(f"\nDone. {succeeded} uploaded, {failed} failed, {len(results) - succeeded - failed} dry-run.")

    if not args.dry_run and succeeded > 0:
        print(
            "\nNext step: The ARQ worker will pick up new files automatically on its next cron run.\n"
            "To trigger ingestion immediately, run:\n"
            "  arq worker.WorkerSettings\n"
            "or enqueue manually via the admin API."
        )

    if failed > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
