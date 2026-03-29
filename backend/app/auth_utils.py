from __future__ import annotations

import hashlib

import asyncpg
from fastapi import HTTPException


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def extract_bearer_token(auth_header: str | None) -> str:
    if not auth_header:
        raise HTTPException(status_code=401, detail="Missing Authorization header")
    scheme, _, value = auth_header.partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        raise HTTPException(status_code=401, detail="Invalid Authorization header")
    return value.strip()


async def get_active_session(conn: asyncpg.Connection, authorization: str | None):
    token = extract_bearer_token(authorization)
    hashed = token_hash(token)
    row = await conn.fetchrow(
        """
        SELECT s.id AS session_id, u.id AS user_id, u.email, u.full_name
        FROM app_user_sessions s
        JOIN app_users u ON u.id = s.user_id
        WHERE s.token_hash = $1
          AND s.revoked_at IS NULL
          AND s.expires_at > now()
          AND u.is_active = TRUE
        LIMIT 1
        """,
        hashed,
    )
    if row is None:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    return row, hashed
