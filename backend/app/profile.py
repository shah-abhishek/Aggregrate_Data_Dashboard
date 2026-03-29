from __future__ import annotations

import re
import uuid

import asyncpg
from fastapi import APIRouter, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.auth_utils import get_active_session
from app.settings import settings


router = APIRouter(prefix="/api/profile", tags=["profile"])
users_router = APIRouter(prefix="/api/users", tags=["profile"])


# --------------- Pydantic models ---------------

class OnboardingRequest(BaseModel):
    purpose_primary: str | None = None
    budget_min: float | None = None
    budget_max: float | None = None
    property_types: list[str] = Field(default_factory=list)
    location_preferences: list[str] = Field(default_factory=list)
    timeline: str | None = None
    language: str | None = None
    assistant_style: str | None = None
    goal_track: str | None = None
    answers: dict[str, str] = Field(default_factory=dict)


class ProfileUpdateRequest(BaseModel):
    purpose_primary: str | None = None
    budget_min: float | None = None
    budget_max: float | None = None
    property_types: list[str] | None = None
    location_preferences: list[str] | None = None
    timeline: str | None = None
    language: str | None = None
    assistant_style: str | None = None
    goal_track: str | None = None
    onboarding_completed: bool | None = None


class ConsentUpdateRequest(BaseModel):
    consent_save_preferences: bool | None = None
    consent_anonymized_training: bool | None = None


class UsersPreferencesRequest(BaseModel):
    purpose_primary: str | None = None
    property_type: list[str] = Field(default_factory=list)
    budget_aed: str | None = None
    timeline: str | None = None
    location_preferences: list[str] = Field(default_factory=list)
    language_preference: str | None = None
    response_style: str | None = None
    consent_save_preferences: bool | None = None
    consent_improve_assistant: bool | None = None


# --------------- Helpers ---------------

def _profile_row_to_dict(row: asyncpg.Record) -> dict:
    return {
        "id": str(row["id"]),
        "user_id": str(row["user_id"]),
        "purpose_primary": row["purpose_primary"],
        "budget_min": float(row["budget_min"]) if row["budget_min"] is not None else None,
        "budget_max": float(row["budget_max"]) if row["budget_max"] is not None else None,
        "property_types": list(row["property_types"] or []),
        "location_preferences": list(row["location_preferences"] or []),
        "timeline": row["timeline"],
        "language": row["language"],
        "assistant_style": row["assistant_style"],
        "goal_track": row["goal_track"],
        "consent_save_preferences": row["consent_save_preferences"],
        "consent_anonymized_training": row["consent_anonymized_training"],
        "consented_at": row["consented_at"].isoformat() if row["consented_at"] else None,
        "onboarding_completed": row["onboarding_completed"],
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
        "updated_at": row["updated_at"].isoformat() if row["updated_at"] else None,
    }


async def load_user_profile(conn: asyncpg.Connection, user_id: uuid.UUID) -> dict | None:
    """Load profile for use in RAG pipeline. Returns None if no profile exists."""
    row = await conn.fetchrow(
        "SELECT * FROM user_profiles WHERE user_id = $1", user_id
    )
    if row is None:
        return None
    return _profile_row_to_dict(row)


def _parse_budget_token(token: str) -> float | None:
    cleaned = token.strip().upper().replace(",", "")
    match = re.match(r"^([0-9]+(?:\.[0-9]+)?)\s*([KMB])?$", cleaned)
    if not match:
        return None
    value = float(match.group(1))
    suffix = match.group(2) or ""
    if suffix == "K":
        value *= 1_000
    elif suffix == "M":
        value *= 1_000_000
    elif suffix == "B":
        value *= 1_000_000_000
    return value


def _parse_budget_aed_range(text: str | None) -> tuple[float | None, float | None]:
    if not text:
        return None, None
    normalized = text.upper().replace("AED", "").replace("–", "-").replace("—", "-")
    parts = [p.strip() for p in normalized.split("-") if p.strip()]
    if not parts:
        return None, None
    if len(parts) == 1:
        value = _parse_budget_token(parts[0])
        return value, value
    return _parse_budget_token(parts[0]), _parse_budget_token(parts[1])


# --------------- Endpoints ---------------

