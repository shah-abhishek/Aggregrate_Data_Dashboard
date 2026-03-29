from __future__ import annotations

import json
import uuid

import asyncpg
from fastapi import APIRouter, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.auth_utils import get_active_session


router = APIRouter(prefix="/api/bookmarks", tags=["bookmarks"])


class BookmarkCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    question: str | None = Field(default=None, max_length=5000)
    answer: str | None = Field(default=None, max_length=20000)
    conversation_id: str | None = Field(default=None, min_length=1)
    message_id: int | None = Field(default=None, ge=1)
    metadata: dict = Field(default_factory=dict)


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_bookmark(
    payload: BookmarkCreateRequest,
    request: Request,
    authorization: str | None = Header(default=None),
):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    conversation_id: uuid.UUID | None = None
    if payload.conversation_id:
        try:
            conversation_id = uuid.UUID(payload.conversation_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="conversation_id must be a valid UUID") from exc

    try:
        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, authorization)
            if conversation_id is not None:
                owner = await conn.fetchval(
                    "SELECT user_id FROM chat_conversations WHERE id = $1",
                    conversation_id,
                )
                if owner is None:
                    raise HTTPException(status_code=404, detail="Conversation not found")
                if owner != session["user_id"]:
                    raise HTTPException(status_code=403, detail="Conversation does not belong to user")
            if payload.message_id is not None:
                message_row = await conn.fetchrow(
                    """
                    SELECT m.conversation_id, c.user_id
                    FROM chat_messages m
                    JOIN chat_conversations c ON c.id = m.conversation_id
                    WHERE m.id = $1
                    """,
                    payload.message_id,
                )
                if message_row is None:
                    raise HTTPException(status_code=404, detail="Message not found")
                if message_row["user_id"] != session["user_id"]:
                    raise HTTPException(status_code=403, detail="Message does not belong to user")
                if (
                    conversation_id is not None
                    and message_row["conversation_id"] != conversation_id
                ):
                    raise HTTPException(
                        status_code=422,
                        detail="message_id does not belong to conversation_id",
                    )
                if conversation_id is None:
                    conversation_id = message_row["conversation_id"]

            metadata_json = json.dumps(payload.metadata, default=str, allow_nan=False)
            row = await conn.fetchrow(
                """
                INSERT INTO app_bookmarks (
                    user_id, title, question, answer, conversation_id, message_id, metadata
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb)
                RETURNING id, title, question, answer, conversation_id, message_id, metadata, created_at
                """,
                session["user_id"],
                payload.title.strip(),
                payload.question,
                payload.answer,
                conversation_id,
                payload.message_id,
                metadata_json,
            )
    except HTTPException:
        raise
    except asyncpg.ForeignKeyViolationError as exc:
        raise HTTPException(
            status_code=422,
            detail="message_id or conversation_id is invalid",
        ) from exc
    except asyncpg.DataError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid bookmark payload: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Create bookmark failed: {exc}") from exc

    return {
        "id": str(row["id"]),
        "title": row["title"],
        "question": row["question"],
        "answer": row["answer"],
        "conversation_id": str(row["conversation_id"]) if row["conversation_id"] else None,
        "message_id": row["message_id"],
        "metadata": row["metadata"] or {},
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
    }


@router.get("")
async def list_bookmarks(
    request: Request,
    authorization: str | None = Header(default=None),
    limit: int = 50,
):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    safe_limit = max(1, min(limit, 200))

    try:
        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, authorization)
            rows = await conn.fetch(
                """
                SELECT id, title, question, answer, conversation_id, message_id, metadata, created_at
                FROM app_bookmarks
                WHERE user_id = $1
                ORDER BY created_at DESC, id DESC
                LIMIT $2
                """,
                session["user_id"],
                safe_limit,
            )
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"List bookmarks failed: {exc}") from exc

    return {
        "bookmarks": [
            {
                "id": str(row["id"]),
                "title": row["title"],
                "question": row["question"],
                "answer": row["answer"],
                "conversation_id": str(row["conversation_id"]) if row["conversation_id"] else None,
                "message_id": row["message_id"],
                "metadata": row["metadata"] or {},
                "created_at": row["created_at"].isoformat() if row["created_at"] else None,
            }
            for row in rows
        ]
    }


@router.delete("/{bookmark_id}")
async def delete_bookmark(
    bookmark_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    try:
        bookmark_uuid = uuid.UUID(bookmark_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="bookmark_id must be a valid UUID") from exc

    try:
        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, authorization)
            deleted = await conn.fetchval(
                """
                DELETE FROM app_bookmarks
                WHERE id = $1 AND user_id = $2
                RETURNING id
                """,
                bookmark_uuid,
                session["user_id"],
            )
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Delete bookmark failed: {exc}") from exc

    if deleted is None:
        raise HTTPException(status_code=404, detail="Bookmark not found")
    return {"status": "deleted", "id": str(bookmark_uuid)}
