"""
LangGraph node functions.

Each node takes the full AgentState and returns a partial
AgentState dict with only the fields it modifies.
"""
from __future__ import annotations

import json
import logging
import re
import time
import uuid
from typing import Any

from app.agent.state import AgentState
from app.agent.tools import calculator_tool, semantic_search_tool
from app.agent.memory_loader import store_checkpoint
from app.charts import DEFAULT_TRANSACTIONS_PREFIX, resolve_source_object_key_with_conn
from app.chat_widgets import detect_chart_request
from app.google_search import search_web_multi
from app.ollama import (
    apply_guardrails,
    assess_coverage,
    build_citations,
    build_safe_notice,
    chat_with_context,
    chat_with_cot_context,
    generate_counterfactuals,
    synthesize_cf_rag_answer,
    discovery_chat_llm,
)
from app.settings import settings

logger = logging.getLogger("uvicorn.error")

_ANALYTICS_INTENTS = {"trend_analysis", "comparison_analysis", "aggregation_query"}
_MONTH_PATTERN = re.compile(r"\b(?:last|past)\\s+(\\d{1,2})\\s+months?\\b", re.IGNORECASE)
_YEAR_PATTERN = re.compile(r"\b(?:last|past)\\s+(\\d{1,2})\\s+years?\\b", re.IGNORECASE)


def _extract_lookback_months(question: str, default: int = 12) -> int:
    if not question:
        return default
    match = _MONTH_PATTERN.search(question)
    if match:
        try:
            return max(1, min(int(match.group(1)), 60))
        except (TypeError, ValueError):
            return default
    match = _YEAR_PATTERN.search(question)
    if match:
        try:
            return max(1, min(int(match.group(1)) * 12, 60))
        except (TypeError, ValueError):
            return default
    return default


def _looks_like_analytics_query(question: str) -> bool:
    q = (question or "").lower()
    return any(
        marker in q
        for marker in (
            "transaction",
            "transactions",
            "sales",
            "demand",
            "volume",
            "trend",
            "monthly",
            "over time",
            "average",
            "count",
            "compare",
            "ranking",
            "top",
            "most",
            "least",
            "breakdown",
            "over the last",
            "month",
            "months",
        )
    )


def _trend_request_from_question(question: str) -> dict[str, str | int | list[str] | None] | None:
    request = detect_chart_request(question)
    if request:
        return request

    q = (question or "").strip().lower()
    if "transaction" in q and any(marker in q for marker in ("trend", "over time", "monthly", "history")):
        return {
            "kind": "commercial_transactions_count_trend",
            "months": _extract_lookback_months(q, default=12),
            "location": None,
            "property_type": None,
        }
    return None


async def _fetch_transaction_trend_rows(
    conn,
    source_object_key: str,
    property_type: str | None,
    location: str | None,
    months: int,
) -> list[dict[str, object]]:
    sql = """
        WITH source_rows AS (
            SELECT rd.metadata
            FROM rag_documents_raw rd
            WHERE rd.source_object_key = $1
              AND (
                NULLIF(btrim(lower(coalesce(rd.metadata->>'transaction_id', '')), ''), '') IS NOT NULL
                OR NULLIF(btrim(lower(coalesce(rd.metadata->>'actual_worth', '')), ''), '') IS NOT NULL
                OR NULLIF(btrim(lower(coalesce(rd.metadata->>'meter_sale_price_aed', '')), ''), '') IS NOT NULL
                OR NULLIF(btrim(lower(coalesce(rd.metadata->>'meter_sale_price', '')), ''), '') IS NOT NULL
                OR NULLIF(btrim(lower(coalesce(rd.metadata->>'transaction_date', '')), ''), '') IS NOT NULL
                OR NULLIF(btrim(lower(coalesce(rd.metadata->>'instance_date', '')), ''), '') IS NOT NULL
                OR NULLIF(btrim(lower(coalesce(rd.metadata->>'property_type_en', '')), ''), '') IS NOT NULL
                OR NULLIF(btrim(lower(coalesce(rd.metadata->>'place_en', '')), ''), '') IS NOT NULL
                OR NULLIF(btrim(lower(coalesce(rd.metadata->>'place', '')), ''), '') IS NOT NULL
              )
              AND NULLIF(btrim(lower(coalesce(rd.metadata->>'permit_number', '')), ''), '') IS NULL
              AND NULLIF(btrim(lower(coalesce(rd.metadata->>'service_cost', '')), ''), '') IS NULL
              AND NULLIF(btrim(lower(coalesce(rd.metadata->>'management_company', '')), ''), '') IS NULL
              AND NULLIF(btrim(lower(coalesce(rd.metadata->>'advertisement', '')), ''), '') IS NULL
              AND (
                $2::text IS NULL
                OR lower(
                    COALESCE(
                        NULLIF(btrim(rd.metadata->>'property_type_en'), ''),
                        NULLIF(btrim(rd.metadata->>'property_type'), ''),
                        NULLIF(btrim(rd.metadata->>'Property Type'), ''),
                        ''
                    )
                ) LIKE ('%' || lower($2) || '%')
              )
              AND (
                $3::text IS NULL
                OR lower(
                    COALESCE(
                        NULLIF(btrim(rd.metadata->>'place_en'), ''),
                        NULLIF(btrim(rd.metadata->>'place'), ''),
                        NULLIF(btrim(rd.metadata->>'Place'), ''),
                        NULLIF(btrim(rd.metadata->>'master_project_en'), ''),
                        NULLIF(btrim(rd.metadata->>'master_project_ar'), ''),
                        NULLIF(btrim(rd.metadata->>'area_name_en'), ''),
                        NULLIF(btrim(rd.metadata->>'area_name'), ''),
                        ''
                    )
                ) LIKE ('%' || lower($3) || '%')
              )
              AND (
                $3::text IS NULL
                OR lower(
                    COALESCE(
                        NULLIF(btrim(rd.metadata->>'master_project_en'), ''),
                        NULLIF(btrim(rd.metadata->>'master_project_ar'), ''),
                        NULLIF(btrim(rd.metadata->>'area_name_en'), ''),
                        NULLIF(btrim(rd.metadata->>'location_en'), ''),
                        NULLIF(btrim(rd.metadata->>'location'), ''),
                        NULLIF(btrim(rd.metadata->>'Location'), ''),
                        ''
                    )
                ) LIKE ('%' || lower($3) || '%')
              )
        ),
        base AS (
            SELECT
                CASE
                    WHEN regexp_replace(
                        COALESCE(
                            NULLIF(metadata->>'meter_sale_price', ''),
                            NULLIF(metadata->>'meter sale price', ''),
                            NULLIF(metadata->>'meter_sale_price_aed', ''),
                            ''
                        ),
                        '[^0-9\\.-]',
                        '',
                        'g'
                    ) ~ '^-?[0-9]+(\\.[0-9]+)?$'
                    THEN regexp_replace(
                        COALESCE(
                            NULLIF(metadata->>'meter_sale_price', ''),
                            NULLIF(metadata->>'meter sale price', ''),
                            NULLIF(metadata->>'meter_sale_price_aed', ''),
                            ''
                        ),
                        '[^0-9\\.-]',
                        '',
                        'g'
                    )::double precision
                    ELSE NULL::double precision
                END AS meter_sale_price_aed,
                CASE
                    WHEN COALESCE(metadata->>'instance_date', '') ~ '^[0-9]{2}-[0-9]{2}-[0-9]{4}$'
                    THEN to_date(metadata->>'instance_date', 'DD-MM-YYYY')
                    WHEN COALESCE(metadata->>'transaction_date', '') ~ '^[0-9]{2}-[0-9]{2}-[0-9]{4}$'
                    THEN to_date(metadata->>'transaction_date', 'DD-MM-YYYY')
                    ELSE NULL::date
                END AS tx_date
            FROM source_rows
        ),
        filtered AS (
            SELECT
                date_trunc('month', tx_date)::date AS month_date,
                meter_sale_price_aed
            FROM base
            WHERE tx_date IS NOT NULL
              AND tx_date >= CURRENT_DATE - make_interval(months => $4::int)
        ),
        monthly AS (
            SELECT
                month_date,
                AVG(meter_sale_price_aed)::double precision AS avg_meter_sale_price_aed,
                COUNT(*)::int AS transactions_count
            FROM filtered
            GROUP BY 1
            ORDER BY month_date DESC
            LIMIT $4::int
        )
        SELECT
            to_char(month_date, 'YYYY-MM') AS month,
            avg_meter_sale_price_aed,
            transactions_count
        FROM monthly
        ORDER BY month_date ASC
    """
    rows = await conn.fetch(
        sql,
        source_object_key,
        property_type,
        location,
        months,
    )
    return [
        {
            "month": str(row["month"]),
            "avg_meter_sale_price_aed": float(row["avg_meter_sale_price_aed"] or 0.0),
            "transactions_count": int(row["transactions_count"] or 0),
        }
        for row in rows
    ]


