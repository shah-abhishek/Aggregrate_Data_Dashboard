"""Fetch Dubai Land Department open-data endpoints and stage them for RAG.

Each cron run per endpoint:
1. POSTs to the DLD API with yesterday → today as the date window.
2. Serialises every record as a human-readable text chunk.
3. Upserts into ``rag_documents_raw`` (idempotent via row_hash).
4. Returns per-endpoint stats so the worker can enqueue embedding backfills.

Adding a new endpoint:
- Add a payload-builder function (``_payload_<name>``).
- Register it in ``DLD_ENDPOINTS`` at the bottom of this file.
- Add the URL setting to ``app/settings.py`` + ``.env``.
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Callable

import asyncpg
import httpx

from app.settings import settings

logger = logging.getLogger(__name__)

DLD_SOURCE_BUCKET = "dld-api"

_INSERT_RAW_SQL = """
INSERT INTO rag_documents_raw (
    content,
    metadata,
    source_bucket,
    source_object_key,
    row_hash,
    chunk_index,
    row_number
)
VALUES ($1, $2::jsonb, $3, $4, $5, 0, $6)
ON CONFLICT DO NOTHING;
"""


# ── Shared helpers ────────────────────────────────────────────────────────────

def _serialize_record(record: dict[str, Any]) -> str:
    """Convert any DLD record dict to a readable text chunk for embedding."""
    pairs: list[str] = []
    for key, value in record.items():
        if value is None or value == "":
            continue
        label = key.replace("_", " ").title()
        pairs.append(f"{label}: {value}")
    return ", ".join(pairs)


def _row_hash(record: dict[str, Any], id_keys: tuple[str, ...]) -> str:
    """Stable hash using the first matching ID key, falling back to full JSON."""
    for key in id_keys:
        val = record.get(key) or record.get(key.lower())
        if val:
            raw = f"dld:{key}:{val}"
            return hashlib.sha1(raw.encode("utf-8", errors="ignore")).hexdigest()
    raw = json.dumps(record, sort_keys=True, default=str)
    return hashlib.sha1(raw.encode("utf-8", errors="ignore")).hexdigest()


def _extract_records(body: Any) -> list[dict]:
    """Parse DLD API response — handles root list or various wrapper keys."""
    if isinstance(body, list):
        return body
    if isinstance(body, dict):
        # DLD gateway wraps results in {"response": {"result": [...]}}
        if "response" in body and isinstance(body["response"], dict):
            inner = body["response"]
            for key in ("result", "Result", "data", "Data", "records", "Records"):
                if key in inner and isinstance(inner[key], list):
                    return inner[key]
        for key in ("Hits", "hits", "result", "Result", "data", "Data",
                    "transactions", "rents", "records", "Records"):
            if key in body and isinstance(body[key], list):
                return body[key]
        # Last resort: first list-valued key
        for val in body.values():
            if isinstance(val, list):
                return val
    return []


async def _fetch_and_stage(
    *,
    name: str,
    url: str,
    payload: dict[str, Any],
    source_object_key: str,
    id_keys: tuple[str, ...],
    timeout_seconds: float,
    fetch_date: date,
) -> dict[str, Any]:
    """Generic fetch → parse → upsert pipeline for any DLD endpoint."""
    logger.info("dld_fetch_start endpoint=%s url=%s from=%s to=%s",
                name, url, payload.get("P_FROM_DATE"), payload.get("P_TO_DATE"))

    async with httpx.AsyncClient(timeout=timeout_seconds) as client:
        response = await client.post(url, json=payload)
        response.raise_for_status()
        body = response.json()

    records = _extract_records(body)
    fetched = len(records)
    logger.info("dld_fetch_done endpoint=%s fetched=%s", name, fetched)

    if not records:
        return {"fetched": 0, "staged": 0, "skipped": 0}

    conn: asyncpg.Connection = await asyncpg.connect(settings.postgres_dsn)
    staged = 0
    skipped = 0
    try:
        for row_number, record in enumerate(records):
            content = _serialize_record(record)
            rh = _row_hash(record, id_keys)
            metadata = json.dumps(
                {**{k: (str(v) if v is not None else None) for k, v in record.items()},
                 "dld_endpoint": name,
                 "source": "dld-open-data",
                 "fetch_date": fetch_date.isoformat()},
                ensure_ascii=False,
            )
            result = await conn.execute(
                _INSERT_RAW_SQL,
                content,
                metadata,
                DLD_SOURCE_BUCKET,
                source_object_key,
                rh,
                row_number,
            )
            inserted = int(result.split()[-1]) if result else 0
            if inserted:
                staged += 1
            else:
                skipped += 1

        logger.info("dld_stage_done endpoint=%s fetched=%s staged=%s skipped=%s",
                    name, fetched, staged, skipped)
    finally:
        await conn.close()

    return {"fetched": fetched, "staged": staged, "skipped": skipped}


# ── Per-endpoint payload builders ─────────────────────────────────────────────

def _payload_transactions(from_date: date, to_date: date) -> dict[str, Any]:
    return {
        "P_FROM_DATE": from_date.strftime("%m/%d/%Y"),
        "P_TO_DATE": to_date.strftime("%m/%d/%Y"),
        "P_GROUP_ID": "",
        "P_IS_OFFPLAN": "",
        "P_IS_FREE_HOLD": "",
        "P_AREA_ID": "",
        "P_USAGE_ID": "",
        "P_PROP_TYPE_ID": "",
        "P_TAKE": "-1",
        "P_SKIP": "0",
        "P_SORT": "TRANSACTION_NUMBER_ASC",
    }


def _payload_rents(from_date: date, to_date: date) -> dict[str, Any]:
    return {
        "P_DATE_TYPE": "0",
        "P_FROM_DATE": from_date.strftime("%m/%d/%Y"),
        "P_TO_DATE": to_date.strftime("%m/%d/%Y"),
        "P_IS_FREE_HOLD": "",
        "P_VERSION": "",
        "P_AREA_ID": "",
        "P_USAGE_ID": "",
        "P_PROP_TYPE_ID": "",
        "P_TAKE": "-1",
        "P_SKIP": "0",
        "P_SORT": "REGISTRATION_DATE_ASC",
    }


def _payload_projects(from_date: date, to_date: date) -> dict[str, Any]:
    return {
        "P_DATE_TYPE": "1",
        "P_FROM_DATE": from_date.strftime("%m/%d/%Y"),
        "P_TO_DATE": to_date.strftime("%m/%d/%Y"),
        "P_AREA_ID": "",
        "P_PRJ_STATUS": "",
        "P_PRJ_TYPE_ID": "",
        "P_ZONE_ID": "",
        "P_TAKE": "-1",
        "P_SKIP": "0",
        "P_SORT": "PROJECT_NUMBER_ASC",
    }


def _payload_buildings(from_date: date, to_date: date) -> dict[str, Any]:
    return {
        "P_AREA_ID": "",
        "P_ZONE_ID": "",
        "P_FROM_DATE": from_date.strftime("%m/%d/%Y"),
        "P_TO_DATE": to_date.strftime("%m/%d/%Y"),
        "P_IS_FREE_HOLD": "",
        "P_IS_LEASE_HOLD": "",
        "P_IS_OFFPLAN": "",
        "P_TAKE": "-1",
        "P_SKIP": "0",
        "P_SORT": "PROP_SUB_TYPE_EN_ASC",
    }


def _payload_units(_from_date: date, _to_date: date) -> dict[str, Any]:
    # Static reference endpoint — no date filter
    return {
        "P_AREA_ID": "",
        "P_ZONE_ID": "",
        "P_IS_FREE_HOLD": "1",
        "P_IS_LEASE_HOLD": "",
        "P_IS_OFFPLAN": "",
        "P_TAKE": "-1",
        "P_SKIP": "0",
        "P_SORT": "UNIT_NUMBER_ASC",
    }


def _payload_brokers(_from_date: date, _to_date: date) -> dict[str, Any]:
    # Static reference endpoint — no date filter
    return {
        "P_GENDER": "",
        "P_TAKE": "-1",
        "P_SKIP": "0",
        "P_SORT": "BROKER_NUMBER_ASC",
    }


def _payload_developers(from_date: date, to_date: date) -> dict[str, Any]:
    return {
        "P_NAME": "",
        "P_FROM_DATE": from_date.strftime("%m/%d/%Y"),
        "P_TO_DATE": to_date.strftime("%m/%d/%Y"),
        "P_TAKE": "-1",
        "P_SKIP": "0",
        "P_SORT": "DEVELOPER_NUMBER_ASC",
    }


def _payload_lands(_from_date: date, _to_date: date) -> dict[str, Any]:
    # Static reference endpoint — no date filter
    return {
        "P_PROJECT": "",
        "P_MASTER_PROJECT": "",
        "P_LAND_TYPE_ID": "",
        "P_AREA_ID": "",
        "P_IS_FREE_HOLD": "",
        "P_ZONE_ID": "",
        "P_PROP_SB_TYPE_ID": "",
        "P_TAKE": "-1",
        "P_SKIP": "0",
        "P_SORT": "LAND_TYPE_EN_ASC",
    }


def _payload_valuations(from_date: date, to_date: date) -> dict[str, Any]:
    return {
        "P_FROM_DATE": from_date.strftime("%m/%d/%Y"),
        "P_TO_DATE": to_date.strftime("%m/%d/%Y"),
        "P_AREA_ID": "",
        "P_PROP_TYPE_ID": "",
        "P_TAKE": "-1",
        "P_SKIP": "0",
        "P_SORT": "PROPERTY_TOTAL_VALUE_ASC",
    }


# ── Endpoint registry ─────────────────────────────────────────────────────────

@dataclass(frozen=True)
class DLDEndpoint:
    name: str                              # human label + log tag
    url_setting: str                       # attribute name on settings object
    source_object_key: str                 # rag_documents_raw identifier
    payload_builder: Callable[..., dict[str, Any]]  # receives (from_date, to_date); date-less endpoints may ignore them
    id_keys: tuple[str, ...]               # fields used for row_hash dedup


DLD_ENDPOINTS: list[DLDEndpoint] = [
    DLDEndpoint(
        name="transactions",
        url_setting="dld_transactions_url",
        source_object_key="transactions/live",
        payload_builder=_payload_transactions,
        id_keys=("TRANSACTION_NUMBER", "TRANS_NO"),
    ),
    DLDEndpoint(
        name="rents",
        url_setting="dld_rents_url",
        source_object_key="rents/live",
        payload_builder=_payload_rents,
        id_keys=("CONTRACT_ID", "CONTRACT_NUMBER", "REGISTRATION_NUMBER"),
    ),
    DLDEndpoint(
        name="projects",
        url_setting="dld_projects_url",
        source_object_key="projects/live",
        payload_builder=_payload_projects,
        id_keys=("PROJECT_NUMBER", "PROJECT_ID"),
    ),
    DLDEndpoint(
        name="valuations",
        url_setting="dld_valuations_url",
        source_object_key="valuations/live",
        payload_builder=_payload_valuations,
        id_keys=("VALUATION_NUMBER", "VALUATION_ID", "PROPERTY_ID"),
    ),
    DLDEndpoint(
        name="buildings",
        url_setting="dld_buildings_url",
        source_object_key="buildings/live",
        payload_builder=_payload_buildings,
        id_keys=("BUILDING_ID", "BUILDING_NUMBER", "PROP_ID"),
    ),
    DLDEndpoint(
        name="units",
        url_setting="dld_units_url",
        source_object_key="units/live",
        payload_builder=_payload_units,
        id_keys=("UNIT_ID", "UNIT_NUMBER"),
    ),
    DLDEndpoint(
        name="brokers",
        url_setting="dld_brokers_url",
        source_object_key="brokers/live",
        payload_builder=_payload_brokers,
        id_keys=("BROKER_ID", "BROKER_NUMBER"),
    ),
    DLDEndpoint(
        name="developers",
        url_setting="dld_developers_url",
        source_object_key="developers/live",
        payload_builder=_payload_developers,
        id_keys=("DEVELOPER_ID", "DEVELOPER_NUMBER"),
    ),
    DLDEndpoint(
        name="lands",
        url_setting="dld_lands_url",
        source_object_key="lands/live",
        payload_builder=_payload_lands,
        id_keys=("LAND_ID", "PARCEL_ID", "LAND_NUMBER"),
    ),
]


# ── Public entry point (called by worker) ─────────────────────────────────────

async def sync_all_dld_endpoints(
    *,
    from_date: date | None = None,
    to_date: date | None = None,
    timeout_seconds: float | None = None,
) -> dict[str, dict[str, Any]]:
    """Run fetch-and-stage for every registered DLD endpoint.

    Date window: yesterday → today unless overridden (for manual backfills).

    Returns a dict keyed by endpoint name, each with fetched/staged/skipped.
    """
    effective_to = to_date or date.today()
    effective_from = from_date or (effective_to - timedelta(days=1))
    effective_timeout = timeout_seconds if timeout_seconds is not None else settings.dld_request_timeout_seconds

    results: dict[str, dict[str, Any]] = {}
    for ep in DLD_ENDPOINTS:
        url = getattr(settings, ep.url_setting, "")
        if not url:
            logger.warning("dld_endpoint_skipped name=%s reason=no_url_configured", ep.name)
            results[ep.name] = {"fetched": 0, "staged": 0, "skipped": 0, "error": "no_url"}
            continue
        try:
            stats = await _fetch_and_stage(
                name=ep.name,
                url=url,
                payload=ep.payload_builder(effective_from, effective_to),
                source_object_key=ep.source_object_key,
                id_keys=ep.id_keys,
                timeout_seconds=effective_timeout,
                fetch_date=effective_to,
            )
        except Exception as exc:
            logger.exception("dld_endpoint_error name=%s", ep.name)
            stats = {"fetched": 0, "staged": 0, "skipped": 0, "error": str(exc)}
        results[ep.name] = stats

    return results
