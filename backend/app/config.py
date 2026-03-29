from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_env_file() -> None:
    env_path = Path(".env")
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_env_file()


def _as_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _as_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class DubaiPulseSettings:
    ckan_base_url: str = os.getenv(
        "CKAN_BASE_URL",
        "https://www.dubaipulse.gov.ae/api/3/action",
    ).rstrip("/")
    download_dir: str = os.getenv("DOWNLOAD_DIR", "./data/dubaipulse")
    chunk_size_mb: int = _as_int("CHUNK_SIZE_MB", 32)
    retry_max: int = _as_int("RETRY_MAX", 5)
    throttle_ms: int = _as_int("THROTTLE_MS", 250)
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./jobs.db")
    minio_bucket: str = os.getenv("DUBAIPULSE_MINIO_BUCKET", "real-estate")
    minio_prefix: str = os.getenv("DUBAIPULSE_MINIO_PREFIX", "raw-docs/dubaipulse")
    source_links_file: str = os.getenv("DUBAIPULSE_SOURCE_LINKS_FILE", "DOWNLOAD_DATA.md")
    source_sync_enabled: bool = _as_bool("DUBAIPULSE_SYNC_ENABLED", False)
    source_sync_hour: int = _as_int("DUBAIPULSE_SYNC_HOUR", 3)
    source_sync_minute: int = _as_int("DUBAIPULSE_SYNC_MINUTE", 0)

    @property
    def chunk_size_bytes(self) -> int:
        mb = max(1, self.chunk_size_mb)
        return mb * 1024 * 1024


settings = DubaiPulseSettings()
