from __future__ import annotations

from urllib.parse import urlsplit

from minio import Minio

from app.settings import settings


def create_minio_client() -> Minio:
    endpoint = settings.minio_endpoint.strip()
    secure = settings.minio_secure

    # Accept both "host:port" and full URLs like "http://host:port".
    if "://" in endpoint:
        parsed = urlsplit(endpoint)
        if not parsed.hostname:
            raise ValueError("MINIO_ENDPOINT is invalid")
        endpoint = parsed.hostname
        if parsed.port is not None:
            endpoint = f"{endpoint}:{parsed.port}"
        secure = parsed.scheme.lower() == "https"

    return Minio(
        endpoint=endpoint,
        access_key=settings.minio_access_key,
        secret_key=settings.minio_secret_key,
        secure=secure,
    )
