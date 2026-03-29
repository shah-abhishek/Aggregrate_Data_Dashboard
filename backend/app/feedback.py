from __future__ import annotations

from datetime import datetime
from typing import Literal

import asyncpg
from fastapi import APIRouter, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.auth_utils import get_active_session
from app.settings import settings


router = APIRouter(prefix="/api/feedback", tags=["feedback"])


# --------------- Pydantic models ---------------

class FeedbackCreateRequest(BaseModel):
    message_id: int = Field(ge=1)
    conversation_id: str | None = None
    rating: Literal["thumbs_up", "thumbs_down"]
    reason: str | None = Field(default=None, max_length=1000)


# --------------- Helpers ---------------

def _verify_admin_token(token: str | None) -> None:
    expected = settings.admin_api_token
    if not expected:
        raise HTTPException(status_code=503, detail="Admin token not configured")
    if not token or token != expected:
        raise HTTPException(status_code=401, detail="Invalid admin token")


# --------------- Endpoints ---------------

@router.post("", status_code=status.HTTP_201_CREATED)
async def submit_feedback(
    payload: FeedbackCreateRequest,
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

            # Validate that the message exists and belongs to user's conversation
            msg_row = await conn.fetchrow(
                """
                SELECT m.id, m.role, m.conversation_id, c.user_id
                FROM chat_messages m
                JOIN chat_conversations c ON c.id = m.conversation_id
                WHERE m.id = $1
                """,
                payload.message_id,
            )
            if msg_row is None:
                raise HTTPException(status_code=404, detail="Message not found")
            if msg_row["user_id"] != user_id:
                raise HTTPException(status_code=403, detail="Message does not belong to user")
            if msg_row["role"] != "assistant":
                raise HTTPException(status_code=422, detail="Feedback can only be given on assistant messages")

            conversation_id = msg_row["conversation_id"]

            # Check for duplicate feedback
            existing = await conn.fetchval(
                "SELECT id FROM user_feedback WHERE user_id = $1 AND message_id = $2",
                user_id,
                payload.message_id,
            )
            if existing is not None:
                raise HTTPException(status_code=409, detail="Feedback already submitted for this message")

            row = await conn.fetchrow(
                """
                INSERT INTO user_feedback (user_id, message_id, conversation_id, rating, reason)
                VALUES ($1, $2, $3, $4, $5)
                RETURNING id, message_id, conversation_id, rating, reason, created_at
                """,
                user_id,
                payload.message_id,
                conversation_id,
                payload.rating,
                payload.reason,
            )
    except HTTPException:
        raise
    except asyncpg.UniqueViolationError:
        raise HTTPException(status_code=409, detail="Feedback already submitted for this message")
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Submit feedback failed: {exc}") from exc

    return {
        "id": int(row["id"]),
        "message_id": int(row["message_id"]),
        "conversation_id": str(row["conversation_id"]) if row["conversation_id"] else None,
        "rating": row["rating"],
        "reason": row["reason"],
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
    }


@router.get("")
async def list_feedback(
    request: Request,
    limit: int = 50,
    offset: int = 0,
    rating: Literal["thumbs_up", "thumbs_down"] | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    x_admin_token: str | None = Header(default=None, alias="x-admin-token"),
):
    _verify_admin_token(x_admin_token)

    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    safe_limit = max(1, min(limit, 500))
    safe_offset = max(0, offset)

    where_clauses = []
    params: list = []
    idx = 1

    if rating is not None:
        where_clauses.append(f"f.rating = ${idx}")
        params.append(rating)
        idx += 1

    if date_from:
        try:
            dt = datetime.fromisoformat(date_from)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"Invalid date_from: {exc}") from exc
        where_clauses.append(f"f.created_at >= ${idx}")
        params.append(dt)
        idx += 1

    if date_to:
        try:
            dt = datetime.fromisoformat(date_to)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"Invalid date_to: {exc}") from exc
        where_clauses.append(f"f.created_at <= ${idx}")
        params.append(dt)
        idx += 1

    where_sql = ""
    if where_clauses:
        where_sql = "WHERE " + " AND ".join(where_clauses)

    try:
        async with pool.acquire() as conn:
            total = await conn.fetchval(
                f"SELECT count(*) FROM user_feedback f {where_sql}",
                *params,
            )

            rows = await conn.fetch(
                f"""
                SELECT f.id, f.user_id, f.message_id, f.conversation_id,
                       f.rating, f.reason, f.created_at,
                       u.email AS user_email
                FROM user_feedback f
                LEFT JOIN app_users u ON u.id = f.user_id
                {where_sql}
                ORDER BY f.created_at DESC
                LIMIT ${idx} OFFSET ${idx + 1}
                """,
                *params,
                safe_limit,
                safe_offset,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"List feedback failed: {exc}") from exc

    return {
        "total": total,
        "limit": safe_limit,
        "offset": safe_offset,
        "feedback": [
            {
                "id": int(r["id"]),
                "user_id": str(r["user_id"]),
                "user_email": r["user_email"],
                "message_id": int(r["message_id"]) if r["message_id"] else None,
                "conversation_id": str(r["conversation_id"]) if r["conversation_id"] else None,
                "rating": r["rating"],
                "reason": r["reason"],
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            }
            for r in rows
        ],
    }
