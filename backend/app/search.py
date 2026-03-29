from __future__ import annotations

import json
import re
import time

import asyncpg

from app.ollama import embed_texts
from app.reranker import rerank
from app.settings import settings


def _vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(f"{v:.8f}" for v in vector) + "]"


def _rag_source_allowed(bucket: str | None, object_key: str | None) -> bool:
    """Check if a document source matches the RAG allowlist.

    Empty allowlist = everything allowed.
    User-uploads bucket is always allowed.
    """
    allowed = settings.rag_allowed_sources
    if not allowed or (len(allowed) == 1 and allowed[0] == ""):
        return True
    if bucket and bucket.lower().startswith("user-uploads"):
        return True
    combined = f"{bucket or ''}:{object_key or ''}"
    return any(combined.startswith(pattern) for pattern in allowed)


def _build_source_filter_clause(
    param_offset: int,
) -> tuple[str, list[str]]:
    """Build a SQL WHERE clause fragment for RAG source allowlisting.

    Each pattern is matched via LIKE on ``source_bucket || ':' || source_object_key``.
    User-uploads bucket is always permitted.

    Returns (clause_str, param_values) where params start at $<param_offset>.
    Empty allowlist → empty clause (all sources allowed).
    """
    allowed = settings.rag_allowed_sources
    if not allowed or (len(allowed) == 1 and allowed[0] == ""):
        return "", []

    conditions: list[str] = []
    params: list[str] = []
    # User-uploaded files are always allowed
    conditions.append("source_bucket = 'user-uploads'")

    for i, pattern in enumerate(allowed):
        idx = param_offset + i
        conditions.append(
            f"(source_bucket || ':' || COALESCE(source_object_key, '')) LIKE ${idx}"
        )
        params.append(f"{pattern}%")

    return "AND (" + " OR ".join(conditions) + ")", params


HYBRID_RRF_SQL = """
WITH
semantic AS (
    SELECT
        id,
        content,
        metadata,
        ROW_NUMBER() OVER (ORDER BY embedding <=> $1::vector) AS rank
    FROM rag_documents
    ORDER BY embedding <=> $1::vector
    LIMIT $3
),
keyword AS (
    SELECT
        id,
        content,
        metadata,
        ROW_NUMBER() OVER (
            ORDER BY ts_rank_cd(search_vector, plainto_tsquery('english', $2)) DESC
        ) AS rank
    FROM rag_documents
    WHERE search_vector @@ plainto_tsquery('english', $2)
    ORDER BY ts_rank_cd(search_vector, plainto_tsquery('english', $2)) DESC
    LIMIT $3
),
rrf AS (
    SELECT id, content, metadata, 1.0 / (60 + rank) AS score FROM semantic
    UNION ALL
    SELECT id, content, metadata, 1.0 / (60 + rank) AS score FROM keyword
)
SELECT
    id,
    (array_agg(content))[1] AS content,
    (array_agg(metadata))[1] AS metadata,
    SUM(score) AS rrf_score
FROM rrf
GROUP BY id
ORDER BY rrf_score DESC
LIMIT $3;
"""

HYBRID_RRF_FILE_SCOPED_SQL = """
WITH
semantic AS (
    SELECT
        id,
        content,
        metadata,
        ROW_NUMBER() OVER (ORDER BY embedding <=> $1::vector) AS rank
    FROM rag_documents
    WHERE source_object_key = $4
    ORDER BY embedding <=> $1::vector
    LIMIT $3
),
keyword AS (
    SELECT
        id,
        content,
        metadata,
        ROW_NUMBER() OVER (
            ORDER BY ts_rank_cd(search_vector, plainto_tsquery('english', $2)) DESC
        ) AS rank
    FROM rag_documents
    WHERE source_object_key = $4
      AND search_vector @@ plainto_tsquery('english', $2)
    ORDER BY ts_rank_cd(search_vector, plainto_tsquery('english', $2)) DESC
    LIMIT $3
),
rrf AS (
    SELECT id, content, metadata, 1.0 / (60 + rank) AS score FROM semantic
    UNION ALL
    SELECT id, content, metadata, 1.0 / (60 + rank) AS score FROM keyword
)
SELECT
    id,
    (array_agg(content))[1] AS content,
    (array_agg(metadata))[1] AS metadata,
    SUM(score) AS rrf_score
FROM rrf
GROUP BY id
ORDER BY rrf_score DESC
LIMIT $3;
"""

