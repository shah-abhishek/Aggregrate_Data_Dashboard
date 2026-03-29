from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException, Request

from app.auth_utils import get_active_session


router = APIRouter(prefix="/api", tags=["privacy"])


@router.delete("/account")
async def delete_account(
    request: Request,
    authorization: str | None = Header(default=None),
):
    """
    Permanently delete the authenticated user's account and all associated data.
    This action is irreversible.
    """
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    try:
        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, authorization)
            user_id = session["user_id"]

            async with conn.transaction():
                # 1. Delete feedback
                await conn.execute(
                    "DELETE FROM user_feedback WHERE user_id = $1", user_id
                )

                # 2. Delete memory
                await conn.execute(
                    "DELETE FROM user_memory WHERE user_id = $1", user_id
                )

                # 2b. Delete agentic memory profile
                await conn.execute(
                    "DELETE FROM user_memory_profiles WHERE user_id = $1", user_id
                )

                # 3. Delete onboarding answers
                await conn.execute(
                    "DELETE FROM onboarding_answers WHERE user_id = $1", user_id
                )

                # 4. Delete profile
                await conn.execute(
                    "DELETE FROM user_profiles WHERE user_id = $1", user_id
                )

                # 5. Delete bookmarks
                await conn.execute(
                    "DELETE FROM app_bookmarks WHERE user_id = $1", user_id
                )

                # 6. Delete shared conversations
                await conn.execute(
                    "DELETE FROM app_shared_conversations WHERE owner_user_id = $1",
                    user_id,
                )

                # 7. Delete agent state checkpoints for user's conversations
                await conn.execute(
                    """
                    DELETE FROM agent_state_checkpoints
                    WHERE conversation_id IN (
                        SELECT id FROM chat_conversations WHERE user_id = $1
                    )
                    """,
                    user_id,
                )

                # 8. Delete chat messages for user's conversations
                await conn.execute(
                    """
                    DELETE FROM chat_messages
                    WHERE conversation_id IN (
                        SELECT id FROM chat_conversations WHERE user_id = $1
                    )
                    """,
                    user_id,
                )

                # 9. Delete conversations
                await conn.execute(
                    "DELETE FROM chat_conversations WHERE user_id = $1", user_id
                )

                # 10. Delete sessions (cascades from app_users, but explicit for clarity)
                await conn.execute(
                    "DELETE FROM app_user_sessions WHERE user_id = $1", user_id
                )

                # 11. Delete password reset tokens
                await conn.execute(
                    "DELETE FROM app_password_reset_tokens WHERE user_id = $1",
                    user_id,
                )

                # 12. Delete the user account itself
                await conn.execute(
                    "DELETE FROM app_users WHERE id = $1", user_id
                )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail=f"Account deletion failed: {exc}"
        ) from exc

    return {"status": "account_deleted"}
