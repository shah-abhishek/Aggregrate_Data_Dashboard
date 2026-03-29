from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.auth_utils import get_active_session, token_hash
from app.email_service import send_password_reset_email
from app.settings import settings


router = APIRouter(prefix="/api/auth", tags=["auth"])
logger = logging.getLogger(__name__)


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=256)
    full_name: str | None = Field(default=None, max_length=120)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=256)


class ForgotPasswordRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=20, max_length=512)
    new_password: str = Field(min_length=8, max_length=256)


def _normalize_email(value: str) -> str:
    return value.strip().lower()


def _hash_password(password: str) -> str:
    iterations = max(100_000, int(settings.auth_password_pbkdf2_iterations))
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        iterations,
    )
    return f"pbkdf2_sha256${iterations}${salt.hex()}${digest.hex()}"


def _verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, iters_raw, salt_hex, hash_hex = stored_hash.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        iterations = int(iters_raw)
        salt = bytes.fromhex(salt_hex)
    except Exception:
        return False

    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        iterations,
    )
    return hmac.compare_digest(digest.hex(), hash_hex)


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register(payload: RegisterRequest, request: Request):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    email = _normalize_email(payload.email)
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(status_code=422, detail="Invalid email format")

    password_hash = _hash_password(payload.password)
    full_name = (payload.full_name or "").strip() or None

    try:
        async with pool.acquire() as conn:
            user = await conn.fetchrow(
                """
                INSERT INTO app_users (email, full_name, password_hash)
                VALUES ($1, $2, $3)
                RETURNING id, email, full_name, created_at
                """,
                email,
                full_name,
                password_hash,
            )
    except Exception as exc:
        message = str(exc).lower()
        if "app_users_email_unique_idx" in message or "duplicate key value" in message:
            raise HTTPException(status_code=409, detail="Email is already registered") from exc
        raise HTTPException(status_code=503, detail=f"Registration failed: {exc}") from exc

    return {
        "status": "registered",
        "user": {
            "id": str(user["id"]),
            "email": user["email"],
            "full_name": user["full_name"],
            "created_at": user["created_at"].isoformat() if user["created_at"] else None,
        },
    }


@router.post("/login")
async def login(payload: LoginRequest, request: Request):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    email = _normalize_email(payload.email)
    token = secrets.token_urlsafe(48)
    hashed_token = token_hash(token)
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(hours=max(1, int(settings.auth_access_token_ttl_hours)))

    try:
        async with pool.acquire() as conn:
            user = await conn.fetchrow(
                """
                SELECT id, email, full_name, password_hash, is_active
                FROM app_users
                WHERE lower(email) = lower($1)
                LIMIT 1
                """,
                email,
            )
            if user is None or not _verify_password(payload.password, user["password_hash"]):
                raise HTTPException(status_code=401, detail="Invalid email or password")
            if not bool(user["is_active"]):
                raise HTTPException(status_code=403, detail="User is inactive")

            await conn.execute(
                """
                INSERT INTO app_user_sessions (user_id, token_hash, expires_at)
                VALUES ($1, $2, $3)
                """,
                user["id"],
                hashed_token,
                expires_at,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Login failed: {exc}") from exc

    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_at": expires_at.isoformat(),
        "user": {
            "id": str(user["id"]),
            "email": user["email"],
            "full_name": user["full_name"],
        },
    }


@router.post("/logout")
async def logout(request: Request, authorization: str | None = Header(default=None)):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    try:
        async with pool.acquire() as conn:
            _, hashed = await get_active_session(conn, authorization)
            updated = await conn.fetchval(
                """
                UPDATE app_user_sessions
                SET revoked_at = now()
                WHERE token_hash = $1
                  AND revoked_at IS NULL
                  AND expires_at > now()
                RETURNING id
                """,
                hashed,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Logout failed: {exc}") from exc

    if updated is None:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    return {"status": "logged_out"}


@router.get("/me")
async def me(request: Request, authorization: str | None = Header(default=None)):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    try:
        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, authorization)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Auth check failed: {exc}") from exc

    return {
        "authenticated": True,
        "user": {
            "id": str(session["user_id"]),
            "email": session["email"],
            "full_name": session["full_name"],
        },
    }


@router.post("/forgot-password")
async def forgot_password(payload: ForgotPasswordRequest, request: Request):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    email = _normalize_email(payload.email)
    token: str | None = None
    send_to_email: str | None = None

    try:
        async with pool.acquire() as conn:
            user = await conn.fetchrow(
                """
                SELECT id
                FROM app_users
                WHERE lower(email) = lower($1)
                  AND is_active = TRUE
                LIMIT 1
                """,
                email,
            )
            if user is not None:
                token = secrets.token_urlsafe(48)
                hashed_reset_token = token_hash(token)
                expires_at = datetime.now(timezone.utc) + timedelta(
                    minutes=max(5, int(settings.auth_password_reset_token_ttl_minutes))
                )
                await conn.execute(
                    """
                    INSERT INTO app_password_reset_tokens (user_id, token_hash, expires_at)
                    VALUES ($1, $2, $3)
                    """,
                    user["id"],
                    hashed_reset_token,
                    expires_at,
                )
                send_to_email = email
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Forgot password failed: {exc}") from exc

    if token and send_to_email:
        try:
            send_password_reset_email(send_to_email, token)
        except Exception as exc:
            logger.exception("password_reset_email_send_failed email=%s", send_to_email)
            raise HTTPException(status_code=503, detail=f"Failed to send reset email: {exc}") from exc

    response = {
        "status": "accepted",
        "message": "If the email exists, a reset token has been generated.",
    }
    if token and settings.auth_return_reset_token:
        response["reset_token"] = token
        response["reset_link"] = f"{settings.frontend_reset_password_url}?token={token}"
    return response


@router.post("/reset-password")
async def reset_password(payload: ResetPasswordRequest, request: Request):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    hashed_reset_token = token_hash(payload.token.strip())
    new_password_hash = _hash_password(payload.new_password)

    try:
        async with pool.acquire() as conn:
            async with conn.transaction():
                token_row = await conn.fetchrow(
                    """
                    SELECT id, user_id
                    FROM app_password_reset_tokens
                    WHERE token_hash = $1
                      AND used_at IS NULL
                      AND expires_at > now()
                    LIMIT 1
                    FOR UPDATE
                    """,
                    hashed_reset_token,
                )
                if token_row is None:
                    raise HTTPException(status_code=400, detail="Invalid or expired reset token")

                user_row = await conn.fetchrow(
                    """
                    SELECT id, email
                    FROM app_users
                    WHERE id = $1
                      AND is_active = TRUE
                    LIMIT 1
                    """,
                    token_row["user_id"],
                )
                if user_row is None:
                    raise HTTPException(status_code=400, detail="Invalid reset token")

                await conn.execute(
                    """
                    UPDATE app_users
                    SET password_hash = $2,
                        updated_at = now()
                    WHERE id = $1
                    """,
                    user_row["id"],
                    new_password_hash,
                )
                await conn.execute(
                    """
                    UPDATE app_user_sessions
                    SET revoked_at = now()
                    WHERE user_id = $1
                      AND revoked_at IS NULL
                    """,
                    user_row["id"],
                )
                await conn.execute(
                    """
                    UPDATE app_password_reset_tokens
                    SET used_at = now()
                    WHERE user_id = $1
                      AND used_at IS NULL
                    """,
                    user_row["id"],
                )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Reset password failed: {exc}") from exc

    return {"status": "password_reset", "email": user_row["email"]}