_MAX_CONTENT_CHARS = 700
# After compact_facts are extracted, content is truncated to this smaller budget
# because _compact_context() in ollama.py prefers compact_facts over raw content.
_SLIM_CONTENT_MAX = 300
_METADATA_SNIPPET_PATTERN = re.compile(r"\s*,?\s*\"?metadata\"?\s*:\s*\".*$", re.IGNORECASE)

# Keys that downstream consumers need from metadata:
#   - build_citations(): title, project_name*, title_en, name, source_org,
#     organization, source_object_key, last_updated_at, recency_days_hint, row_number
#   - _apply_profile_boost(): area_name_en, area_en, AREA_NAME_EN,
#     property_type_en, prop_type_en, PROPERTY_TYPE_EN
_CITATION_METADATA_KEYS = frozenset({
    "title", "project_name", "project_name_en", "project_name_ar",
    "project_en", "title_en", "name",
    "source_org", "organization", "source_object_key",
    "last_updated_at", "recency_days_hint", "row_number",
    # profile boost keys
    "area_name_en", "area_en", "AREA_NAME_EN",
    "property_type_en", "prop_type_en", "PROPERTY_TYPE_EN",
    # property card display keys
    "actual_worth", "price", "asking_price",
})


def _slim_metadata(metadata_raw: object) -> dict:
    """Return a metadata dict containing only the keys needed for citations and profile boosting."""
    parsed = _parse_metadata(metadata_raw)
    if not parsed:
        return {}
    slim: dict = {}
    for key, value in parsed.items():
        if key in _CITATION_METADATA_KEYS:
            slim[key] = value
        # Also match case-insensitive variants of the boost keys
        elif key.lower() in {"area_name_en", "area_en", "property_type_en", "prop_type_en"}:
            slim[key] = value
    return slim


def _parse_kv_text(text: str) -> dict:
    """Parse comma-separated 'key: value' text into a dict.

    Many ingested rows store metadata as flat text like:
        project_id: 482759286, project_name: خليج الجنوب 2, percent_completed: 41
    This parser handles that format when json.loads() fails.
    """
    result: dict = {}
    if not text or ":" not in text:
        return result
    # Split on ', key:' boundaries — we look for ', word_chars:'
    # Use a regex to split at comma boundaries where the next token looks like a key
    parts = re.split(r",\s*(?=\w[\w_]*\s*:)", text)
    for part in parts:
        part = part.strip()
        if ":" not in part:
            continue
        key, _, value = part.partition(":")
        key = key.strip()
        value = value.strip()
        if key and value and value.lower() != "null":
            result[key] = value
    return result


def _parse_metadata(raw: object) -> dict:
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
        # Fallback: try parsing as comma-separated key: value text
        kv = _parse_kv_text(raw)
        if kv:
            return kv
    return {}


def _metadata_value(metadata: dict, keys: tuple[str, ...]) -> str | None:
    lowered = {str(k).lower(): v for k, v in metadata.items()}
    for key in keys:
        key_l = key.lower()
        if key_l not in lowered:
            continue
        value = lowered[key_l]
        if value is None:
            continue
        text = str(value).strip()
        if text == "" or text.lower() == "null":
            continue
        return text
    return None


def _extract_facts_from_metadata(metadata: dict) -> list[str]:
    """Extract structured facts from a parsed metadata dict."""
    facts: list[str] = []

    project_name = _metadata_value(
        metadata, ("project_name_en", "project_name", "project_name_ar")
    )
    project_id = _metadata_value(metadata, ("project_id", "project_number"))
    project_status = _metadata_value(metadata, ("project_status", "project_status_ar", "project_status_en"))
    completion = _metadata_value(metadata, ("percent_completed",))
    area = _metadata_value(metadata, ("area_name_en", "area_name_ar"))
    developer = _metadata_value(metadata, ("developer_name",))
    property_type = _metadata_value(metadata, ("project_classification_en", "project_type_en", "property_type_en"))
    zoning = _metadata_value(metadata, ("zoning_authority_en", "zoning_authority_ar"))
    units = _metadata_value(metadata, ("no_of_units", "no_of_villas", "no_of_buildings", "no_of_lands"))
    start = _metadata_value(metadata, ("project_start_date",))
    end = _metadata_value(metadata, ("project_end_date", "completion_date"))

    tx_id = _metadata_value(metadata, ("transaction_id",))
    tx_type = _metadata_value(metadata, ("procedure_name_en", "procedure_name_ar", "procedure_name"))
    tx_date = _metadata_value(metadata, ("instance_date",))
    tx_worth = _metadata_value(metadata, ("actual_worth", "meter_sale_price", "meter_rent_price"))
    tx_area = _metadata_value(metadata, ("procedure_area",))
    tx_property_type = _metadata_value(metadata, ("property_type_en", "property_type_ar"))

    if project_name:
        facts.append(f"Project: {project_name}")
    if project_id:
        facts.append(f"ID: {project_id}")
    if developer:
        facts.append(f"Developer: {developer}")
    if project_status:
        facts.append(f"Status: {project_status}")
    if area:
        facts.append(f"Area: {area}")
    if property_type:
        facts.append(f"Type: {property_type}")
    if zoning:
        facts.append(f"Authority: {zoning}")
    if units:
        facts.append(f"Units/Count: {units}")
    if completion:
        facts.append(f"Completion: {completion}%")
    if start or end:
        period = "-".join([v for v in (start, end) if v])
        facts.append(f"Timeline: {period}")

    if tx_id or tx_type:
        tx_label = tx_id or "unknown"
        if tx_type:
            tx_label = f"{tx_type} ({tx_label})"
        facts.append(f"Transaction: {tx_label}")
    if tx_area:
        facts.append(f"Area: {tx_area} m2")
    if tx_date:
        facts.append(f"Transaction date: {tx_date}")
    if tx_worth:
        facts.append(f"Value: {tx_worth}")
    if tx_property_type:
        facts.append(f"Property type: {tx_property_type}")

    return facts


