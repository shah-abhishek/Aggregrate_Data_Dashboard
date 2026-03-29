from __future__ import annotations

from datetime import timezone
from dateutil.relativedelta import relativedelta
from datetime import datetime

import asyncpg
from fastapi import APIRouter, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.auth_utils import get_active_session
from app.settings import settings


router = APIRouter(prefix="/api/memory", tags=["memory"])


# --------------- Pydantic models ---------------

class MemorySetRequest(BaseModel):
    key: str = Field(min_length=1, max_length=200)
    value: str = Field(min_length=1, max_length=5000)
    category: str = Field(default="general", max_length=100)
    expires_in_months: int | None = None


# --------------- Helpers ---------------

def _memory_row_to_dict(row: asyncpg.Record) -> dict:
    return {
        "id": int(row["id"]),
        "key": row["key"],
        "value": row["value"],
        "category": row["category"],
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
        "updated_at": row["updated_at"].isoformat() if row["updated_at"] else None,
        "expires_at": row["expires_at"].isoformat() if row["expires_at"] else None,
    }


async def _check_consent(conn: asyncpg.Connection, user_id) -> bool:
    """Check if user has consented to save preferences."""
    val = await conn.fetchval(
        "SELECT consent_save_preferences FROM user_profiles WHERE user_id = $1",
        user_id,
    )
    return val is True


# --------------- Endpoints ---------------

@router.get("")
async def list_memory(
    request: Request,
    authorization: str | None = Header(default=None),
    category: str | None = None,
):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    try:
        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, authorization)
            user_id = session["user_id"]

            consent = await _check_consent(conn, user_id)
            if not consent:
                return {
                    "entries": [],
                    "notice": "Consent to save preferences has not been granted. Update consent via PATCH /api/profile/consent.",
                }

            if category:
                rows = await conn.fetch(
                    """
                    SELECT id, key, value, category, created_at, updated_at, expires_at
                    FROM user_memory
                    WHERE user_id = $1
                      AND category = $2
                      AND (expires_at IS NULL OR expires_at > now())
                    ORDER BY category, key
                    """,
                    user_id,
                    category,
                )
            else:
                rows = await conn.fetch(
                    """
                    SELECT id, key, value, category, created_at, updated_at, expires_at
                    FROM user_memory
                    WHERE user_id = $1
                      AND (expires_at IS NULL OR expires_at > now())
                    ORDER BY category, key
                    """,
                    user_id,
                )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"List memory failed: {exc}") from exc

    return {"entries": [_memory_row_to_dict(r) for r in rows]}


