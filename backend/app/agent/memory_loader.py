"""
Persistent user memory profile helpers.

Handles CRUD for the `user_memory_profiles` table introduced in the
agentic architecture update.
"""
from __future__ import annotations

import logging
from typing import Any

import asyncpg

logger = logging.getLogger("uvicorn.error")


async def load_memory_profile(
    conn: asyncpg.Connection,
    user_id: Any,
) -> dict | None:
    """Return the user_memory_profiles row as a plain dict, or None if not found."""
    row = await conn.fetchrow(
        """
        SELECT
            user_id,
            compressed_history,
            risk_tolerance_score,
            tracked_entities,
            updated_at
        FROM user_memory_profiles
        WHERE user_id = $1
        """,
        user_id,
    )
    if row is None:
        return None
    return {
        "user_id": str(row["user_id"]),
        "compressed_history": row["compressed_history"],
        "risk_tolerance_score": float(row["risk_tolerance_score"]),
        "tracked_entities": row["tracked_entities"] or [],
        "updated_at": row["updated_at"].isoformat() if row["updated_at"] else None,
    }


async def upsert_memory_profile(
    conn: asyncpg.Connection,
    user_id: Any,
    *,
    compressed_history: str | None = None,
    risk_tolerance_score: float | None = None,
    tracked_entities: list | None = None,
) -> dict:
    """
    Insert or update a user_memory_profiles row.
    Only non-None fields are updated.
    """
    import json as _json

    row = await conn.fetchrow(
        """
        INSERT INTO user_memory_profiles (user_id, compressed_history, risk_tolerance_score, tracked_entities, updated_at)
        VALUES ($1, $2, $3, $4, now())
        ON CONFLICT (user_id) DO UPDATE SET
            compressed_history   = COALESCE($2, user_memory_profiles.compressed_history),
            risk_tolerance_score = COALESCE($3, user_memory_profiles.risk_tolerance_score),
            tracked_entities     = COALESCE($4::jsonb, user_memory_profiles.tracked_entities),
            updated_at           = now()
        RETURNING user_id, compressed_history, risk_tolerance_score, tracked_entities, updated_at
        """,
        user_id,
        compressed_history,
        risk_tolerance_score,
        _json.dumps(tracked_entities) if tracked_entities is not None else None,
    )
    return {
        "user_id": str(row["user_id"]),
        "compressed_history": row["compressed_history"],
        "risk_tolerance_score": float(row["risk_tolerance_score"]),
        "tracked_entities": row["tracked_entities"] or [],
        "updated_at": row["updated_at"].isoformat() if row["updated_at"] else None,
    }


async def store_checkpoint(
    conn: asyncpg.Connection,
    *,
    thread_id: str,
    conversation_id: str | None,
    state_data: dict,
) -> None:
    """
    Persist an agent reasoning snapshot to `agent_state_checkpoints`.
    A UUID conversation_id is required for FK; None stores as NULL.
    """
    import json as _json
    import uuid as _uuid

    conv_uuid: _uuid.UUID | None = None
    if conversation_id:
        try:
            conv_uuid = _uuid.UUID(conversation_id)
        except ValueError:
            conv_uuid = None

    # Strip non-serialisable fields (db_pool) before storing.
    safe_state = {k: v for k, v in state_data.items() if k != "db_pool"}

    try:
        await conn.execute(
            """
            INSERT INTO agent_state_checkpoints (thread_id, conversation_id, state_data, created_at)
            VALUES ($1::uuid, $2, $3::jsonb, now())
            """,
            _uuid.UUID(thread_id),
            conv_uuid,
            _json.dumps(safe_state, default=str),
        )
    except Exception as exc:
        # Non-fatal — log but don't fail the overall request.
        logger.warning("agent_checkpoint_store_failed thread_id=%s error=%s", thread_id, exc)