def _build_compact_facts(metadata_raw: object, content: object, max_chunks: int = 8) -> list[str]:
    # Step 1: try extracting from metadata
    metadata = _parse_metadata(metadata_raw)
    facts = _extract_facts_from_metadata(metadata)
    if facts:
        return facts[:max_chunks]

    # Step 2: try parsing the content text as key-value pairs
    content_text = str(content or "").strip()
    if content_text and ":" in content_text:
        content_as_kv = _parse_kv_text(content_text)
        if content_as_kv:
            facts = _extract_facts_from_metadata(content_as_kv)
            if facts:
                return facts[:max_chunks]

    # Last-resort fallback: preserve only stable key/value snippets from content text.
    compact = _trim_retrieval_content(content, max_chars=max_chunks * 90)
    if compact:
        return [compact]
    return []


def _trim_retrieval_content(raw: object, max_chars: int = _MAX_CONTENT_CHARS) -> str:
    """Normalize and truncate retrieved document content before sending to LLM prompts."""
    text = str(raw or "").strip()
    if not text:
        return ""

    # Many ingested rows include serialized metadata in the content blob as a duplicate
    # of the dedicated metadata field. Drop that tail part to cut prompt size.
    match = _METADATA_SNIPPET_PATTERN.search(text)
    if match:
        text = text[: match.start()].rstrip(" ,")

    text = re.sub(r"\s+", " ", text)
    if len(text) <= max_chars:
        return text

    return text[: max_chars - 1].rstrip() + "…"


def _clean_context_row(row: dict) -> dict:
    """Return a lightweight context row with compacted content and slimmed metadata."""
    cleaned = dict(row)
    # Build compact_facts from the FULL raw metadata before slimming
    cleaned["compact_facts"] = _build_compact_facts(
        row.get("metadata"), row.get("content")
    )
    # Slim metadata to only the keys needed by build_citations / _apply_profile_boost
    cleaned["metadata"] = _slim_metadata(row.get("metadata"))
    # Truncate content: use smaller budget since compact_facts is preferred by _compact_context
    has_facts = bool(cleaned["compact_facts"])
    content_budget = _SLIM_CONTENT_MAX if has_facts else _MAX_CONTENT_CHARS
    cleaned["content"] = _trim_retrieval_content(row.get("content"), max_chars=content_budget)
    if not cleaned["content"]:
        cleaned["content"] = "(content unavailable)"
    return cleaned

FILE_SCOPED_KEYWORD_SQL = """
SELECT
    id,
    content,
    metadata,
    ts_rank_cd(search_vector, plainto_tsquery('english', $2)) AS keyword_score
FROM rag_documents
WHERE source_object_key = $1
  AND search_vector @@ plainto_tsquery('english', $2)
ORDER BY keyword_score DESC
LIMIT $3;
"""

FILE_SCOPED_BROWSE_SQL = """
SELECT
    id,
    content,
    metadata,
    0.0::float8 AS keyword_score
FROM rag_documents
WHERE source_object_key = $1
ORDER BY row_number ASC NULLS LAST, chunk_index ASC, created_at ASC
LIMIT $2;
"""