@router.get("")
async def get_profile(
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

            row = await conn.fetchrow(
                "SELECT * FROM user_profiles WHERE user_id = $1", user_id
            )

            answers_rows = await conn.fetch(
                "SELECT question_key, answer_value FROM onboarding_answers WHERE user_id = $1 ORDER BY question_key",
                user_id,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Failed to load profile: {exc}") from exc

    onboarding_answers = {r["question_key"]: r["answer_value"] for r in answers_rows}

    if row is None:
        return {
            "profile": {
                "user_id": str(user_id),
                "purpose_primary": None,
                "budget_min": None,
                "budget_max": None,
                "property_types": [],
                "location_preferences": [],
                "timeline": None,
                "language": settings.profile_default_language,
                "assistant_style": settings.profile_default_assistant_style,
                "goal_track": None,
                "consent_save_preferences": False,
                "consent_anonymized_training": False,
                "consented_at": None,
                "onboarding_completed": False,
                "created_at": None,
                "updated_at": None,
            },
            "onboarding_answers": onboarding_answers,
            "onboarding_completed": False,
        }

    return {
        "profile": _profile_row_to_dict(row),
        "onboarding_answers": onboarding_answers,
        "onboarding_completed": row["onboarding_completed"],
    }


@router.post("/onboarding", status_code=status.HTTP_200_OK)
async def submit_onboarding(
    payload: OnboardingRequest,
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

            async with conn.transaction():
                row = await conn.fetchrow(
                    """
                    INSERT INTO user_profiles (
                        user_id, purpose_primary, budget_min, budget_max,
                        property_types, location_preferences, timeline,
                        language, assistant_style, goal_track,
                        onboarding_completed, updated_at
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, TRUE, now())
                    ON CONFLICT (user_id) DO UPDATE SET
                        purpose_primary = COALESCE(EXCLUDED.purpose_primary, user_profiles.purpose_primary),
                        budget_min = COALESCE(EXCLUDED.budget_min, user_profiles.budget_min),
                        budget_max = COALESCE(EXCLUDED.budget_max, user_profiles.budget_max),
                        property_types = CASE WHEN EXCLUDED.property_types = '{}' THEN user_profiles.property_types ELSE EXCLUDED.property_types END,
                        location_preferences = CASE WHEN EXCLUDED.location_preferences = '{}' THEN user_profiles.location_preferences ELSE EXCLUDED.location_preferences END,
                        timeline = COALESCE(EXCLUDED.timeline, user_profiles.timeline),
                        language = COALESCE(EXCLUDED.language, user_profiles.language),
                        assistant_style = COALESCE(EXCLUDED.assistant_style, user_profiles.assistant_style),
                        goal_track = COALESCE(EXCLUDED.goal_track, user_profiles.goal_track),
                        onboarding_completed = TRUE,
                        updated_at = now()
                    RETURNING *
                    """,
                    user_id,
                    payload.purpose_primary,
                    payload.budget_min,
                    payload.budget_max,
                    payload.property_types,
                    payload.location_preferences,
                    payload.timeline,
                    payload.language or settings.profile_default_language,
                    payload.assistant_style or settings.profile_default_assistant_style,
                    payload.goal_track,
                )

                for q_key, q_value in payload.answers.items():
                    await conn.execute(
                        """
                        INSERT INTO onboarding_answers (user_id, question_key, answer_value)
                        VALUES ($1, $2, $3)
                        ON CONFLICT (user_id, question_key) DO UPDATE SET
                            answer_value = EXCLUDED.answer_value
                        """,
                        user_id,
                        q_key.strip(),
                        q_value.strip(),
                    )
    except HTTPException:
        raise
    except asyncpg.DataError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid onboarding data: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Onboarding failed: {exc}") from exc

    answers_rows = {}
    try:
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT question_key, answer_value FROM onboarding_answers WHERE user_id = $1 ORDER BY question_key",
                user_id,
            )
            answers_rows = {r["question_key"]: r["answer_value"] for r in rows}
    except Exception:
        pass

    return {
        "profile": _profile_row_to_dict(row),
        "onboarding_answers": answers_rows,
        "onboarding_completed": True,
    }


@router.patch("")
async def update_profile(
    payload: ProfileUpdateRequest,
    request: Request,
    authorization: str | None = Header(default=None),
):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    field_map = {
        "purpose_primary": payload.purpose_primary,
        "budget_min": payload.budget_min,
        "budget_max": payload.budget_max,
        "property_types": payload.property_types,
        "location_preferences": payload.location_preferences,
        "timeline": payload.timeline,
        "language": payload.language,
        "assistant_style": payload.assistant_style,
        "goal_track": payload.goal_track,
        "onboarding_completed": payload.onboarding_completed,
    }
    updates = {k: v for k, v in field_map.items() if v is not None}
    if not updates:
        raise HTTPException(status_code=422, detail="No fields to update")

    try:
        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, authorization)
            user_id = session["user_id"]

            existing = await conn.fetchval(
                "SELECT id FROM user_profiles WHERE user_id = $1", user_id
            )
            if existing is None:
                await conn.execute(
                    "INSERT INTO user_profiles (user_id) VALUES ($1)",
                    user_id,
                )

            set_clauses = []
            params: list = [user_id]
            idx = 2
            for col, val in updates.items():
                set_clauses.append(f"{col} = ${idx}")
                params.append(val)
                idx += 1
            set_clauses.append("updated_at = now()")

            row = await conn.fetchrow(
                f"UPDATE user_profiles SET {', '.join(set_clauses)} WHERE user_id = $1 RETURNING *",
                *params,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Update profile failed: {exc}") from exc

    return {"profile": _profile_row_to_dict(row)}


@router.patch("/consent")
async def update_consent(
    payload: ConsentUpdateRequest,
    request: Request,
    authorization: str | None = Header(default=None),
):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    if payload.consent_save_preferences is None and payload.consent_anonymized_training is None:
        raise HTTPException(status_code=422, detail="No consent fields to update")

    try:
        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, authorization)
            user_id = session["user_id"]

            row = await conn.fetchrow(
                """
                INSERT INTO user_profiles (user_id, consent_save_preferences, consent_anonymized_training, consented_at, updated_at)
                VALUES ($1, COALESCE($2, FALSE), COALESCE($3, FALSE), now(), now())
                ON CONFLICT (user_id) DO UPDATE SET
                    consent_save_preferences = COALESCE($2, user_profiles.consent_save_preferences),
                    consent_anonymized_training = COALESCE($3, user_profiles.consent_anonymized_training),
                    consented_at = now(),
                    updated_at = now()
                RETURNING *
                """,
                user_id,
                payload.consent_save_preferences,
                payload.consent_anonymized_training,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Update consent failed: {exc}") from exc

    return {"profile": _profile_row_to_dict(row)}


@users_router.post("/preferences", status_code=status.HTTP_200_OK)
async def upsert_users_preferences(
    payload: UsersPreferencesRequest,
    request: Request,
    authorization: str | None = Header(default=None),
):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    budget_min, budget_max = _parse_budget_aed_range(payload.budget_aed)
    try:
        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, authorization)
            user_id = session["user_id"]
            row = await conn.fetchrow(
                """
                INSERT INTO user_profiles (
                    user_id, purpose_primary, budget_min, budget_max,
                    property_types, location_preferences, timeline,
                    language, assistant_style, onboarding_completed,
                    consent_save_preferences, consent_anonymized_training, consented_at, updated_at
                )
                VALUES (
                    $1, $2, $3, $4, $5, $6, $7, $8, $9, TRUE,
                    COALESCE($10, FALSE), COALESCE($11, FALSE), now(), now()
                )
                ON CONFLICT (user_id) DO UPDATE SET
                    purpose_primary = COALESCE(EXCLUDED.purpose_primary, user_profiles.purpose_primary),
                    budget_min = COALESCE(EXCLUDED.budget_min, user_profiles.budget_min),
                    budget_max = COALESCE(EXCLUDED.budget_max, user_profiles.budget_max),
                    property_types = CASE WHEN EXCLUDED.property_types = '{}' THEN user_profiles.property_types ELSE EXCLUDED.property_types END,
                    location_preferences = CASE WHEN EXCLUDED.location_preferences = '{}' THEN user_profiles.location_preferences ELSE EXCLUDED.location_preferences END,
                    timeline = COALESCE(EXCLUDED.timeline, user_profiles.timeline),
                    language = COALESCE(EXCLUDED.language, user_profiles.language),
                    assistant_style = COALESCE(EXCLUDED.assistant_style, user_profiles.assistant_style),
                    onboarding_completed = TRUE,
                    consent_save_preferences = COALESCE($10, user_profiles.consent_save_preferences),
                    consent_anonymized_training = COALESCE($11, user_profiles.consent_anonymized_training),
                    consented_at = now(),
                    updated_at = now()
                RETURNING *
                """,
                user_id,
                payload.purpose_primary,
                budget_min,
                budget_max,
                payload.property_type,
                payload.location_preferences,
                payload.timeline,
                payload.language_preference or settings.profile_default_language,
                payload.response_style or settings.profile_default_assistant_style,
                payload.consent_save_preferences,
                payload.consent_improve_assistant,
            )
    except HTTPException:
        raise
    except asyncpg.DataError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid preferences payload: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Update preferences failed: {exc}") from exc

    return {"profile": _profile_row_to_dict(row), "onboarding_completed": bool(row["onboarding_completed"])}