def _build_trend_payload(
    request: dict[str, str | int | list[str] | None],
    points: list[dict[str, object]],
) -> dict[str, object]:
    req_kind = str(request.get("kind") or "commercial_transactions_count_trend")
    metric = (
        "avg_meter_sale_price_aed"
        if req_kind == "commercial_price_trend"
        else "transactions_count"
    )
    if not points:
        months = int(request.get("months") or 12)
        location = request.get("location")
        summary = [f"I found no matching transactions in the requested range ({months} months)."]
        if location:
            summary.append(
                f"I could not compute a reliable trend for {location} because no records were found."
            )
        return {
            "intent": "trend_analysis",
            "chart_type": "line",
            "x_axis": "month",
            "y_axis": metric,
            "series": [],
            "summary": summary,
        }

    ordered_series: list[dict[str, object]] = []
    for point in points:
        month = str(point.get("month") or "").strip()
        if not month:
            continue
        ordered_series.append(
            {
                "month": month,
                metric: point.get(metric),
            }
        )

    if not ordered_series:
        return {
            "intent": "trend_analysis",
            "chart_type": "line",
            "x_axis": "month",
            "y_axis": metric,
            "series": [],
            "summary": [
                "I found rows, but they did not include valid trend points after parsing."
            ],
        }

    values = [float(item.get(metric) or 0.0) for item in ordered_series]
    top = max(ordered_series, key=lambda item: float(item.get(metric) or 0.0))
    low = min(ordered_series, key=lambda item: float(item.get(metric) or 0.0))
    avg_metric = sum(values) / len(values) if values else 0.0
    location = str(request.get("location") or "").strip() or None
    summary_points: list[str] = [
        f"Monthly trend covered {len(ordered_series)} month(s).",
        f"Peak month: {top['month']} ({top[metric]}).",
        f"Lowest month: {low['month']} ({low[metric]}).",
        f"Average {metric.replace('_', ' ')}: {avg_metric:.2f}.",
    ]
    if len(ordered_series) <= 2:
        location_fragment = f" for {location}" if location else ""
        summary_points.append(
            f"I found only {len(ordered_series)} month(s) of matching data in {location_fragment} which may be insufficient for a reliable trend."
            .replace("  ", " ")
        )
    return {
        "intent": "trend_analysis",
        "chart_type": "line",
        "x_axis": "month",
        "y_axis": metric,
        "series": ordered_series,
        "summary": summary_points,
    }


