import asyncio
from pathlib import Path
import sys

# Allow running this script directly from the repository root.
ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.db import ensure_db_schema  # noqa: E402


async def main() -> None:
    retries = 20
    delay_seconds = 1.5

    for attempt in range(1, retries + 1):
        try:
            await ensure_db_schema()
            break
        except Exception as exc:
            if attempt == retries:
                raise
            print(
                f"Waiting for Postgres ({attempt}/{retries})... {exc}",
                flush=True,
            )
            await asyncio.sleep(delay_seconds)

    print("Database schema is ready.")


if __name__ == "__main__":
    asyncio.run(main())
