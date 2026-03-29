from __future__ import annotations

import hashlib
import os
import re
import socket
import time
from collections.abc import Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class RetryableHTTPError(RuntimeError):
    def __init__(self, status_code: int):
        super().__init__(f"HTTP {status_code}")
        self.status_code = status_code


def safe_name(value: str, fallback: str = "file") -> str:
    normalized = (value or "").strip().lower()
    normalized = re.sub(r"[^a-z0-9._-]+", "_", normalized)
    normalized = normalized.strip("._-")
    if not normalized:
        normalized = fallback
    return normalized[:180]


def short_url_hash(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8", errors="ignore")).hexdigest()[:8]


def is_csv_resource(resource: dict) -> bool:
    fmt = str(resource.get("format") or "").strip().lower()
    url = str(resource.get("url") or "").strip().lower()
    return fmt == "csv" or url.endswith(".csv")


def download_with_resume(
    url: str,
    destination: str,
    chunk_size: int,
    retry_max: int,
    timeout: tuple[int, int] = (10, 60),
    progress_callback: Callable[[int], None] | None = None,
) -> tuple[str, int]:
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    part_path = f"{destination}.part"

    attempt = 0
    while True:
        existing_bytes = os.path.getsize(part_path) if os.path.exists(part_path) else 0
        headers: dict[str, str] = {}
        if existing_bytes > 0:
            headers["Range"] = f"bytes={existing_bytes}-"

        try:
            request = Request(url=url, headers=headers, method="GET")
            read_timeout = max(timeout[0], timeout[1], 1)
            with urlopen(request, timeout=read_timeout) as response:
                status_code = int(response.getcode() or 0)

                if status_code in (401, 403):
                    return f"forbidden({status_code})", 0

                if existing_bytes > 0 and status_code == 200:
                    if os.path.exists(part_path):
                        os.remove(part_path)
                    existing_bytes = 0
                    continue

                if status_code == 429 or 500 <= status_code < 600:
                    raise RetryableHTTPError(status_code)

                mode = "ab" if existing_bytes > 0 else "wb"
                with open(part_path, mode) as output_file:
                    while True:
                        chunk = response.read(chunk_size)
                        if not chunk:
                            break
                        output_file.write(chunk)
                        if progress_callback:
                            progress_callback(len(chunk))

            os.replace(part_path, destination)
            return "ok", os.path.getsize(destination)

        except HTTPError as exc:
            if exc.code in (401, 403):
                return f"forbidden({exc.code})", 0
            if exc.code == 429 or 500 <= int(exc.code) < 600:
                pass
            else:
                return f"error(http_{exc.code})", 0
        except RetryableHTTPError:
            pass
        except (URLError, TimeoutError, socket.timeout):
            pass
        except OSError as exc:
            return f"error({exc})", 0

        if attempt >= retry_max:
            return f"error(retries_exhausted_after_{retry_max})", 0

        sleep_seconds = min(2**attempt, 20)
        time.sleep(sleep_seconds)
        attempt += 1