async def _build_analytics_payload(
    conn,
    question: str,
) -> dict[str, object] | None:
    request = _trend_request_from_question(question)
    if not request:
        return None

    months = int(request.get("months") or 12)
    if months <= 0:
        months = 12
    property_type = str(request.get("property_type") or "").strip() or None

    try:
        source_object_key = await resolve_source_object_key_with_conn(
            conn,
            source_object_key=None,
            file_name_prefix=DEFAULT_TRANSACTIONS_PREFIX,
        )
    except Exception:
        return None

    if str(request.get("kind") or "") == "commercial_compare_trend":
        locations = request.get("locations")
        if not locations:
            return None
        merged_rows: dict[str, dict[str, object]] = {}
        seen_locations: list[str] = []
        for location in locations[:3]:
            loc = str(location or "").strip()
            if not loc:
                continue
            seen_locations.append(loc)
            points = await _fetch_transaction_trend_rows(
                conn=conn,
                source_object_key=source_object_key,
                property_type=property_type,
                location=loc,
                months=months,
            )
            for point in points:
                month = str(point["month"])
                bucket = merged_rows.setdefault(month, {"month": month})
                bucket[loc] = point["transactions_count"]
        rows = [merged_rows[month] for month in sorted(merged_rows.keys())]
        summary = [
            "Comparison trend is based on transaction counts per location.",
            "Each column in series corresponds to one location.",
        ]
        if rows and len(rows) < 2:
            summary.append("I found only 1 month of overlapping data between selected locations.")
        if not rows:
            summary = [
                "No comparable transaction trend rows were available for the selected locations."
            ]
        return {
            "intent": "comparison_analysis",
            "chart_type": "line",
            "x_axis": "month",
            "y_axis": "transactions_count",
            "series": rows,
            "summary": summary,
            "locations": seen_locations,
        }

    location = str(request.get("location") or "").strip() or None
    points = await _fetch_transaction_trend_rows(
        conn=conn,
        source_object_key=source_object_key,
        property_type=property_type,
        location=location,
        months=months,
    )
    return _build_trend_payload(request=request, points=points)


def _is_quota_error(exc: Exception) -> bool:
    text = str(exc or "").lower()
    return (
        "usage limits" in text
        or "quota" in text
        or "rate limit" in text
        or "regain access on" in text
    )


def _quota_error_message(exc: Exception) -> str:
    text = str(exc or "").strip()
    if text:
        return (
            "Answer generation is temporarily unavailable because the configured LLM API quota "
            f"has been exceeded. Provider details: {text}"
        )
    return (
        "Answer generation is temporarily unavailable because the configured LLM API quota "
        "has been exceeded."
    )


def _utc_now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def _serialize_rows(rows: list[dict]) -> str:
    try:
        return json.dumps(rows, default=str, ensure_ascii=False)
    except Exception:
        return str(rows)


def _compact_log_rows(rows: list[dict]) -> str:
    """Produce a compact summary of context rows for logging.

    Instead of serializing the full row (content + metadata + compact_facts),
    log only the id, score, and a truncated facts summary.  This cuts log
    payload size by ~80 % per row.
    """
    if not rows:
        return "[]"
    summaries: list[dict] = []
    for row in rows:
        entry: dict = {}
        if row.get("id"):
            entry["id"] = row["id"]
        for score_key in ("rrf_score", "keyword_score"):
            if score_key in row:
                entry[score_key] = row[score_key]
        facts = row.get("compact_facts")
        if isinstance(facts, (list, tuple)) and facts:
            joined = ", ".join(str(f) for f in facts)
            entry["facts"] = joined[:150] + ("…" if len(joined) > 150 else "")
        elif row.get("content"):
            entry["facts"] = str(row["content"])[:120] + "…"
        summaries.append(entry)
    try:
        return json.dumps(summaries, default=str, ensure_ascii=False)
    except Exception:
        return str(summaries)


def _log_stage_handoff(
    *,
    stage: str,
    started_at: str,
    started_perf: float,
    question: str,
    destination: str,
    rows: list[dict] | None = None,
    extra: dict[str, object] | None = None,
) -> None:
    ended_at = _utc_now_iso()
    duration_ms = (time.perf_counter() - started_perf) * 1000.0
    logger.info(
        "agent_handoff stage=%s started_at=%s ended_at=%s duration_ms=%.2f destination=%s question_chars=%s rows=%s payload=%s extra=%s",
        stage,
        started_at,
        ended_at,
        duration_ms,
        destination,
        len(question or ""),
        0 if rows is None else len(rows),
        "[]" if rows is None else _compact_log_rows(rows),
        extra or {},
    )


_FRESHNESS_SIGNALS = (
    "current",
    "latest",
    "today",
    "recent",
    "right now",
    "breaking",
    "news",
)

_MARKET_DATA_SIGNALS = (
    "appreciation",
    "price trend",
    "price history",
    "market trend",
    "growth rate",
    "track record",
    "year-over-year",
    "yoy",
    "forecast",
    "prediction",
    "outlook",
    "emerging area",
    "up and coming",
    "best area",
    "top area",
    "best investment",
    "invest in",
    "market performance",
    "rental yield",
    "roi",
    "return on investment",
    "price per sqft",
    "price per sq ft",
    "average price",
    "median price",
    "how much",
    "worth now",
    "2024",
    "2025",
    "2026",
    "this year",
    "last year",
    # Real-estate budget / property queries
    "real estate",
    "property",
    "apartment",
    "villa",
    "townhouse",
    "penthouse",
    "studio",
    "bedroom",
    "buy",
    "purchase",
    "budget",
    "aed",
    "dirham",
    "off-plan",
    "off plan",
    "handover",
    "developer",
    "area",
    "community",
    "location",
    "neighbourhood",
    "neighborhood",
    "district",
    "dubai marina",
    "downtown",
    "jvc",
    "business bay",
    "palm jumeirah",
    "arabian ranches",
    "dubai hills",
    "mortgage",
    "loan",
    "finance",
    "interest rate",
    "payment plan",
    "visa",
    "golden visa",
    "residency",
)

_GEOPOLITICAL_SIGNALS = (
    "war",
    "conflict",
    "iran",
    "israel",
    "ukraine",
    "russia",
    "middle east",
    "sanction",
    "ceasefire",
)