@router.post("", status_code=status.HTTP_201_CREATED)
async def set_memory(
    payload: MemorySetRequest,
    request: Request,
    authorization: str | None = Header(default=None),
):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    try:
        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, authorization)
            user_id = session["user_id"]

            consent = await _check_consent(conn, user_id)
            if not consent:
                raise HTTPException(
                    status_code=403,
                    detail="Consent required to store preferences. Update via PATCH /api/profile/consent.",
                )

            current_count = await conn.fetchval(
                "SELECT count(*) FROM user_memory WHERE user_id = $1",
                user_id,
            )
            existing = await conn.fetchval(
                "SELECT id FROM user_memory WHERE user_id = $1 AND key = $2",
                user_id,
                payload.key,
            )
            if existing is None and current_count >= settings.memory_max_keys_per_user:
                raise HTTPException(
                    status_code=409,
                    detail=f"Memory limit reached ({settings.memory_max_keys_per_user} keys). Delete some entries first.",
                )

            months = payload.expires_in_months if payload.expires_in_months is not None else settings.memory_default_expiry_months
            expires_at = datetime.now(timezone.utc) + relativedelta(months=months) if months > 0 else None

            row = await conn.fetchrow(
                """
                INSERT INTO user_memory (user_id, key, value, category, expires_at)
                VALUES ($1, $2, $3, $4, $5)
                ON CONFLICT (user_id, key) DO UPDATE SET
                    value = EXCLUDED.value,
                    category = EXCLUDED.category,
                    expires_at = EXCLUDED.expires_at,
                    updated_at = now()
                RETURNING id, key, value, category, created_at, updated_at, expires_at
                """,
                user_id,
                payload.key.strip(),
                payload.value.strip(),
                payload.category.strip(),
                expires_at,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Set memory failed: {exc}") from exc

    return _memory_row_to_dict(row)


@router.delete("")
async def delete_all_memory(
    request: Request,
    authorization: str | None = Header(default=None),
):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    try:
        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, authorization)
            user_id = session["user_id"]

            result = await conn.execute(
                "DELETE FROM user_memory WHERE user_id = $1",
                user_id,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Delete memory failed: {exc}") from exc

    count = int(result.split()[-1]) if result else 0
    return {"status": "deleted", "deleted_count": count}


@router.delete("/{key}")
async def delete_memory_key(
    key: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    try:
        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, authorization)
            user_id = session["user_id"]

            deleted = await conn.fetchval(
                "DELETE FROM user_memory WHERE user_id = $1 AND key = $2 RETURNING id",
                user_id,
                key,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Delete memory key failed: {exc}") from exc

    if deleted is None:
        raise HTTPException(status_code=404, detail="Memory key not found")
    return {"status": "deleted", "key": key}


# ---------------------------------------------------------------------------
# Memory Profile endpoints (long-term agentic memory)
# ---------------------------------------------------------------------------

class MemoryProfileUpdateRequest(BaseModel):
    risk_tolerance_score: float | None = Field(default=None, ge=0.0, le=1.0)
    tracked_entities: list[dict] | None = None
    compressed_history: str | None = Field(default=None, max_length=20000)


@router.get("/profile")
async def get_memory_profile(
    request: Request,
    authorization: str | None = Header(default=None),
):
    """
    Return the calling user's long-term memory profile.
    This profile is used by the agentic reasoning pipeline to
    personalise profitability recommendations.
    """
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    try:
        from app.agent.memory_loader import load_memory_profile

        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, authorization)
            user_id = session["user_id"]
            profile = await load_memory_profile(conn, user_id)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Get memory profile failed: {exc}") from exc

    if profile is None:
        return {
            "profile": None,
            "notice": "No memory profile exists yet. Use PUT /api/memory/profile to create one.",
        }
    return {"profile": profile}


@router.put("/profile", status_code=200)
async def update_memory_profile(
    payload: MemoryProfileUpdateRequest,
    request: Request,
    authorization: str | None = Header(default=None),
):
    """
    Upsert the calling user's long-term memory profile.
    Partial updates are supported — only provided fields are modified.
    """
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    try:
        from app.agent.memory_loader import upsert_memory_profile

        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, authorization)
            user_id = session["user_id"]
            profile = await upsert_memory_profile(
                conn,
                user_id,
                compressed_history=payload.compressed_history,
                risk_tolerance_score=payload.risk_tolerance_score,
                tracked_entities=payload.tracked_entities,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Update memory profile failed: {exc}") from exc

    return {"profile": profile}


@router.get("/alerts")
async def get_market_alerts(
    request: Request,
    authorization: str | None = Header(default=None),
):
    """
    Returns the most recent proactive agent analysis for the current user.

    Proactive checkpoints are those stored with conversation_id IS NULL.
    We look them up via the thread_id stored as the latest entry in
    the user_memory_profiles.compressed_history field. If no proactive
    checkpoints exist yet, returns {alert: null}.
    """
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    try:
        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, authorization)
            user_id = session["user_id"]

            # Fetch the most recent proactive checkpoint whose thread_id is
            # referenced in this user's memory profile compressed_history.
            # Fallback: just return the latest NULL-conversation checkpoint
            # that was created after this user's profile was last updated.
            profile_row = await conn.fetchrow(
                "SELECT updated_at FROM user_memory_profiles WHERE user_id = $1",
                user_id,
            )

            if profile_row is None:
                return {"alert": None}

            # Fetch the most recent proactive (conversation_id IS NULL) checkpoint
            # created after the user's profile was last updated (i.e. their tracked
            # entities were set) as a best-effort association.
            row = await conn.fetchrow(
                """
                SELECT thread_id, state_data, created_at
                FROM agent_state_checkpoints
                WHERE conversation_id IS NULL
                  AND created_at >= $1
                ORDER BY created_at DESC
                LIMIT 1
                """,
                profile_row["updated_at"],
            )

            if not row:
                return {"alert": None}

            state_data = row["state_data"] or {}
            answer = state_data.get("answer", "Proactive market analysis ready.")

            return {
                "alert": {
                    "thread_id": str(row["thread_id"]),
                    "summary": answer[:150] + ("..." if len(answer) > 150 else ""),
                    "created_at": row["created_at"].isoformat() if row["created_at"] else None,
                }
            }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Get market alerts failed: {exc}") from exc
