from __future__ import annotations

import uuid

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel

from app.auth_utils import get_active_session
from app.settings import settings


router = APIRouter(prefix="/api/history", tags=["history"])


@router.get("/conversations")
async def list_conversations(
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
                SELECT
                    c.id,
                    c.title,
                    c.created_at,
                    c.updated_at,
                    (
                        SELECT m.content
                        FROM chat_messages m
                        WHERE m.conversation_id = c.id AND m.role = 'user'
                        ORDER BY m.created_at ASC, m.id ASC
                        LIMIT 1
                    ) AS first_question,
                    (
                        SELECT m.content
                        FROM chat_messages m
                        WHERE m.conversation_id = c.id
                        ORDER BY m.created_at DESC, m.id DESC
                        LIMIT 1
                    ) AS last_message
                FROM chat_conversations c
                WHERE c.user_id = $1
                ORDER BY c.updated_at DESC, c.id DESC
                LIMIT $2
                """,
                session["user_id"],
                safe_limit,
            )
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"List conversations failed: {exc}") from exc

    return {
        "conversations": [
            {
                "conversation_id": str(row["id"]),
                "title": row["title"] or row["first_question"],
                "first_question": row["first_question"],
                "last_message": row["last_message"],
                "created_at": row["created_at"].isoformat() if row["created_at"] else None,
                "updated_at": row["updated_at"].isoformat() if row["updated_at"] else None,
            }
            for row in rows
        ]
    }


@router.get("/conversations/{conversation_id}/messages")
async def get_conversation_messages(
    conversation_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
    limit: int = 100,
):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    safe_limit = max(1, min(limit, 500))
    try:
        conversation_uuid = uuid.UUID(conversation_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="conversation_id must be a valid UUID") from exc

    try:
        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, authorization)
            owner = await conn.fetchval(
                "SELECT user_id FROM chat_conversations WHERE id = $1",
                conversation_uuid,
            )
            if owner is None:
                raise HTTPException(status_code=404, detail="Conversation not found")
            if owner != session["user_id"]:
                raise HTTPException(status_code=403, detail="Conversation does not belong to user")

            rows = await conn.fetch(
                """
                SELECT id, role, content, created_at
                FROM chat_messages
                WHERE conversation_id = $1
                ORDER BY created_at ASC, id ASC
                LIMIT $2
                """,
                conversation_uuid,
                safe_limit,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Get messages failed: {exc}") from exc

    return {
        "conversation_id": str(conversation_uuid),
        "messages": [
            {
                "id": int(row["id"]),
                "role": row["role"],
                "content": row["content"],
                "created_at": row["created_at"].isoformat() if row["created_at"] else None,
            }
            for row in rows
        ],
    }


class RenameConversationRequest(BaseModel):
    title: str


@router.patch("/conversations/{conversation_id}")
async def rename_conversation(
    conversation_id: str,
    body: RenameConversationRequest,
    request: Request,
    authorization: str | None = Header(default=None),
):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    try:
        conversation_uuid = uuid.UUID(conversation_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="conversation_id must be a valid UUID") from exc

    title = body.title.strip()
    if not title:
        raise HTTPException(status_code=422, detail="title must not be empty")

    try:
        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, authorization)
            owner = await conn.fetchval(
                "SELECT user_id FROM chat_conversations WHERE id = $1",
                conversation_uuid,
            )
            if owner is None:
                raise HTTPException(status_code=404, detail="Conversation not found")
            if owner != session["user_id"]:
                raise HTTPException(status_code=403, detail="Conversation does not belong to user")

            await conn.execute(
                "UPDATE chat_conversations SET title = $1, updated_at = now() WHERE id = $2",
                title,
                conversation_uuid,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Rename conversation failed: {exc}") from exc

    return {"conversation_id": str(conversation_uuid), "title": title}


@router.delete("/conversations/{conversation_id}")
async def delete_conversation(
    conversation_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    try:
        conversation_uuid = uuid.UUID(conversation_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="conversation_id must be a valid UUID") from exc

    try:
        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, authorization)
            owner = await conn.fetchval(
                "SELECT user_id FROM chat_conversations WHERE id = $1",
                conversation_uuid,
            )
            if owner is None:
                raise HTTPException(status_code=404, detail="Conversation not found")
            if owner != session["user_id"]:
                raise HTTPException(status_code=403, detail="Conversation does not belong to user")

            await conn.execute(
                "DELETE FROM chat_conversations WHERE id = $1",
                conversation_uuid,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Delete conversation failed: {exc}") from exc

    return {"conversation_id": str(conversation_uuid), "status": "deleted"}


def _build_share_urls(request: Request, share_id: uuid.UUID) -> tuple[str, str | None]:
    api_share_url = str(request.url_for("get_shared_conversation", share_id=str(share_id)))
    frontend_base = getattr(settings, "frontend_share_base_url", "").strip()
    if not frontend_base:
        return api_share_url, None
    frontend_url = f"{frontend_base.rstrip('/')}/{share_id}"
    return api_share_url, frontend_url


@router.post("/conversations/{conversation_id}/share")
async def create_conversation_share(
    conversation_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    try:
        conversation_uuid = uuid.UUID(conversation_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="conversation_id must be a valid UUID") from exc

    try:
        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, authorization)
            owner = await conn.fetchval(
                "SELECT user_id FROM chat_conversations WHERE id = $1",
                conversation_uuid,
            )
            if owner is None:
                raise HTTPException(status_code=404, detail="Conversation not found")
            if owner != session["user_id"]:
                raise HTTPException(status_code=403, detail="Conversation does not belong to user")

            share = await conn.fetchrow(
                """
                INSERT INTO app_shared_conversations (
                    id, conversation_id, owner_user_id, is_active, created_at, updated_at
                )
                VALUES (gen_random_uuid(), $1, $2, TRUE, now(), now())
                ON CONFLICT (conversation_id) DO UPDATE
                SET
                    id = gen_random_uuid(),
                    owner_user_id = EXCLUDED.owner_user_id,
                    is_active = TRUE,
                    updated_at = now()
                RETURNING id, created_at, updated_at
                """,
                conversation_uuid,
                session["user_id"],
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Create share link failed: {exc}") from exc

    api_share_url, frontend_share_url = _build_share_urls(request, share["id"])
    return {
        "conversation_id": str(conversation_uuid),
        "share_id": str(share["id"]),
        "is_active": True,
        "share_url": frontend_share_url or api_share_url,
        "api_share_url": api_share_url,
        "frontend_share_url": frontend_share_url,
        "created_at": share["created_at"].isoformat() if share["created_at"] else None,
        "updated_at": share["updated_at"].isoformat() if share["updated_at"] else None,
    }


@router.get("/conversations/{conversation_id}/share")
async def get_conversation_share(
    conversation_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    try:
        conversation_uuid = uuid.UUID(conversation_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="conversation_id must be a valid UUID") from exc

    try:
        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, authorization)
            owner = await conn.fetchval(
                "SELECT user_id FROM chat_conversations WHERE id = $1",
                conversation_uuid,
            )
            if owner is None:
                raise HTTPException(status_code=404, detail="Conversation not found")
            if owner != session["user_id"]:
                raise HTTPException(status_code=403, detail="Conversation does not belong to user")

            share = await conn.fetchrow(
                """
                SELECT id, is_active, created_at, updated_at
                FROM app_shared_conversations
                WHERE conversation_id = $1
                LIMIT 1
                """,
                conversation_uuid,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Get share link failed: {exc}") from exc

    if share is None:
        return {
            "conversation_id": str(conversation_uuid),
            "share_id": None,
            "is_active": False,
            "share_url": None,
            "api_share_url": None,
            "frontend_share_url": None,
            "created_at": None,
            "updated_at": None,
        }

    api_share_url, frontend_share_url = _build_share_urls(request, share["id"])
    return {
        "conversation_id": str(conversation_uuid),
        "share_id": str(share["id"]),
        "is_active": bool(share["is_active"]),
        "share_url": (frontend_share_url or api_share_url) if share["is_active"] else None,
        "api_share_url": api_share_url if share["is_active"] else None,
        "frontend_share_url": frontend_share_url if share["is_active"] else None,
        "created_at": share["created_at"].isoformat() if share["created_at"] else None,
        "updated_at": share["updated_at"].isoformat() if share["updated_at"] else None,
    }


@router.delete("/conversations/{conversation_id}/share")
async def revoke_conversation_share(
    conversation_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    try:
        conversation_uuid = uuid.UUID(conversation_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="conversation_id must be a valid UUID") from exc

    try:
        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, authorization)
            owner = await conn.fetchval(
                "SELECT user_id FROM chat_conversations WHERE id = $1",
                conversation_uuid,
            )
            if owner is None:
                raise HTTPException(status_code=404, detail="Conversation not found")
            if owner != session["user_id"]:
                raise HTTPException(status_code=403, detail="Conversation does not belong to user")

            updated = await conn.fetchval(
                """
                UPDATE app_shared_conversations
                SET is_active = FALSE, updated_at = now()
                WHERE conversation_id = $1
                RETURNING id
                """,
                conversation_uuid,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Revoke share link failed: {exc}") from exc

    if updated is None:
        return {"conversation_id": str(conversation_uuid), "status": "no_share_link"}
    return {"conversation_id": str(conversation_uuid), "status": "revoked"}


@router.get("/shared/{share_id}", name="get_shared_conversation")
async def get_shared_conversation(
    share_id: str,
    request: Request,
    limit: int = 300,
):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    safe_limit = max(1, min(limit, 1000))
    try:
        share_uuid = uuid.UUID(share_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="share_id must be a valid UUID") from exc

    try:
        async with pool.acquire() as conn:
            share = await conn.fetchrow(
                """
                SELECT conversation_id, is_active, created_at, updated_at
                FROM app_shared_conversations
                WHERE id = $1
                LIMIT 1
                """,
                share_uuid,
            )
            if share is None or not share["is_active"]:
                raise HTTPException(status_code=404, detail="Shared conversation not found")

            rows = await conn.fetch(
                """
                SELECT id, role, content, created_at
                FROM chat_messages
                WHERE conversation_id = $1
                ORDER BY created_at ASC, id ASC
                LIMIT $2
                """,
                share["conversation_id"],
                safe_limit,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Get shared conversation failed: {exc}") from exc

    return {
        "share_id": str(share_uuid),
        "conversation_id": str(share["conversation_id"]),
        "messages": [
            {
                "id": int(row["id"]),
                "role": row["role"],
                "content": row["content"],
                "created_at": row["created_at"].isoformat() if row["created_at"] else None,
            }
            for row in rows
        ],
        "shared_at": share["created_at"].isoformat() if share["created_at"] else None,
        "updated_at": share["updated_at"].isoformat() if share["updated_at"] else None,
    }


@router.get("/shared/{share_id}/preview")
async def get_shared_conversation_preview(
    share_id: str,
    request: Request,
):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    try:
        share_uuid = uuid.UUID(share_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="share_id must be a valid UUID") from exc

    try:
        async with pool.acquire() as conn:
            share = await conn.fetchrow(
                """
                SELECT conversation_id, is_active, created_at, updated_at
                FROM app_shared_conversations
                WHERE id = $1
                LIMIT 1
                """,
                share_uuid,
            )
            if share is None or not share["is_active"]:
                raise HTTPException(status_code=404, detail="Shared conversation not found")

            preview = await conn.fetchrow(
                """
                SELECT
                    (
                        SELECT m.content
                        FROM chat_messages m
                        WHERE m.conversation_id = $1 AND m.role = 'user'
                        ORDER BY m.created_at ASC, m.id ASC
                        LIMIT 1
                    ) AS first_question,
                    (
                        SELECT m.content
                        FROM chat_messages m
                        WHERE m.conversation_id = $1
                        ORDER BY m.created_at DESC, m.id DESC
                        LIMIT 1
                    ) AS last_message,
                    (
                        SELECT count(*)
                        FROM chat_messages m
                        WHERE m.conversation_id = $1
                    ) AS message_count
                """,
                share["conversation_id"],
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Get shared preview failed: {exc}") from exc

    return {
        "share_id": str(share_uuid),
        "conversation_id": str(share["conversation_id"]),
        "first_question": preview["first_question"] if preview else None,
        "last_message": preview["last_message"] if preview else None,
        "message_count": int(preview["message_count"] or 0) if preview else 0,
        "shared_at": share["created_at"].isoformat() if share["created_at"] else None,
        "updated_at": share["updated_at"].isoformat() if share["updated_at"] else None,
    }