_REGULATORY_SIGNALS = (
    "licens",
    "licensing",
    "registration",
    "register",
    "permit",
    "timeline",
    "document",
    "requirement",
    "how to get",
    "how do i",
    "steps to",
    "apply for",
    "application process",
    "what do i need",
    "what documents",
    "fees for",
    "cost of",
    "how long",
    "rera",
    "trakheesi",
    "drei",
    "company formation",
    "trade license",
    "free zone",
    "mainland",
    "visa requirement",
    "golden visa",
    "residency",
    "procedure",
)


def _should_augment_with_web(question: str) -> bool:
    q = (question or "").strip().lower()
    if not q:
        return False
    return (
        any(s in q for s in _FRESHNESS_SIGNALS)
        or any(s in q for s in _GEOPOLITICAL_SIGNALS)
        or any(s in q for s in _REGULATORY_SIGNALS)
    )


def _question_benefits_from_web(question: str) -> bool:
    """Check if the question is about market data, trends, investments, or
    regulatory/licensing topics that benefit from fresh web data."""
    q = (question or "").strip().lower()
    if not q:
        return False
    return any(s in q for s in _MARKET_DATA_SIGNALS) or any(s in q for s in _REGULATORY_SIGNALS)


def _context_rows_are_stale(context_rows: list[dict], max_age_days: int = 365) -> bool:
    """Check if the majority of retrieved context rows have old data
    (based on last_updated_at or metadata dates)."""
    from datetime import datetime, timezone, timedelta
    if not context_rows:
        return False
    cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
    stale_count = 0
    checked = 0
    for row in context_rows[:8]:
        date_str = None
        meta = row.get("metadata") or {}
        date_str = (
            row.get("last_updated_at")
            or meta.get("last_updated_at")
            or meta.get("date")
            or meta.get("published_date")
        )
        if not date_str:
            continue
        try:
            if isinstance(date_str, str):
                # Handle common formats
                for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S%z"):
                    try:
                        dt = datetime.strptime(date_str[:26], fmt)
                        if dt.tzinfo is None:
                            dt = dt.replace(tzinfo=timezone.utc)
                        break
                    except ValueError:
                        continue
                else:
                    continue
            elif hasattr(date_str, "year"):
                dt = date_str if date_str.tzinfo else date_str.replace(tzinfo=timezone.utc)
            else:
                continue
            checked += 1
            if dt < cutoff:
                stale_count += 1
        except Exception:
            continue
    # If we checked at least 2 rows and most are stale, trigger web
    return checked >= 2 and stale_count >= checked * 0.6


def _should_run_web_search(
    web_mode: str,
    question: str,
    context_rows: list[dict] | None = None,
    coverage: str | None = None,
) -> bool:
    mode = (web_mode or "auto").strip().lower()
    if mode == "off":
        return False
    if mode == "on":
        return True
    # No local results at all → always search web
    if context_rows is not None and len(context_rows) == 0:
        return True
    # Coverage is none or low → local data is insufficient, search web
    if coverage in ("none", "low"):
        return True
    # Original freshness/geopolitical signals
    if _should_augment_with_web(question):
        return True
    # Market/investment questions benefit from fresh web data
    if _question_benefits_from_web(question):
        return True
    # If retrieved data is stale, supplement with web
    if context_rows and _context_rows_are_stale(context_rows):
        return True
    return False


def _web_hits_to_context_rows(web_hits: list[dict]) -> list[dict]:
    rows: list[dict] = []
    for item in web_hits:
        title = str(item.get("title") or "").strip()
        snippet = str(item.get("snippet") or "").strip()
        link = str(item.get("link") or "").strip()
        published_date = str(item.get("published_date") or "").strip() or None
        recency_days_hint_raw = item.get("recency_days_hint")
        try:
            recency_days_hint = int(recency_days_hint_raw) if recency_days_hint_raw is not None else None
        except (TypeError, ValueError):
            recency_days_hint = None
        parts = [part for part in (title, snippet, link) if part]
        content = " - ".join(parts).strip()
        if not content:
            continue
        rows.append(
            {
                "content": content,
                "source_object_key": link or None,
                "metadata": {
                    "title": title or "Web result",
                    "source_org": "Web Search",
                    "source_object_key": link or None,
                    "last_updated_at": published_date,
                    "recency_days_hint": recency_days_hint,
                },
            }
        )
    return rows