FILE_SCOPED_RAW_BROWSE_SQL = """
SELECT
    id::text AS id,
    content,
    metadata,
    0.0::float8 AS keyword_score
FROM rag_documents_raw
WHERE source_object_key = $1
ORDER BY row_number ASC NULLS LAST, chunk_index ASC, created_at ASC
LIMIT $2;
"""


async def hybrid_search(conn: asyncpg.Connection, question: str, top_k: int) -> list[dict]:
    rows, _ = await hybrid_search_with_timings(conn, question, top_k)
    return rows


def _build_hybrid_rrf_sql(source_filter: str = "") -> str:
    """Build the hybrid RRF SQL with an optional source allowlist filter."""
    return f"""
WITH
semantic AS (
    SELECT
        id,
        content,
        metadata,
        ROW_NUMBER() OVER (ORDER BY embedding <=> $1::vector) AS rank
    FROM rag_documents
    WHERE TRUE {source_filter}
    ORDER BY embedding <=> $1::vector
    LIMIT $3
),
keyword AS (
    SELECT
        id,
        content,
        metadata,
        ROW_NUMBER() OVER (
            ORDER BY ts_rank_cd(search_vector, plainto_tsquery('english', $2)) DESC
        ) AS rank
    FROM rag_documents
    WHERE search_vector @@ plainto_tsquery('english', $2) {source_filter}
    ORDER BY ts_rank_cd(search_vector, plainto_tsquery('english', $2)) DESC
    LIMIT $3
),
rrf AS (
    SELECT id, content, metadata, 1.0 / (60 + rank) AS score FROM semantic
    UNION ALL
    SELECT id, content, metadata, 1.0 / (60 + rank) AS score FROM keyword
)
SELECT
    id,
    (array_agg(content))[1] AS content,
    (array_agg(metadata))[1] AS metadata,
    SUM(score) AS rrf_score
FROM rrf
GROUP BY id
ORDER BY rrf_score DESC
LIMIT $3;
"""


async def hybrid_search_with_timings(
    conn: asyncpg.Connection, question: str, top_k: int
) -> tuple[list[dict], dict[str, float]]:
    started = time.perf_counter()
    embed_started = time.perf_counter()
    vector = embed_texts([question])[0]
    embed_ms = (time.perf_counter() - embed_started) * 1000.0

    # Build source allowlist filter (params start at $4)
    source_clause, source_params = _build_source_filter_clause(param_offset=4)
    sql = _build_hybrid_rrf_sql(source_clause)

    db_started = time.perf_counter()
    rows = await conn.fetch(
        sql, _vector_literal(vector), question, top_k, *source_params
    )
    db_ms = (time.perf_counter() - db_started) * 1000.0

    out = []
    for row in rows:
        out.append(
            _clean_context_row(
                {
                    "id": str(row["id"]),
                    "content": row["content"],
                    "metadata": row["metadata"],
                    "rrf_score": float(row["rrf_score"]),
                }
            )
        )
    total_ms = (time.perf_counter() - started) * 1000.0
    return out, {
        "ollama_embedding_ms": embed_ms,
        "db_hybrid_search_ms": db_ms,
        "hybrid_search_total_ms": total_ms,
    }


# --------------- Personalized search ---------------

def _apply_profile_boost(rows: list[dict], profile: dict) -> list[dict]:
    """Boost/penalize rows based on user profile preferences."""
    location_prefs = set(
        loc.lower().strip() for loc in (profile.get("location_preferences") or [])
    )
    property_type_prefs = set(
        pt.lower().strip() for pt in (profile.get("property_types") or [])
    )

    scored = []
    for row in rows:
        base_score = row.get("rrf_score", 0.0)
        boost = 0.0
        metadata = row.get("metadata") or {}
        if isinstance(metadata, str):
            try:
                metadata = json.loads(metadata)
                if not isinstance(metadata, dict):
                    metadata = {}
            except Exception:
                metadata = {}

        # Location boost
        area = (
            metadata.get("area_name_en")
            or metadata.get("area_en")
            or metadata.get("AREA_NAME_EN")
            or ""
        ).lower().strip()
        if area and location_prefs and area in location_prefs:
            boost += 0.15

        # Property type boost
        prop_type = (
            metadata.get("property_type_en")
            or metadata.get("prop_type_en")
            or metadata.get("PROPERTY_TYPE_EN")
            or ""
        ).lower().strip()
        if prop_type and property_type_prefs and prop_type in property_type_prefs:
            boost += 0.10

        row_copy = dict(row)
        row_copy["_final_score"] = base_score + boost
        scored.append(row_copy)

    return scored