def _merge_hybrid_and_web_rows(
    hybrid_rows: list[dict],
    web_hits: list[dict],
    top_k: int,
    prefer_web: bool = False,
) -> list[dict]:
    if not web_hits:
        return hybrid_rows[:top_k]

    web_rows = _web_hits_to_context_rows(web_hits)
    if not web_rows:
        return hybrid_rows[:top_k]
    if not hybrid_rows:
        return web_rows[:top_k]
    if top_k <= 1:
        return web_rows[:1] if prefer_web else hybrid_rows[:1]

    web_budget = min(3, len(web_rows), max(1, top_k // 3))
    db_budget = max(1, top_k - web_budget)

    if prefer_web:
        merged = web_rows[:web_budget] + hybrid_rows[:db_budget]
    else:
        merged = hybrid_rows[:db_budget] + web_rows[:web_budget]
    if len(merged) < top_k:
        if prefer_web:
            merged.extend(web_rows[web_budget : web_budget + (top_k - len(merged))])
        else:
            merged.extend(hybrid_rows[db_budget : db_budget + (top_k - len(merged))])
    return merged[:top_k]


def _freshness_preferred_rows(
    hybrid_rows: list[dict],
    web_hits: list[dict],
    top_k: int,
    prefer_web: bool = False,
) -> list[dict]:
    if prefer_web:
        web_rows = _web_hits_to_context_rows(web_hits)
        if web_rows:
            return web_rows[:top_k]
    return _merge_hybrid_and_web_rows(hybrid_rows, web_hits, top_k, prefer_web=prefer_web)


# ---------------------------------------------------------------------------
# Node: route_intent
# ---------------------------------------------------------------------------

def route_intent(state: AgentState) -> dict:
    """
    Parse the user question and decide which retrieval path to take.
    Uses a lightweight heuristic first; if the question explicitly looks
    like arithmetic the calculator path is chosen immediately.
    """
    question = (state.get("question") or "").strip().lower()
    trace: list[str] = list(state.get("reasoning_trace") or [])

    chart_request = _trend_request_from_question(question)
    if chart_request:
        trace.append("INTENT: trend_analysis — detected chart/trend request.")
        return {"intent": "trend_analysis", "reasoning_trace": trace, "routing": chart_request}

    # Heuristic: pure maths question
    math_signals = ("calculate", "what is", "how much is", "%", "percent of", "roi", "yield of")
    digit_ratio = sum(c.isdigit() for c in question) / max(len(question), 1)
    if any(s in question for s in math_signals) and digit_ratio > 0.05:
        trace.append("INTENT: calculator — detected arithmetic-heavy query.")
        return {"intent": "calculator", "reasoning_trace": trace}

    if any(marker in question for marker in ("buy", "buying", "hold", "avoid", "recommend", "recommendation", "investment recommendation", "final verdict")):
        trace.append("INTENT: financial_verdict — detected recommendation/decision question.")
        return {"intent": "financial_verdict", "reasoning_trace": trace}

    if any(marker in question for marker in ("is this a good time", "is this a good", "should i buy", "should i invest", "should i purchase")):
        trace.append("INTENT: financial_verdict — detected explicit buy/sell decision question.")
        return {"intent": "financial_verdict", "reasoning_trace": trace}

    # Heuristic: explicit structured SQL/aggregation signal
    sql_signals = ("how many", "count of", "total number", "list all", "top 10", "rank", "average", "median", "sum")
    if any(s in question for s in sql_signals):
        inferred_intent = "aggregation_query"
        if "compare" in question and _looks_like_analytics_query(question):
            inferred_intent = "comparison_analysis"
        trace.append(f"INTENT: {inferred_intent} — detected structured analytical query.")
        return {"intent": inferred_intent, "reasoning_trace": trace}

    if _looks_like_analytics_query(question):
        trace.append("INTENT: aggregation_query — detected analytical query.")
        return {"intent": "aggregation_query", "reasoning_trace": trace}

    # Heuristic: discovery / greeting / vague goals
    greeting_signals = ("hello", "hi", "hey", "good morning", "good evening", "how are you")
    vague_signals = (
        "don't know", "not sure", "guide me", "help me start", "where to start",
        "help me invest", "i want to invest", "i want to buy", "looking to buy",
        "advise me", "need help", "help me"
    )
    import re
    words = re.sub(r'[^\w\s]', '', question).split()
    if (len(words) <= 6 and any(w in greeting_signals for w in words)) or \
       any(s in question for s in vague_signals):
        trace.append("INTENT: discovery — greeting or needs profiling detected.")
        return {"intent": "discovery", "reasoning_trace": trace}

    trace.append("INTENT: general_rag — default vector + keyword retrieval.")
    return {"intent": "semantic", "reasoning_trace": trace}

# ---------------------------------------------------------------------------
# Node: discovery_chat
# ---------------------------------------------------------------------------

async def discovery_chat(state: AgentState) -> dict:
    """
    Handle greetings, vague queries, or requests for guidance by acting as a 
    personal Dubai guide. Skips heavy RAG and outputs a conversational response 
    aimed at profiling the user's needs.
    """
    question = state.get("question", "")
    history = state.get("history") or []
    user_profile = state.get("user_profile")
    memory_profile = state.get("memory_profile")
    trace: list[str] = list(state.get("reasoning_trace") or [])
    timings: dict[str, float] = dict(state.get("timings_ms") or {})
    
    t0 = time.perf_counter()
    answer = discovery_chat_llm(
        question=question,
        history=history,
        user_profile=user_profile,
        memory_profile=memory_profile,
    )
    elapsed = (time.perf_counter() - t0) * 1000.0
    timings["agent_discovery_ms"] = elapsed
    
    trace.append(f"DISCOVERY: generated profiling response in {elapsed:.0f}ms.")
    
    # Return coverage="discovery" to bypass strict guardrail citation warnings
    return {
        "answer": answer,
        "coverage": "discovery",
        "reasoning_trace": trace,
        "timings_ms": timings,
    }


# ---------------------------------------------------------------------------
# Node: retrieve
# ---------------------------------------------------------------------------

async def retrieve(state: AgentState) -> dict:
    """
    Execute the appropriate tool based on `intent`.
    Falls back gracefully to empty context on errors.
    """
    intent = state.get("intent", "semantic")
    question = state.get("question", "")
    top_k = state.get("top_k", 8)
    web_search_mode = str(state.get("web_search_mode") or "auto")
    user_profile = state.get("user_profile")
    pool = state.get("db_pool")
    timings: dict[str, float] = dict(state.get("timings_ms") or {})
    trace: list[str] = list(state.get("reasoning_trace") or [])

    context_rows: list[dict] = []
    analytics_payload: dict[str, object] | None = None

    try:
        t0 = time.perf_counter()
        started_at = _utc_now_iso()
        if intent == "calculator":
            # Extract the numeric expression embedded in the question.
            # Try to find a pattern like "5% of 1000000" or "50000 / 1000000 * 100"
            # by stripping leading NL words and capturing the mathematical part.
            import re as _re
            # Attempt 1: look for an explicit expression after keywords like "calculate", "what is", "compute"
            expr_match = _re.search(
                r"(?:calculate|compute|what is|evaluate|what's)\s+(.*?)(?:\?|$)",
                question.lower(),
            )
            raw_expr = expr_match.group(1).strip() if expr_match else question
            # Attempt 2: replace "X% of Y" → X/100*Y
            raw_expr = _re.sub(
                r"(\d[\d,]*(?:\.\d+)?)\s*%\s*of\s*(\d[\d,]*(?:\.\d+)?)",
                lambda m: f"{m.group(1).replace(',', '')} / 100 * {m.group(2).replace(',', '')}",
                raw_expr,
            )
            # Strip remaining non-math characters (words, commas in text context)
            raw_expr = _re.sub(r"[^0-9\.\+\-\*\/\(\)\*\*\s]", " ", raw_expr).strip()
            result = calculator_tool(raw_expr)
            calc_text = (
                f"Calculator result: {result.get('result')}"
                if "result" in result
                else f"Calculator error: {result.get('error')}"
            )
            context_rows = [{"content": calc_text, "source_object_key": None, "metadata": {}}]
            trace.append(f"RETRIEVE[calculator]: {calc_text}")
            _log_stage_handoff(
                stage="retrieve",
                started_at=started_at,
                started_perf=t0,
                question=question,
                destination="calculator_context_rows",
                rows=context_rows,
                extra={"intent": intent},
            )

        elif intent in _ANALYTICS_INTENTS:
            if pool is None:
                raise RuntimeError("db_pool not available in state")
            async with pool.acquire() as conn:
                analytics_payload = await _build_analytics_payload(conn, question)
                if analytics_payload is None:
                    fallback_rows, retrieval_timings = await semantic_search_tool(
                        question, top_k, conn, profile=user_profile
                    )
                    timings.update(retrieval_timings)
                    context_rows = fallback_rows
                else:
                    rows = analytics_payload.get("series") or []
                    for row in rows:
                        row_text = ", ".join(
                            f"{k}={v}" for k, v in row.items() if k != "month"
                        ) or "point"
                        context_rows.append(
                            {
                                "content": f"{row.get('month')}: {row_text}",
                                "source_object_key": "transactions_trend",
                                "metadata": {
                                    "title": "Transaction trend point",
                                    "source_org": "rag_documents_raw",
                                    "source_file": "transactions",
                                },
                            }
                        )

            trace.append(
                "RETRIEVE[analytics]: generated structured trend/aggregation rows."
                if analytics_payload is not None
                else "RETRIEVE[analytics]: no structured trend result; used semantic fallback rows."
            )
            _log_stage_handoff(
                stage="retrieve",
                started_at=started_at,
                started_perf=t0,
                question=question,
                destination="analytics_context_rows",
                rows=context_rows,
                extra={"intent": intent, "analytics_payload": bool(analytics_payload)},
            )

        elif intent == "document_qa":
            # Build a simple parameterised query against rag_documents_raw for structured counts
            if pool is None:
                raise RuntimeError("db_pool not available in state")
            async with pool.acquire() as conn:
                rows, retrieval_timings = await semantic_search_tool(
                    question, top_k, conn, profile=user_profile
                )
            context_rows = rows
            trace.append(f"RETRIEVE[document_qa]: delegated to hybrid search and got {len(context_rows)} rows.")
            _log_stage_handoff(
                stage="retrieve",
                started_at=started_at,
                started_perf=t0,
                question=question,
                destination="document_qa_context_rows",
                rows=context_rows,
                extra={"intent": intent},
            )

        else:
            # Default: semantic / hybrid search
            if pool is None:
                raise RuntimeError("db_pool not available in state")
            async with pool.acquire() as conn:
                context_rows, retrieval_timings = await semantic_search_tool(
                    question, top_k, conn, profile=user_profile
                )
            timings.update(retrieval_timings)
            trace.append(f"RETRIEVE[semantic]: found {len(context_rows)} context rows.")
            _log_stage_handoff(
                stage="retrieve",
                started_at=started_at,
                started_perf=t0,
                question=question,
                destination="semantic_context_rows",
                rows=context_rows,
                extra={"intent": intent, "top_k": top_k},
            )

            # Quick coverage pre-check: assess before deciding on web search
            early_coverage = assess_coverage(context_rows) if context_rows else "none"
            if _should_run_web_search(web_search_mode, question, context_rows=context_rows, coverage=early_coverage):
                web_started = time.perf_counter()
                web_started_at = _utc_now_iso()
                web_hits, web_meta = search_web_multi(
                    question,
                    max_results=3,
                    attempts=settings.web_search_attempts,
                )
                timings["agent_web_search_ms"] = (time.perf_counter() - web_started) * 1000.0
                timings["agent_web_search_attempts"] = float(int(web_meta.get("web_attempts", 0)))
                prefer_web = _should_augment_with_web(question)
                merged_rows = _freshness_preferred_rows(
                    context_rows,
                    web_hits,
                    top_k,
                    prefer_web=prefer_web,
                )
                web_rows_added = max(0, len(merged_rows) - len(context_rows[:top_k]))
                context_rows = merged_rows
                trace.append(
                    "RETRIEVE[semantic+web]: "
                    f"mode={web_search_mode}, web_attempts={int(web_meta.get('web_attempts', 0))}, "
                    f"web_hits={len(web_hits)}, web_rows_added={web_rows_added}, prefer_web={prefer_web}."
                )
                _log_stage_handoff(
                    stage="retrieve_web_merge",
                    started_at=web_started_at,
                    started_perf=web_started,
                    question=question,
                    destination="semantic_context_rows_after_web_merge",
                    rows=context_rows,
                    extra={
                        "web_hits": len(web_hits),
                        "web_attempts": int(web_meta.get("web_attempts", 0)),
                        "prefer_web": prefer_web,
                    },
                )

        timings["agent_retrieve_ms"] = (time.perf_counter() - t0) * 1000.0
    except Exception as exc:
        logger.warning("agent_retrieve_failed intent=%s error=%s", intent, exc)
        trace.append(f"RETRIEVE[{intent}]: failed — {exc}. Using empty context.")

    return {
        "context_rows": context_rows,
        "analytics_payload": analytics_payload,
        "reasoning_trace": trace,
        "timings_ms": timings,
    }


# ---------------------------------------------------------------------------
# Node: counterfactual_branch
# ---------------------------------------------------------------------------

async def counterfactual_branch(state: AgentState) -> dict:
    """
    Generate N counterfactual "what-if" questions and retrieve evidence
    for each one, building a dialectical evidence space for CF-RAG.
    """
    from app.settings import settings

    question = state.get("question", "")
    pool = state.get("db_pool")
    top_k = max(3, (state.get("top_k") or 8) // 2)
    user_profile = state.get("user_profile")
    trace: list[str] = list(state.get("reasoning_trace") or [])
    timings: dict[str, float] = dict(state.get("timings_ms") or {})
    n = getattr(settings, "cf_rag_hypotheses_count", 3)

    cf_questions: list[str] = []
    cf_contexts: list[list[dict]] = []

    try:
        t0 = time.perf_counter()
        started_at = _utc_now_iso()
        cf_questions = generate_counterfactuals(question, n=n)
        trace.append(f"Looking at {len(cf_questions)} different angles to give you a complete picture.")

        if pool is not None:
            for cf_q in cf_questions:
                try:
                    async with pool.acquire() as conn:
                        rows, _ = await semantic_search_tool(cf_q, top_k, conn, profile=user_profile)
                    cf_contexts.append(rows)
                    trace.append(f"Found {len(rows)} results for: '{cf_q[:60]}…'")
                    _log_stage_handoff(
                        stage="counterfactual_retrieve",
                        started_at=started_at,
                        started_perf=t0,
                        question=cf_q,
                        destination="counterfactual_context_rows",
                        rows=rows,
                        extra={"parent_question": question[:120], "top_k": top_k},
                    )
                except Exception as exc:
                    logger.warning("cf_retrieve_failed question=%s error=%s", cf_q[:60], exc)
                    cf_contexts.append([])
        else:
            cf_contexts = [[] for _ in cf_questions]

        timings["agent_cf_branch_ms"] = (time.perf_counter() - t0) * 1000.0
    except Exception as exc:
        logger.warning("counterfactual_branch_failed error=%s", exc)
        trace.append(f"CF-RAG: skipped due to error — {exc}.")

    return {
        "counterfactual_questions": cf_questions,
        "counterfactual_contexts": cf_contexts,
        "reasoning_trace": trace,
        "timings_ms": timings,
    }


# ---------------------------------------------------------------------------
# Node: cot_generate
# ---------------------------------------------------------------------------

def cot_generate(state: AgentState) -> dict:
    """
    Invoke the CoT-enhanced LLM call (chat_with_cot_context) with both
    the primary context and counterfactual evidence, then synthesise a
    final answer via CF-RAG dialectical synthesis.
    """
    question = state.get("question", "")
    context_rows = state.get("context_rows") or []
    cf_contexts = state.get("counterfactual_contexts") or []
    cf_questions = state.get("counterfactual_questions") or []
    history = state.get("history") or []
    memory_profile = state.get("memory_profile")
    answer_style = state.get("answer_style", "short_summary")
    web_search_mode = str(state.get("web_search_mode") or "auto").strip().lower()
    intent = str(state.get("intent") or "semantic").strip()
    trace: list[str] = list(state.get("reasoning_trace") or [])
    timings: dict[str, float] = dict(state.get("timings_ms") or {})
    analytics_payload = state.get("analytics_payload")

    try:
        t0 = time.perf_counter()
        started_at = _utc_now_iso()

        if intent in _ANALYTICS_INTENTS:
            if isinstance(analytics_payload, dict):
                summary_points = analytics_payload.get("summary") or []
                summary_lines = [
                    str(item)
                    for item in summary_points
                    if str(item).strip()
                ]
                if not summary_lines:
                    summary_lines = [
                        "I found data for the requested trend but could not derive a concise structured summary."
                    ]
                answer = "\n".join([f"- {line}" for line in summary_lines[:4]])
                trace.append("CoT STEP SKIP: analytics intent uses structured summary output.")
                timings["agent_cot_generate_ms"] = (time.perf_counter() - t0) * 1000.0
                return {"answer": answer, "reasoning_trace": trace, "timings_ms": timings}
            trace.append("CoT STEP: analytics payload missing; falling back to direct context synthesis.")
            answer = chat_with_context(
                question,
                context_rows,
                history,
                answer_style=answer_style,
            )
            timings["agent_cot_generate_ms"] = (time.perf_counter() - t0) * 1000.0
            return {"answer": answer, "reasoning_trace": trace, "timings_ms": timings}

        if _should_augment_with_web(question):
            _log_stage_handoff(
                stage="cot_generate_prepare",
                started_at=started_at,
                started_perf=t0,
                question=question,
                destination="chat_with_context",
                rows=context_rows,
                extra={"history_messages": len(history), "answer_style": answer_style, "mode": "freshness_direct"},
            )
            trace.append("CoT STEP 1: Freshness-sensitive question detected; using direct context synthesis.")
            answer = chat_with_context(
                question,
                context_rows,
                history,
                answer_style=answer_style,
            )
            trace.append(
                f"CoT STEP 2: Direct context synthesis generated for freshness question ({len(answer)} chars)."
            )
            timings["agent_cot_generate_ms"] = (time.perf_counter() - t0) * 1000.0
            return {"answer": answer, "reasoning_trace": trace, "timings_ms": timings}

        if web_search_mode == "off" and len(context_rows) <= 8:
            _log_stage_handoff(
                stage="cot_generate_prepare",
                started_at=started_at,
                started_perf=t0,
                question=question,
                destination="chat_with_context",
                rows=context_rows,
                extra={"history_messages": len(history), "answer_style": answer_style, "mode": "web_off_sparse"},
            )
            trace.append(
                "CoT STEP 1: Web search disabled with sparse context; using direct context synthesis."
            )
            answer = chat_with_context(
                question,
                context_rows,
                history,
                answer_style=answer_style,
            )
            trace.append(
                f"CoT STEP 2: Direct context synthesis generated with web disabled ({len(answer)} chars)."
            )
            timings["agent_cot_generate_ms"] = (time.perf_counter() - t0) * 1000.0
            return {"answer": answer, "reasoning_trace": trace, "timings_ms": timings}

        # Pre-step: if local context coverage is insufficient, augment with web search
        if web_search_mode != "off":
            pre_coverage = assess_coverage(context_rows) if context_rows else "none"
            if pre_coverage in ("none", "low"):
                try:
                    web_fallback_started = time.perf_counter()
                    web_hits_fb, web_meta_fb = search_web_multi(
                        question,
                        max_results=5,
                        attempts=settings.web_search_attempts,
                    )
                    timings["agent_cot_web_fallback_ms"] = (time.perf_counter() - web_fallback_started) * 1000.0
                    if web_hits_fb:
                        top_k = state.get("top_k", 8)
                        context_rows = _freshness_preferred_rows(
                            context_rows, web_hits_fb, top_k, prefer_web=True
                        )
                        trace.append(
                            f"WEB FALLBACK: local coverage was '{pre_coverage}'; "
                            f"fetched {len(web_hits_fb)} web results and merged into context."
                        )
                    else:
                        trace.append(
                            f"WEB FALLBACK: local coverage was '{pre_coverage}'; "
                            "web search returned no results."
                        )
                except Exception as web_fb_exc:
                    logger.warning("cot_generate web fallback failed: %s", web_fb_exc)
                    trace.append(f"WEB FALLBACK: failed — {web_fb_exc}")

        # Step 1: Generate the primary CoT answer
        _log_stage_handoff(
            stage="cot_generate_prepare",
            started_at=started_at,
            started_perf=t0,
            question=question,
            destination="chat_with_cot_context",
            rows=context_rows,
            extra={
                "history_messages": len(history),
                "answer_style": answer_style,
                "counterfactual_contexts": len(cf_contexts),
            },
        )
        trace.append("Researching your question from the main evidence…")
        primary_answer = chat_with_cot_context(
            question=question,
            context_rows=context_rows,
            counterfactual_rows=cf_contexts,
            history=history,
            memory_profile=memory_profile,
            answer_style=answer_style,
        )
        trace.append(f"Main answer ready ({len(primary_answer)} chars).")

        # Step 2: Check additional angles for a well-rounded answer
        cf_answers: list[str] = []
        for cf_q, cf_rows in zip(cf_questions, cf_contexts):
            if not cf_rows:
                continue
            cf_ans = chat_with_cot_context(
                question=cf_q,
                context_rows=cf_rows,
                counterfactual_rows=[],
                history=[],
                memory_profile=None,
                answer_style="short_summary",
            )
            cf_answers.append(cf_ans)
            trace.append(f"Checked additional angle: '{cf_q[:50]}…'")

        # Step 3: Combine perspectives into a helpful answer
        if cf_answers:
            answer = synthesize_cf_rag_answer(primary_answer, cf_answers, answer_style=answer_style)
            trace.append("Combined all perspectives into a clear answer.")
        else:
            answer = primary_answer
            trace.append("Using main answer directly (no additional angles needed).")

        timings["agent_cot_generate_ms"] = (time.perf_counter() - t0) * 1000.0
    except Exception as exc:
        logger.warning("cot_generate_failed error=%s", exc)
        trace.append(f"CoT STEP Error: {exc}")
        if _is_quota_error(exc):
            answer = _quota_error_message(exc)
            trace.append("CoT STEP Fallback: quota exhaustion detected; returned provider quota message.")
            return {"answer": answer, "reasoning_trace": trace, "timings_ms": timings}
        try:
            answer = chat_with_context(
                question,
                context_rows,
                history,
                answer_style=answer_style,
            )
            trace.append("CoT STEP Fallback: direct context synthesis succeeded after CoT failure.")
        except Exception as fallback_exc:
            logger.warning("cot_generate_fallback_failed error=%s", fallback_exc)
            if _is_quota_error(fallback_exc):
                answer = _quota_error_message(fallback_exc)
                trace.append("CoT STEP Fallback: quota exhaustion detected during fallback.")
                return {"answer": answer, "reasoning_trace": trace, "timings_ms": timings}
            answer = (
                "I encountered an error during analysis. "
                "Please verify the data with official Dubai Land Department sources."
            )
            trace.append(f"CoT STEP Fallback Error: {fallback_exc}")

    return {"answer": answer, "reasoning_trace": trace, "timings_ms": timings}


# ---------------------------------------------------------------------------
# Node: guardrail
# ---------------------------------------------------------------------------

def guardrail(state: AgentState) -> dict:
    """Apply guardrails (PII redaction, coverage checks, citations)."""
    answer = state.get("answer", "")
    context_rows = state.get("context_rows") or []
    trace: list[str] = list(state.get("reasoning_trace") or [])

    citations = build_citations(context_rows)
    coverage = assess_coverage(context_rows)
    safe_notice = build_safe_notice(answer, coverage)
    answer, guardrail_notice = apply_guardrails(answer, citations, coverage)

    trace.append(
        f"GUARDRAIL: coverage={coverage}, citations={len(citations)}, "
        f"redacted={'yes' if guardrail_notice else 'no'}."
    )

    return {
        "answer": answer,
        "citations": citations,
        "coverage": coverage,
        "safe_notice": safe_notice,
        "guardrail_notice": guardrail_notice,
        "reasoning_trace": trace,
    }


# ---------------------------------------------------------------------------
# Node: checkpoint_store
# ---------------------------------------------------------------------------

async def checkpoint_store(state: AgentState) -> dict:
    """Persist the agent state snapshot to agent_state_checkpoints."""
    pool = state.get("db_pool")
    thread_id = state.get("thread_id") or str(uuid.uuid4())
    conversation_id = state.get("conversation_id")

    if pool is not None:
        try:
            async with pool.acquire() as conn:
                await store_checkpoint(
                    conn,
                    thread_id=thread_id,
                    conversation_id=conversation_id,
                    state_data=dict(state),
                )
        except Exception as exc:
            logger.warning("checkpoint_store_failed thread_id=%s error=%s", thread_id, exc)

    return {}