async def personalized_hybrid_search(
    conn: asyncpg.Connection,
    question: str,
    top_k: int,
    profile: dict | None = None,
) -> tuple[list[dict], dict[str, float]]:
    """Hybrid search with optional cross-encoder reranking and profile-based boosting."""
    has_prefs = profile is not None and bool(
        (profile.get("location_preferences") or [])
        or (profile.get("property_types") or [])
    )
    use_reranker = settings.reranker_enabled

    # Determine how many candidates to fetch
    if use_reranker or has_prefs:
        multiplier = settings.reranker_candidate_multiplier if use_reranker else 3
        expanded_k = min(top_k * multiplier, 50)
    else:
        expanded_k = top_k

    rows, timings = await hybrid_search_with_timings(conn, question, expanded_k)

    # Stage 1: Cross-encoder reranking (BE-RAG-01)
    if use_reranker and len(rows) > top_k:
        reranker_k = top_k if not has_prefs else min(top_k * 3, len(rows))
        rows, reranker_timings = rerank(question, rows, top_k=reranker_k)
        timings.update(reranker_timings)

    # Stage 2: Profile-based boosting
    if has_prefs:
        scored = _apply_profile_boost(rows, profile)
        scored.sort(key=lambda x: x["_final_score"], reverse=True)
        rows = scored[:top_k]
        for r in rows:
            r.pop("_final_score", None)
    elif len(rows) > top_k:
        rows = rows[:top_k]

    return rows, timings


async def file_scoped_hybrid_search(
    conn: asyncpg.Connection,
    question: str,
    top_k: int,
    source_object_key: str,
) -> tuple[list[dict], dict[str, float]]:
    """Hybrid search constrained to a single source_object_key."""
    started = time.perf_counter()
    embed_started = time.perf_counter()
    vector = embed_texts([question])[0]
    embed_ms = (time.perf_counter() - embed_started) * 1000.0

    db_started = time.perf_counter()
    rows = await conn.fetch(
        HYBRID_RRF_FILE_SCOPED_SQL,
        _vector_literal(vector),
        question,
        top_k,
        source_object_key,
    )
    db_ms = (time.perf_counter() - db_started) * 1000.0

    out = []
    for row in rows:
        out.append(
            _clean_context_row(
                {
                    "id": str(row["id"]),
                    "content": row["content"],
                    "metadata": row["metadata"],
                    "rrf_score": float(row["rrf_score"]),
                }
            )
        )
    total_ms = (time.perf_counter() - started) * 1000.0
    return out, {
        "ollama_embedding_ms": embed_ms,
        "db_hybrid_search_ms": db_ms,
        "hybrid_search_total_ms": total_ms,
    }


async def file_scoped_keyword_search(
    conn: asyncpg.Connection,
    question: str,
    top_k: int,
    source_object_key: str,
) -> tuple[list[dict], dict[str, float]]:
    """Non-hybrid search constrained to one uploaded file.

    Strategy:
    1) keyword search within file chunks
    2) fallback to sampled chunks from the same file
    3) fallback to sampled raw rows if embeddings/chunks are not available yet
    """
    started = time.perf_counter()
    db_started = time.perf_counter()
    rows = await conn.fetch(FILE_SCOPED_KEYWORD_SQL, source_object_key, question, top_k)
    keyword_db_ms = (time.perf_counter() - db_started) * 1000.0

    browse_db_ms = 0.0
    raw_browse_db_ms = 0.0
    if not rows:
        browse_started = time.perf_counter()
        rows = await conn.fetch(FILE_SCOPED_BROWSE_SQL, source_object_key, top_k)
        browse_db_ms = (time.perf_counter() - browse_started) * 1000.0
    if not rows:
        raw_browse_started = time.perf_counter()
        rows = await conn.fetch(FILE_SCOPED_RAW_BROWSE_SQL, source_object_key, top_k)
        raw_browse_db_ms = (time.perf_counter() - raw_browse_started) * 1000.0

    out = []
    for row in rows:
        out.append(
            _clean_context_row(
                {
                    "id": str(row["id"]),
                    "content": row["content"],
                    "metadata": row["metadata"],
                    "keyword_score": float(row["keyword_score"] or 0.0),
                }
            )
        )
    total_ms = (time.perf_counter() - started) * 1000.0
    return out, {
        "db_file_keyword_search_ms": keyword_db_ms,
        "db_file_browse_fallback_ms": browse_db_ms,
        "db_file_raw_browse_fallback_ms": raw_browse_db_ms,
        "file_search_total_ms": total_ms,
    }
