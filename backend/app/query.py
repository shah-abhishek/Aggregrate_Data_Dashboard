from __future__ import annotations

import json
import logging
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Literal

import asyncpg
from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from openai import APIConnectionError, APIStatusError
from pydantic import BaseModel, Field

from app.auth_utils import get_active_session
from app.chat_widgets import build_chat_widgets, build_table_widget, detect_table_request, is_history_chart_request
from app.google_search import search_web_multi
from app.ollama import (
    apply_guardrails,
    assess_coverage,
    build_citations,
    build_safe_notice,
    chat_direct,
    chat_direct_stream,
    chat_with_file_and_web_context,
    chat_with_file_context,
    chat_with_context,
    chat_with_context_stream,
    suggest_followup_questions,
    translate_answer,
)
from app.observability import QueryEvent, metrics
from app.profile import load_user_profile
from app.query_rewriter import rewrite_query
from app.search import file_scoped_keyword_search, personalized_hybrid_search
from app.settings import settings


router = APIRouter(prefix="/api/query", tags=["query"])
logger = logging.getLogger("uvicorn.error")


class QueryRequest(BaseModel):
    question: str | None = Field(default=None, min_length=1)
    query: str | None = Field(default=None, min_length=1)
    top_k: int = Field(default=8, ge=1, le=50)
    conversation_id: str | None = Field(default=None, min_length=1)
    history_turns: int | None = Field(default=None, ge=0, le=20)
    answer_style: Literal["short_summary", "long_summary", "step_by_step"] = "short_summary"
    # Optional: force retrieval to a single uploaded file for file-chat mode.
    source_object_key: str | None = Field(default=None, min_length=1)
    # Agentic mode — opt-in, backward-compatible
    enable_agent: bool = Field(default=False)
    include_reasoning_trace: bool = Field(default=False)
    # Optional web retrieval mode:
    # - off: disable web search
    # - auto: use web only for fresh/geopolitical/news-like queries
    # - on: always run web search
    web_search_mode: Literal["off", "auto", "on"] | None = Field(default=None)


# --------------- BE-QUERY-18: Formal Response Schema ---------------


class CitationItem(BaseModel):
    """Structured citation from a retrieved source."""

    title: str = ""
    url: str = ""
    source_org: str | None = None
    last_updated_at: str | None = None


class ActionCardItem(BaseModel):
    """Backend-generated next-best-action recommendation."""

    label: str
    prompt: str
    icon: str | None = None


class QueryResponse(BaseModel):
    """Formal RAG response contract (BE-QUERY-18).

    Required fields: answer, citations, coverage, safe_notice.
    Optional fields: action_cards, reasoning_trace, analytics_payload.
    """

    conversation_id: str
    assistant_message_id: int | None = None
    answer: str
    answer_style: str = "short_summary"
    widgets: list[dict] = Field(default_factory=list)
    suggested_questions: list[str] = Field(default_factory=list)
    citations: list[dict] = Field(default_factory=list)
    coverage: str = "none"
    safe_notice: str | None = None
    guardrail_notice: str | None = None
    action_cards: list[ActionCardItem] = Field(default_factory=list)
    matches: list[dict] = Field(default_factory=list)
    retrieval_mode: str | None = None
    web_hits: int = 0
    web_search_mode: str = "off"
    recent_web_citations_count: int = 0
    freshness_guard_triggered: bool = False
    freshness_guard_reason: str | None = None
    web_search_retry_hits: int = 0
    web_search_attempts: int = 0
    web_search_attempt_target: int = 0
    # Agentic fields (present when enable_agent=true)
    agent_thread_id: str | None = None
    agent_intent: str | None = None
    reasoning_trace: list[str] | None = None
    analytics_payload: dict | None = None
    trend_payload: dict | None = None


# --------------- BE-QUERY-17: Backend Next-Best-Action Engine ---------------

_ACTION_RULES: list[tuple[list[str], list[dict]]] = [
    # ── Specific topics first (before generic "property/investment") ──
    (
        ["visa", "residency", "golden visa"],
        [
            {"label": "Want me to compare visa types?", "prompt": "What are the different types of Dubai visas and their requirements?"},
            {"label": "Should I check your Golden Visa eligibility?", "prompt": "Am I eligible for a UAE Golden Visa based on property investment?"},
        ],
    ),
    (
        [
            "company formation", "business setup", "trade license", "company registration",
            "incorporate", "freezone company", "free zone company", "business license",
            "start a business", "open a business", "register a company", "commercial license",
            "llc formation", "sole proprietorship", "professional license", "mainland company",
            "offshore company", "det", "difc", "adgm",
        ],
        [
            {"label": "Want to know how to buy property through a company in Dubai?", "prompt": "How can I buy Dubai real estate through a company structure?", "icon": "building"},
            {"label": "Should I look into Dubai free zone property investment options?", "prompt": "What are the property investment options for free zone companies in Dubai?", "icon": "map-pin"},
        ],
    ),
    (
        [
            "vat", "value added tax", "tax on property", "property tax",
            "tax exemption", "tax free", "capital gains", "income tax",
            "tax on rent", "tax on rental", "tax registration", "trn",
        ],
        [
            {"label": "Want me to explain VAT on Dubai property transactions?", "prompt": "How does VAT apply to buying, selling, and renting property in Dubai?", "icon": "percent"},
            {"label": "Should I explain the tax-free benefits of Dubai real estate?", "prompt": "What are the tax advantages of investing in Dubai real estate?", "icon": "shield-check"},
        ],
    ),
    (
        [
            "corporate tax", "corporate income tax", "uae corporate tax",
            "business tax", "tax residency", "tax residence", "double taxation",
            "tax treaty", "withholding tax",
        ],
        [
            {"label": "Want to know how UAE corporate tax affects property investment?", "prompt": "How does UAE corporate tax apply to real estate investment companies?", "icon": "building-2"},
            {"label": "Should I explain tax residency benefits for Dubai property owners?", "prompt": "What are the UAE tax residency benefits for property investors?", "icon": "badge-check"},
        ],
    ),
    # ── Generic real estate ──
    (
        ["property", "investment", "real estate", "buy", "purchase"],
        [
            {"label": "Want to see the latest rental price trends?", "prompt": "Show me the Dubai rental price index and recent trends."},
            {"label": "Should I pull up recent DLD transaction data?", "prompt": "What does the Dubai Land Department data show for recent transactions?"},
            {"label": "Want me to compare top areas by investment ROI?", "prompt": "Compare the top 5 Dubai areas by ROI for property investment."},
        ],
    ),
    (
        ["mortgage", "loan", "finance", "bank"],
        [
            {"label": "Want to compare current mortgage rates?", "prompt": "What are the current mortgage rates from major UAE banks?"},
            {"label": "Should I help you calculate your budget?", "prompt": "Help me calculate how much property I can afford with my budget."},
        ],
    ),
    (
        ["rent", "rental", "tenant", "lease"],
        [
            {"label": "Want me to explain your rights as a tenant?", "prompt": "What are my rights as a tenant in Dubai under RERA regulations?"},
            {"label": "Should I show the RERA rental index for your area?", "prompt": "Show me the RERA rental index for my area."},
        ],
    ),
    (
        ["flight", "travel", "tourism", "visit"],
        [
            {"label": "Want tips for your first Dubai visit?", "prompt": "What are the top things to do in Dubai for first-time visitors?"},
        ],
    ),
    (
        ["location", "area", "neighbourhood", "community", "district"],
        [
            {"label": "Should I look up what's nearby in this area?", "prompt": "What amenities and facilities are available in this area?"},
            {"label": "Want to see price trends for this area?", "prompt": "Show me the property price trends for this area over the last year."},
        ],
    ),
    (
        ["off-plan", "offplan", "under construction", "handover"],
        [
            {"label": "Want me to check the developer's track record?", "prompt": "What is the handover track record for major Dubai developers?"},
            {"label": "Should I compare off-plan vs ready properties?", "prompt": "Compare off-plan vs ready property investment in Dubai."},
        ],
    ),
]


def build_action_cards(
    question: str,
    answer: str,
    intent: str | None = None,
    coverage: str | None = None,
    profile: dict | None = None,
) -> list[dict]:
    """Generate contextual next-best-action cards based on query, intent, and user profile."""
    cards: list[dict] = []
    q_lower = (question or "").lower()
    intent_lower = (intent or "").lower()
    combined = f"{q_lower} {intent_lower}"

    for keywords, actions in _ACTION_RULES:
        if any(kw in combined for kw in keywords):
            for action in actions:
                if action not in cards:
                    cards.append(action)

    # Profile-aware: if user has purpose but didn't ask about it, suggest related
    if profile and not cards:
        purpose = (profile.get("purpose_primary") or "").lower()
        if purpose in ("investment", "financial"):
            cards.append({"label": "Want me to share the current investment outlook?", "prompt": "What is the current Dubai real estate investment outlook for 2026?"})
        elif purpose == "residential":
            cards.append({"label": "Should I suggest the best family-friendly areas?", "prompt": "What are the best family-friendly areas to live in Dubai?"})
        elif purpose in ("visa", "residency"):
            cards.append({"label": "Want me to walk you through your visa options?", "prompt": "What are my visa options for living in the UAE?"})

    # If coverage is low/none, suggest verification action
    if coverage in ("none", "low") and not any("verify" in c.get("label", "").lower() for c in cards):
        cards.append({
            "label": "Should I find official DLD/RERA data on this?",
            "prompt": "Can you find official DLD or RERA data to verify this information?",
        })

    return cards[:2]


def _serialize_rows(rows: list[dict]) -> str:
    try:
        return json.dumps(rows, default=str, ensure_ascii=False)
    except Exception:
        return str(rows)


def _is_greeting(question: str) -> bool:
    """Detect simple greetings and vague openers that should skip RAG."""
    _GREETING_SIGNALS = frozenset([
        "hi", "hello", "hey", "good morning", "good evening", "good afternoon",
        "how are you", "what can you do", "help", "start"
    ])
    words = re.sub(r'[^\w\s]', '', question.lower()).split()
    return len(words) <= 5 and bool(frozenset(words) & _GREETING_SIGNALS)


# Dubai/UAE geographic markers for filtering non-relevant documents
_DUBAI_MARKERS = frozenset([
    "dubai", "uae", "emirates", "dld", "rera", "abu dhabi", "sharjah",
    "ajman", "dirham", "aed", "burj", "marina", "jlt", "jbr", "deira",
    "bur dubai", "palm jumeirah", "downtown", "mirdif", "jumeirah",
    "creek", "dip", "dubai land department", "ras al khaimah"
])


def _filter_non_dubai_rows(rows: list[dict]) -> list[dict]:
    """Keep only rows whose content mentions Dubai/UAE topics. Filters out US/UK/India etc data."""
    if not rows:
        return rows

    filtered = [
        r for r in rows
        if any(marker in (r.get("content") or "").lower() for marker in _DUBAI_MARKERS)
    ]

    # If filter removes everything, return original (prefer some data over none)
    return filtered if filtered else rows


_OFF_TOPIC_SIGNALS = frozenset([
    # Legal / court (non-property)
    "lawsuit", "court case", "criminal", "divorce lawyer", "legal advice",
    # Medical / health
    "hospital", "doctor", "medical", "health insurance", "pharmacy",
    # Education
    "school admission", "university admission", "tuition fee",
    # Clearly unrelated
    "recipe", "cooking", "stock market", "cryptocurrency", "crypto",
    "weather forecast", "sports score",
])

_REAL_ESTATE_SIGNALS = frozenset([
    # Core real estate
    "property", "apartment", "villa", "studio", "bedroom", "rent", "buy", "sell",
    "invest", "investment", "mortgage", "loan", "broker", "agent", "dld", "rera",
    "off-plan", "offplan", "handover", "dubai land", "real estate", "sqft", "sq ft",
    "area", "community", "district", "tower", "residence", "residential", "commercial",
    "lease", "tenant", "landlord", "transaction", "title deed", "valuation",
    # Dubai/UAE business & company formation
    "company formation", "business setup", "trade license", "company registration",
    "incorporate", "incorporation", "freezone company", "free zone company",
    "llc formation", "sole proprietorship", "business license", "business permit",
    "start a business", "open a business", "register a company", "register a business",
    "commercial license", "professional license", "business structure",
    "free zone", "mainland company", "offshore company", "det ", "difc", "adgm",
    "company", "business", "shareholder", "director", "memorandum of association",
    "moa", "articles of association", "sponsor", "local sponsor", "visa quota",
    "employment visa", "investor visa", "golden visa", "residency visa",
    "annual renewal", "business bank account", "corporate bank", "auditor",
    "accounting", "bookkeeping", "payroll", "esi", "wps", "salary transfer",
    # Tax & VAT (UAE)
    "vat", "value added tax", "corporate tax", "tax on property", "property tax",
    "tax exemption", "tax free", "capital gains", "income tax", "withholding tax",
    "tax residence", "tax residency", "double taxation", "tax treaty",
    "tax on rent", "tax on rental", "tax registration", "trn",
    "excise tax", "customs duty", "transfer pricing", "tax return", "tax filing",
    "tax planning", "tax structure", "holding company", "tax advisor",
])


def _is_off_topic_for_real_estate(question: str) -> bool:
    """Return True if the question is clearly outside Dubai/UAE real estate, business, and tax scope."""
    q = (question or "").strip().lower()
    if not q:
        return False
    # If any in-scope signal is present, it's not off-topic
    if any(sig in q for sig in _REAL_ESTATE_SIGNALS):
        return False
    # If any off-topic signal matches, flag it
    return any(sig in q for sig in _OFF_TOPIC_SIGNALS)


def _log_handoff(
    *,
    phase: str,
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
        "data_handoff phase=%s started_at=%s ended_at=%s duration_ms=%.2f destination=%s question_chars=%s rows=%s payload=%s extra=%s",
        phase,
        started_at,
        ended_at,
        duration_ms,
        destination,
        len(question or ""),
        0 if rows is None else len(rows),
        "[]" if rows is None else _serialize_rows(rows),
        extra or {},
    )


PROJECT_STATUS_KEYS = (
    "status",
    "project_status",
    "project status",
)

PROJECT_VALUE_PRIMARY_KEYS = (
    "project_value_aed",
    "project value aed",
    "project value (aed)",
    "project_value",
    "project value",
    "value_aed",
    "value aed",
    "aed_value",
    "aed value",
    "contract_value_aed",
    "contract value aed",
)

PROJECT_VALUE_FALLBACK_KEYS = (
    "actual_worth",
    "actual worth",
)

PROJECT_NAME_KEYS = (
    "project_en",
    "project_name_en",
    "project_name",
    "project_en_name",
)

PROJECT_NUMBER_KEYS = (
    "project_number",
    "project_no",
)

PROJECT_TYPE_KEYS = (
    "prj_type_en",
    "project_type_en",
    "project_type",
    "project_classification_en",
)

DEFAULT_PROJECTS_SOURCE_OBJECT_KEY = (
    "raw-docs/www.dubaipulse.gov.ae/2026-02-19/dubai-realstate-data/Projects.csv"
)
DEFAULT_PROJECTS_FILE_PREFIX = "Projects"
DEFAULT_TRANSACTIONS_FILE_PREFIX = "Transactions"
USER_UPLOADS_SOURCE_BUCKET = "user-uploads"

FILE_SQL_ANALYTICS_MARKERS = (
    "how many",
    "count",
    "number of",
    "total records",
    "total rows",
    "dataset size",
    "average",
    "avg",
    "mean",
    "median",
    "sum",
    "total",
    "total price",
    "total worth",
    "minimum",
    "min ",
    "maximum",
    "max ",
    "highest",
    "most ",
    "lowest",
    "group by",
    "breakdown",
    "distribution",
    "compare",
    "by bedrooms",
    "by bedroom",
    "by area",
    "by type",
    "percentage",
    "ratio",
    "share",
    "proportion",
)

FILE_PROPERTY_TYPE_HINTS: tuple[tuple[str, str], ...] = (
    (r"\bapartments?\b", "apartment"),
    (r"\bhouses?\b", "house"),
    (r"\bvillas?\b", "villa"),
    (r"\btownhouses?\b", "townhouse"),
    (r"\bpenthouses?\b", "penthouse"),
    (r"\bstudios?\b", "studio"),
    (r"\boffices?\b", "office"),
    (r"\bbuildings?\b", "building"),
    (r"\blands?\b", "land"),
)


_WEB_FRESHNESS_SIGNALS = (
    "current",
    "latest",
    "today",
    "recent",
    "right now",
    "breaking",
    "news",
)

_WEB_MARKET_DATA_SIGNALS = (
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
)

_WEB_REGULATORY_SIGNALS = (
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

_WEB_GEO_SIGNALS = (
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

_VERDICT_MARKERS = (
    "final verdict",
    "investment recommendation",
    "final recommendation",
    "verdict:",
)

FILE_PROPERTY_TYPE_SYNONYMS: dict[str, tuple[str, ...]] = {
    "house": ("house", "villa", "townhouse"),
    "villa": ("villa", "house", "townhouse"),
    "townhouse": ("townhouse", "house", "villa"),
    "apartment": ("apartment", "flat"),
    "studio": ("studio", "apartment"),
    "penthouse": ("penthouse", "apartment"),
    "office": ("office",),
    "building": ("building",),
    "land": ("land", "plot"),
}

FILE_SQL_ROUTER_EXTRA_MARKERS = (
    "price range",
    "average area",
    "largest area",
    "most expensive",
    "cheapest",
    "top ",
    "highest price per area",
    "show houses",
    "show properties",
    "cost more",
    "more expensive",
    "increase with",
    "increase",
    "standard deviation",
    "most common",
    "affect",
    "tend to",
    "difference",
    "correlation",
    "correlate",
    "predict",
    "per bedroom",
    "per bathroom",
    "per story",
    "above the average price",
    "best price per area",
)

FILE_BOOLEAN_FEATURE_ALIASES: dict[str, tuple[str, ...]] = {
    "airconditioning_bool": ("air conditioning", "airconditioning"),
    "guestroom_bool": ("guest room", "guestroom"),
    "basement_bool": ("basement",),
    "hotwaterheating_bool": ("hot water heating", "hotwaterheating"),
    "prefarea_bool": ("preferred area", "prefarea"),
    "mainroad_bool": ("main road", "mainroad"),
}

FLIGHT_TABLE_PREFERRED_COLUMNS: tuple[str, ...] = (
    "year",
    "month",
    "day",
    "carrier",
    "flight",
    "origin",
    "dest",
    "depdelay",
    "arrdelay",
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_question_text(question: str) -> str:
    return re.sub(r"\s+", " ", (question or "").strip().lower())


def _extract_property_type_hint(question: str) -> str | None:
    q = _normalize_question_text(question)
    for pattern, canonical in FILE_PROPERTY_TYPE_HINTS:
        if re.search(pattern, q):
            return canonical
    return None


def _extract_property_type_terms(question: str) -> list[str] | None:
    hint = _extract_property_type_hint(question)
    if not hint:
        return None
    terms = FILE_PROPERTY_TYPE_SYNONYMS.get(hint, (hint,))
    out: list[str] = []
    for term in terms:
        cleaned = term.strip().lower()
        if cleaned and cleaned not in out:
            out.append(cleaned)
    return out or None


def _source_key_suggests_terms(source_object_key: str, terms: list[str] | None) -> bool:
    if not terms:
        return False
    normalized = re.sub(r"[^a-z0-9]+", " ", source_object_key.lower())
    return any(term in normalized for term in terms)


def _should_route_file_question_to_sql(question: str) -> bool:
    q = _normalize_question_text(question)
    if should_force_sql(q):
        return True
    if _looks_like_file_filter_query(q):
        return True
    return any(marker in q for marker in FILE_SQL_ROUTER_EXTRA_MARKERS)


def should_force_sql(question: str) -> bool:
    q = _normalize_question_text(question)
    return any(marker in q for marker in FILE_SQL_ANALYTICS_MARKERS)


def _looks_like_file_filter_query(question: str) -> bool:
    q = _normalize_question_text(question)
    if not any(prefix in q for prefix in ("show ", "find ", "list ", "get ")):
        return False
    return bool(re.search(r"\b(?:where|with)\b.+(?:<=|>=|=|<|>)", q))


def _is_file_list_query(question: str) -> bool:
    q = _normalize_question_text(question)
    return (
        "show all" in q
        or q.startswith("list ")
        or ("list" in q and "transaction" in q)
        or ("show" in q and "transaction" in q)
        or q.startswith("show houses")
        or q.startswith("show properties")
    )


def _is_file_count_query(question: str) -> bool:
    q = _normalize_question_text(question)
    return any(
        marker in q
        for marker in (
            "how many",
            "count",
            "number of",
            "total rows",
            "total records",
            "dataset size",
        )
    )


def _extract_bedrooms_filter(question: str) -> int | None:
    q = _normalize_question_text(question)
    match = re.search(r"\b(\d+)\s*(?:bedrooms?|beds?|br)\b", q)
    if not match:
        return None
    try:
        bedrooms = int(match.group(1))
    except (TypeError, ValueError):
        return None
    if bedrooms < 0 or bedrooms > 20:
        return None
    return bedrooms


def _parse_number_token(raw: str) -> Decimal | None:
    cleaned = (raw or "").replace(",", "").strip()
    if not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", cleaned):
        return None
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _extract_numeric_condition(
    question: str,
    field_name: str,
    unit_regex: str,
) -> tuple[str, Decimal] | None:
    q = _normalize_question_text(question)
    if field_name not in q and not re.search(unit_regex, q):
        return None

    gt = re.search(
        rf"(?:{field_name}|{unit_regex}).{{0,30}}(?:greater than|more than|above|over)\s*(?P<value>[0-9,]+(?:\.[0-9]+)?)",
        q,
    )
    if gt:
        value = _parse_number_token(gt.group("value"))
        if value is not None:
            return (">", value)

    lt = re.search(
        rf"(?:{field_name}|{unit_regex}).{{0,30}}(?:less than|below|under)\s*(?P<value>[0-9,]+(?:\.[0-9]+)?)",
        q,
    )
    if lt:
        value = _parse_number_token(lt.group("value"))
        if value is not None:
            return ("<", value)
    return None


def _extract_countable_feature_filter(question: str, label: str) -> tuple[str, int] | None:
    q = _normalize_question_text(question)
    if not re.search(label, q):
        return None

    gt = re.search(rf"(?:more than|greater than|over)\s+([0-9]+)\s+{label}", q)
    if gt:
        return (">", int(gt.group(1)))

    lt = re.search(rf"(?:less than|below|under)\s+([0-9]+)\s+{label}", q)
    if lt:
        return ("<", int(lt.group(1)))

    eq_patterns = (
        rf"\bwith\s+([0-9]+)\s+{label}\b",
        rf"\bhave\s+([0-9]+)\s+{label}\b",
        rf"\bhas\s+([0-9]+)\s+{label}\b",
        rf"\b([0-9]+)\s+{label}\b",
    )
    for pattern in eq_patterns:
        match = re.search(pattern, q)
        if match:
            return ("=", int(match.group(1)))
    return None


def _extract_bathrooms_filter(question: str) -> tuple[str, int] | None:
    return _extract_countable_feature_filter(question, r"bathrooms?")


def _extract_parking_spaces_filter(question: str) -> tuple[str, int] | None:
    return _extract_countable_feature_filter(question, r"parking(?:\s+spaces?)?")


def _extract_stories_filter(question: str) -> tuple[str, int] | None:
    q = _normalize_question_text(question)
    story_match = re.search(r"\b([0-9]+)\s*-\s*story\b", q)
    if story_match:
        return ("=", int(story_match.group(1)))
    return _extract_countable_feature_filter(question, r"stories?")


def _extract_area_filter(question: str) -> tuple[str, Decimal] | None:
    q = _normalize_question_text(question)
    gt = re.search(
        r"area\s*(?:is\s*)?(?:greater than|more than|above|over)\s*(?P<value>[0-9,]+(?:\.[0-9]+)?)",
        q,
    )
    if gt:
        value = _parse_number_token(gt.group("value"))
        if value is not None:
            return (">", value)
    lt = re.search(
        r"area\s*(?:is\s*)?(?:less than|below|under)\s*(?P<value>[0-9,]+(?:\.[0-9]+)?)",
        q,
    )
    if lt:
        value = _parse_number_token(lt.group("value"))
        if value is not None:
            return ("<", value)
    return None


def _extract_price_filter(question: str) -> tuple[str, Decimal] | None:
    q = _normalize_question_text(question)
    gt = re.search(
        r"(?:price|worth)\s*(?:is\s*)?(?:greater than|more than|above|over)\s*(?P<value>[0-9,]+(?:\.[0-9]+)?)",
        q,
    )
    if gt:
        value = _parse_number_token(gt.group("value"))
        if value is not None:
            return (">", value)
    lt = re.search(
        r"(?:price|worth)\s*(?:is\s*)?(?:less than|below|under)\s*(?P<value>[0-9,]+(?:\.[0-9]+)?)",
        q,
    )
    if lt:
        value = _parse_number_token(lt.group("value"))
        if value is not None:
            return ("<", value)
    return None


def _extract_boolean_feature_filters(question: str) -> dict[str, bool]:
    q = _normalize_question_text(question)
    out: dict[str, bool] = {}
    for column, aliases in FILE_BOOLEAN_FEATURE_ALIASES.items():
        mentioned = False
        unknown = False
        negative = False
        for alias in aliases:
            if alias in q:
                mentioned = True
                if f"{alias} = unknown" in q or f"{alias}=unknown" in q or f"{alias} unknown" in q:
                    unknown = True
                if f"without {alias}" in q or f"no {alias}" in q or f"not {alias}" in q:
                    negative = True
        if mentioned and not unknown:
            out[column] = not negative
    return out


def _extract_top_n(question: str, default_value: int = 10) -> int:
    q = _normalize_question_text(question)
    match = re.search(r"\btop\s+([0-9]+)\b", q)
    if match:
        return max(1, min(int(match.group(1)), 500))
    match = re.search(r"\b([0-9]+)\s+cheapest\b", q)
    if match:
        return max(1, min(int(match.group(1)), 500))
    return max(1, min(default_value, 500))


def _is_file_comparison_query(question: str) -> bool:
    q = _normalize_question_text(question)
    if (
        "cost more" in q
        or "more expensive" in q
        or "compare" in q
        or "difference" in q
        or "tend to" in q
        or "affect" in q
    ):
        return True
    return "increase" in q and ("price" in q or "worth" in q or "area" in q)


def _is_file_percentage_query(question: str) -> bool:
    q = _normalize_question_text(question)
    return "percentage" in q or "percent" in q


def _is_file_ranking_query(question: str) -> bool:
    q = _normalize_question_text(question)
    return (
        "most expensive" in q
        or "cheapest" in q
        or "largest area" in q
        or "highest price per area" in q
        or "highest price per bedroom" in q
        or "highest price per bathroom" in q
        or "best price per area" in q
        or ("top " in q and ("expensive" in q or "bedrooms" in q or "bathrooms" in q or "area" in q))
        or "which house has the largest area" in q
        or "which house with" in q and "highest price" in q
    )


def _extract_group_dimension(question: str) -> tuple[str, str] | None:
    q = _normalize_question_text(question)
    if "by area" in q or "area wise" in q or "by location" in q:
        return ("area_name", "area")
    if "by type" in q or "by property type" in q:
        return ("property_type", "property type")
    if "by usage" in q:
        return ("usage", "usage")
    if (
        "by bedrooms" in q
        or "by bedroom" in q
        or "by rooms" in q
        or "by room" in q
        or "by number of bedrooms" in q
        or ("distribution" in q and "bedroom" in q)
    ):
        return ("rooms_num", "bedrooms")
    if "by parking" in q or "by parking spaces" in q:
        return ("parking_num", "parking spaces")
    if "by stories" in q or "by number of stories" in q:
        return ("stories_num", "stories")
    if "by bathrooms" in q or "by number of bathrooms" in q:
        return ("bathrooms_num", "bathrooms")
    if "by furnishing status" in q or "by furnishingstatus" in q:
        return ("furnishing_status", "furnishing status")
    return None


def _is_file_avg_per_sqm_query(question: str) -> bool:
    q = _normalize_question_text(question)
    has_sqm = (
        "per sqm" in q
        or "per sq m" in q
        or "per square meter" in q
        or "meter_sale_price" in q
        or "price per sqm" in q
    )
    has_group = ("property type" in q) or ("by type" in q) or ("group by" in q)
    return has_sqm and has_group


def _format_aed(value: Decimal | None) -> str:
    if value is None:
        return "N/A"
    return f"AED {value:,.2f}"


FILE_HOUSE_HINT_TERMS = (
    "house",
    "houses",
    "bedroom",
    "bathroom",
    "parking",
    "stories",
    "story",
    "furnishing",
    "guestroom",
    "air conditioning",
    "basement",
    "preferred area",
    "main road",
)

GENERIC_METRIC_ALIASES: dict[str, tuple[str, ...]] = {
    "price": ("price", "cost", "amount", "value", "worth", "revenue", "sales"),
    "area": ("area", "size", "sqm", "sqft", "square", "meter", "surface"),
    "countable": ("count", "qty", "quantity", "units", "volume"),
}


def _normalize_key_name(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def _split_identifier_tokens(text: str) -> list[str]:
    parts = re.split(r"[^a-z0-9]+", (text or "").lower())
    out: list[str] = []
    for part in parts:
        if not part:
            continue
        if part not in out:
            out.append(part)
        for tok in re.findall(r"[a-z]+|[0-9]+[a-z]*", part):
            if tok and tok not in out:
                out.append(tok)
    return out


def _should_use_generic_schema_path(question: str) -> bool:
    q = _normalize_question_text(question)
    return not any(term in q for term in FILE_HOUSE_HINT_TERMS)


def _extract_group_phrase(question: str) -> str | None:
    q = _normalize_question_text(question)
    m = re.search(r"(?:group(?:ed)? by|by)\s+([a-z0-9_ ]+)", q)
    if not m:
        return None
    raw = m.group(1)
    raw = re.split(r"\b(sorted|order|where|with|and)\b", raw)[0]
    phrase = raw.strip()
    return phrase or None


def _escape_md_cell(value: object) -> str:
    text = str(value if value is not None else "").replace("\n", " ").strip()
    text = text.replace("|", "\\|")
    return text if text else "-"


def _coerce_metadata_dict(raw: object) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            decoded = json.loads(raw)
            if isinstance(decoded, dict):
                return decoded
        except (json.JSONDecodeError, TypeError):
            return {}
    return {}


def _metadata_value_by_norm(metadata: dict, target_norm: str) -> str:
    metadata = _coerce_metadata_dict(metadata)
    if not metadata:
        return ""
    for key, value in metadata.items():
        if _normalize_key_name(str(key)) == target_norm:
            return _escape_md_cell(value)
    return ""


def _choose_table_columns(question: str, columns: list[dict], max_cols: int = 8) -> list[dict]:
    q = _normalize_question_text(question)
    by_norm = {str(col.get("norm") or ""): col for col in columns if str(col.get("norm") or "")}

    # Prefer flight-friendly table columns when present.
    flight_hits = [by_norm[norm] for norm in FLIGHT_TABLE_PREFERRED_COLUMNS if norm in by_norm]
    if len(flight_hits) >= 4:
        return flight_hits[:max_cols]

    # Generic fallback: question-relevant columns first, then frequent columns.
    selected: list[dict] = []
    for col in columns:
        norm = str(col.get("norm") or "")
        display = str(col.get("display") or "").lower()
        if not norm:
            continue
        if norm in q.replace(" ", "") or any(tok in q for tok in _split_identifier_tokens(display)):
            if col not in selected:
                selected.append(col)
        if len(selected) >= max_cols:
            break

    if len(selected) < max_cols:
        for col in columns:
            if col in selected:
                continue
            selected.append(col)
            if len(selected) >= max_cols:
                break
    return selected[:max_cols]


def _build_markdown_table_from_metadata(
    rows: list[dict],
    table_columns: list[dict],
    *,
    max_rows: int = 10,
) -> str:
    if not rows or not table_columns:
        return ""

    headers = [str(col.get("display") or col.get("norm") or "column") for col in table_columns]
    header_line = "| " + " | ".join(_escape_md_cell(h) for h in headers) + " |"
    sep_line = "|" + "|".join([" --- " for _ in headers]) + "|"

    body_lines: list[str] = []
    for row in rows[:max_rows]:
        metadata = _coerce_metadata_dict(row.get("metadata") if hasattr(row, "get") else {})
        cells = []
        for col in table_columns:
            norm = str(col.get("norm") or "")
            cells.append(_metadata_value_by_norm(metadata, norm))
        body_lines.append("| " + " | ".join(cells) + " |")

    if not body_lines:
        return ""
    return "\n".join([header_line, sep_line, *body_lines])


def _build_markdown_table(headers: list[str], rows: list[list[object]]) -> str:
    if not headers or not rows:
        return ""
    header_line = "| " + " | ".join(_escape_md_cell(h) for h in headers) + " |"
    sep_line = "|" + "|".join([" --- " for _ in headers]) + "|"
    body = ["| " + " | ".join(_escape_md_cell(cell) for cell in row) + " |" for row in rows]
    return "\n".join([header_line, sep_line, *body])


def _infer_generic_operation(question: str) -> str | None:
    q = _normalize_question_text(question)
    if "median" in q:
        return "median"
    if "standard deviation" in q or "stddev" in q or "std dev" in q:
        return "stddev"
    if "average" in q or "avg" in q or "mean" in q:
        return "avg"
    if "sum" in q or "total" in q:
        return "sum"
    if "minimum" in q or "min" in q or "lowest" in q:
        return "min"
    if "maximum" in q or "max" in q or "highest" in q:
        return "max"
    if (
        "how many" in q
        or "count" in q
        or "number of" in q
        or "rows are in the dataset" in q
        or "total rows" in q
    ):
        return "count"
    return None


def _is_generic_top_query(question: str) -> bool:
    q = _normalize_question_text(question)
    return (
        "top " in q
        or "highest" in q
        or "largest" in q
        or "most " in q
        or "lowest" in q
        or "cheapest" in q
    )


async def _load_file_schema_profile(
    conn: asyncpg.Connection,
    relation: str,
    source_object_key: str,
) -> dict:
    if relation not in {"rag_documents", "rag_documents_raw"}:
        return {"columns": [], "total_rows": 0}
    rows = await conn.fetch(
        f"""
        WITH file_rows AS (
            SELECT metadata
            FROM {relation}
            WHERE source_bucket = $1
              AND source_object_key = $2
              AND chunk_index = 0
        ),
        kv AS (
            SELECT
                regexp_replace(lower(e.key), '[^a-z0-9]+', '', 'g') AS key_norm,
                e.key AS key_raw,
                NULLIF(btrim(e.value), '') AS value
            FROM file_rows fr
            CROSS JOIN LATERAL jsonb_each_text(fr.metadata) e
        )
        SELECT
            key_norm,
            (array_agg(key_raw ORDER BY length(key_raw), key_raw))[1] AS key_display,
            count(*) FILTER (WHERE value IS NOT NULL) AS non_null_count,
            count(*) FILTER (
                WHERE value IS NOT NULL
                  AND regexp_replace(value, '[^0-9\\.-]', '', 'g') ~ '^-?[0-9]+(\\.[0-9]+)?$'
            ) AS numeric_count,
            count(*) FILTER (
                WHERE value IS NOT NULL
                  AND lower(value) IN ('yes', 'no', 'true', 'false', '1', '0', 'y', 'n', 't', 'f')
            ) AS bool_count
        FROM kv
        GROUP BY key_norm
        ORDER BY non_null_count DESC, key_norm ASC
        """,
        USER_UPLOADS_SOURCE_BUCKET,
        source_object_key,
    )
    total_rows = await conn.fetchval(
        f"""
        SELECT count(*)
        FROM {relation}
        WHERE source_bucket = $1
          AND source_object_key = $2
          AND chunk_index = 0
        """,
        USER_UPLOADS_SOURCE_BUCKET,
        source_object_key,
    )
    columns = []
    for row in rows:
        non_null = int(row["non_null_count"] or 0)
        numeric = int(row["numeric_count"] or 0)
        bool_count = int(row["bool_count"] or 0)
        numeric_ratio = (numeric / non_null) if non_null else 0.0
        bool_ratio = (bool_count / non_null) if non_null else 0.0
        columns.append(
            {
                "norm": str(row["key_norm"] or ""),
                "display": str(row["key_display"] or row["key_norm"] or ""),
                "non_null_count": non_null,
                "numeric_ratio": numeric_ratio,
                "bool_ratio": bool_ratio,
            }
        )
    return {"columns": columns, "total_rows": int(total_rows or 0)}


def _pick_schema_column(
    question: str,
    columns: list[dict],
    *,
    require_numeric: bool = False,
    preferred_alias_group: str | None = None,
) -> dict | None:
    q = _normalize_question_text(question)
    q_compact = _normalize_key_name(q)
    q_tokens = set(_split_identifier_tokens(q))
    candidates = []
    for col in columns:
        norm = str(col.get("norm") or "")
        display = str(col.get("display") or "")
        if not norm:
            continue
        if require_numeric and float(col.get("numeric_ratio") or 0.0) < 0.5:
            continue
        score = 0.0
        if norm in q_compact:
            score += 8.0
        display_l = display.lower()
        if display_l and display_l in q:
            score += 6.0
        token_hits = 0
        for tok in _split_identifier_tokens(f"{norm} {display_l}"):
            if len(tok) <= 1:
                continue
            if tok in q_tokens:
                score += 1.5 if len(tok) > 2 else 0.5
                token_hits += 1
            elif len(tok) > 2 and tok in q_compact:
                score += 1.0
                token_hits += 1
        if token_hits >= 2:
            score += 2.5
        if preferred_alias_group and preferred_alias_group in GENERIC_METRIC_ALIASES:
            aliases = GENERIC_METRIC_ALIASES[preferred_alias_group]
            if any(alias in norm for alias in aliases):
                score += 4.0
        score += float(col.get("numeric_ratio") or 0.0)
        candidates.append((score, col))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    if candidates[0][0] <= 0.0:
        return None
    return candidates[0][1]


def _detect_non_rainy_filter(question: str, columns: list[dict]) -> dict | None:
    q = _normalize_question_text(question)
    markers = (
        "non-rainy",
        "non rainy",
        "no rain",
        "without rain",
        "dry day",
        "dry days",
        "rain free",
        "rain-free",
    )
    if not any(marker in q for marker in markers):
        return None

    for col in columns:
        norm = str(col.get("norm") or "")
        if float(col.get("numeric_ratio") or 0.0) < 0.5:
            continue
        if "rain" in norm or "precip" in norm:
            return {
                "mode": "numeric_zero",
                "norm": norm,
                "display": str(col.get("display") or norm),
            }
    return None


def _is_delay_percentage_query(question: str) -> bool:
    q = _normalize_question_text(question)
    if "percentage" not in q and "percent" not in q:
        return False
    return "delay" in q or "delayed" in q or "late" in q


def _pick_delay_numeric_columns(columns: list[dict]) -> list[dict]:
    picked: list[dict] = []
    for col in columns:
        norm = str(col.get("norm") or "")
        if not norm:
            continue
        if float(col.get("numeric_ratio") or 0.0) < 0.5:
            continue
        if "delay" in norm or "late" in norm:
            picked.append(col)
    return picked


def _is_most_delayed_departures_query(question: str) -> bool:
    q = _normalize_question_text(question)
    has_airport = "airport" in q or "origin" in q
    has_delay = "delay" in q or "delayed" in q
    has_departure = "departure" in q or "departures" in q or "dep_" in q
    has_rank_intent = "most" in q or "highest" in q or "top" in q
    return has_airport and has_delay and has_departure and has_rank_intent


def _pick_airport_group_column(columns: list[dict]) -> dict | None:
    preferred = ("origin", "airport", "depairport", "sourceairport", "fromairport", "iata")
    by_norm: dict[str, dict] = {}
    for col in columns:
        norm = str(col.get("norm") or "")
        if norm:
            by_norm[norm] = col

    for token in preferred:
        for norm, col in by_norm.items():
            if token in norm and float(col.get("numeric_ratio") or 0.0) < 0.5:
                return col

    for col in columns:
        norm = str(col.get("norm") or "")
        if ("origin" in norm or "airport" in norm) and float(col.get("numeric_ratio") or 0.0) < 0.5:
            return col
    return None


def _pick_departure_delay_column(columns: list[dict]) -> dict | None:
    strict = ("depdelay", "departuredelay")
    for col in columns:
        norm = str(col.get("norm") or "")
        if norm in strict and float(col.get("numeric_ratio") or 0.0) >= 0.5:
            return col

    for col in columns:
        norm = str(col.get("norm") or "")
        if "dep" in norm and "delay" in norm and float(col.get("numeric_ratio") or 0.0) >= 0.5:
            return col

    delay_cols = _pick_delay_numeric_columns(columns)
    return delay_cols[0] if delay_cols else None


def _is_most_delayed_carrier_query(question: str) -> bool:
    q = _normalize_question_text(question)
    has_carrier = "airline" in q or "carrier" in q
    has_delay = "delay" in q or "delayed" in q
    has_rank_intent = "most" in q or "highest" in q or "top" in q
    return has_carrier and has_delay and has_rank_intent


def _pick_carrier_group_column(columns: list[dict]) -> dict | None:
    preferred = ("carrier", "airline", "operator", "airlinecode")
    for token in preferred:
        for col in columns:
            norm = str(col.get("norm") or "")
            if token in norm and float(col.get("numeric_ratio") or 0.0) < 0.5:
                return col
    return None


def _extract_delay_threshold_minutes(question: str) -> int:
    q = _normalize_question_text(question)
    hour_match = re.search(r"over\s+([0-9]+)\s*(hour|hours|hr|hrs)", q)
    if hour_match:
        return max(0, int(hour_match.group(1)) * 60)
    minute_match = re.search(r"over\s+([0-9]+)\s*(minute|minutes|min|mins)", q)
    if minute_match:
        return max(0, int(minute_match.group(1)))
    gt_minute_match = re.search(
        r"(greater than|more than)\s+([0-9]+)\s*(minute|minutes|min|mins)",
        q,
    )
    if gt_minute_match:
        return max(0, int(gt_minute_match.group(2)))
    return 0


def _extract_generic_filter_condition(question: str) -> dict | None:
    m = re.search(
        r"\b(?:where|with)\s+([a-zA-Z0-9_ ]+?)\s*(<=|>=|=|<|>)\s*([a-zA-Z0-9_.-]+)",
        question or "",
        re.IGNORECASE,
    )
    if not m:
        return None
    column_phrase = m.group(1).strip()
    operator = m.group(2).strip()
    raw_value = m.group(3).strip().strip(".,;")
    if not column_phrase or not operator or not raw_value:
        return None

    numeric_candidate = raw_value.replace(",", "")
    numeric_value: Decimal | None = None
    try:
        if re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", numeric_candidate):
            numeric_value = Decimal(numeric_candidate)
    except InvalidOperation:
        numeric_value = None

    return {
        "column_phrase": column_phrase,
        "operator": operator,
        "raw_value": raw_value,
        "numeric_value": numeric_value,
        "is_numeric": numeric_value is not None,
    }


def _looks_like_column_reference(value: str) -> bool:
    raw = (value or "").strip()
    if not raw:
        return False
    numeric_candidate = raw.replace(",", "")
    if re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", numeric_candidate):
        return False
    return re.fullmatch(r"[A-Za-z_][A-Za-z0-9_ ]*", raw) is not None


async def _run_generic_schema_sql_analytics(
    conn: asyncpg.Connection,
    relation: str,
    source_object_key: str,
    question: str,
    top_k: int,
    schema_profile: dict,
) -> dict | None:
    columns = list(schema_profile.get("columns") or [])
    if not columns:
        return None

    q = _normalize_question_text(question)
    operation = _infer_generic_operation(question)
    group_phrase = _extract_group_phrase(question)
    group_col = _pick_schema_column(group_phrase or question, columns, require_numeric=False)

    preferred_alias_group = None
    if "price" in q or "cost" in q or "value" in q or "revenue" in q:
        preferred_alias_group = "price"
    elif "area" in q or "size" in q or "sqm" in q or "sqft" in q:
        preferred_alias_group = "area"
    metric_col = _pick_schema_column(
        question,
        columns,
        require_numeric=True,
        preferred_alias_group=preferred_alias_group,
    )
    if metric_col is None:
        metric_col = next((c for c in columns if float(c.get("numeric_ratio") or 0.0) >= 0.5), None)
    filter_spec = _detect_non_rainy_filter(question, columns)
    generic_filter = _extract_generic_filter_condition(question)
    delay_percentage_query = _is_delay_percentage_query(question)
    most_delayed_departures_query = _is_most_delayed_departures_query(question)
    most_delayed_carrier_query = _is_most_delayed_carrier_query(question)

    started = time.perf_counter()
    base_cte = f"""
        WITH file_rows AS (
            SELECT metadata
            FROM {relation}
            WHERE source_bucket = $1
              AND source_object_key = $2
              AND chunk_index = 0
        ),
        parsed AS (
            SELECT
                metadata AS row_metadata,
                (
                    SELECT e.value
                    FROM jsonb_each_text(metadata) e
                    WHERE regexp_replace(lower(e.key), '[^a-z0-9]+', '', 'g') = $3
                    LIMIT 1
                ) AS metric_raw,
                (
                    SELECT e.value
                    FROM jsonb_each_text(metadata) e
                    WHERE regexp_replace(lower(e.key), '[^a-z0-9]+', '', 'g') = $4
                    LIMIT 1
                ) AS group_raw,
                (
                    SELECT e.value
                    FROM jsonb_each_text(metadata) e
                    WHERE regexp_replace(lower(e.key), '[^a-z0-9]+', '', 'g') = $5
                    LIMIT 1
                ) AS filter_raw
            FROM file_rows
        ),
        typed AS (
            SELECT
                row_metadata AS metadata,
                CASE
                    WHEN regexp_replace(COALESCE(metric_raw, ''), '[^0-9\\.-]', '', 'g') ~ '^-?[0-9]+(\\.[0-9]+)?$'
                    THEN regexp_replace(metric_raw, '[^0-9\\.-]', '', 'g')::numeric
                    ELSE NULL
                END AS metric_num,
                CASE
                    WHEN regexp_replace(COALESCE(filter_raw, ''), '[^0-9\\.-]', '', 'g') ~ '^-?[0-9]+(\\.[0-9]+)?$'
                    THEN regexp_replace(filter_raw, '[^0-9\\.-]', '', 'g')::numeric
                    ELSE NULL
                END AS filter_num,
                NULLIF(btrim(COALESCE(group_raw, '')), '') AS group_value
            FROM parsed
        )
    """
    metric_norm = str((metric_col or {}).get("norm") or "")
    group_norm = str((group_col or {}).get("norm") or "")
    filter_norm = str((filter_spec or {}).get("norm") or "")
    metric_display = str((metric_col or {}).get("display") or metric_norm or "value")
    group_display = str((group_col or {}).get("display") or group_norm or "group")
    filter_display = str((filter_spec or {}).get("display") or filter_norm)
    where_clause = "WHERE filter_num = 0" if filter_spec else ""
    filter_note = f"\n- Filter: {filter_display} = 0 (non-rainy rows)" if filter_spec else ""

    if delay_percentage_query:
        delay_cols = _pick_delay_numeric_columns(columns)
        delay_norms = [str(col.get("norm") or "") for col in delay_cols if str(col.get("norm") or "")]
        if delay_norms:
            delayed_row = await conn.fetchrow(
                f"""
                WITH file_rows AS (
                    SELECT metadata
                    FROM {relation}
                    WHERE source_bucket = $1
                      AND source_object_key = $2
                      AND chunk_index = 0
                )
                SELECT
                    count(*) AS total_rows,
                    count(*) FILTER (
                        WHERE EXISTS (
                            SELECT 1
                            FROM jsonb_each_text(file_rows.metadata) e
                            WHERE regexp_replace(lower(e.key), '[^a-z0-9]+', '', 'g') = ANY($3::text[])
                              AND regexp_replace(COALESCE(e.value, ''), '[^0-9\\.-]', '', 'g')
                                  ~ '^-?[0-9]+(\\.[0-9]+)?$'
                              AND regexp_replace(e.value, '[^0-9\\.-]', '', 'g')::numeric > 0
                        )
                    ) AS delayed_rows
                FROM file_rows
                """,
                USER_UPLOADS_SOURCE_BUCKET,
                source_object_key,
                delay_norms,
            )
            db_ms = (time.perf_counter() - started) * 1000.0
            total_rows = int((delayed_row or {}).get("total_rows") or 0)
            delayed_rows = int((delayed_row or {}).get("delayed_rows") or 0)
            delayed_pct = (delayed_rows * 100.0 / total_rows) if total_rows else 0.0
            delay_labels = [str(col.get("display") or col.get("norm") or "") for col in delay_cols[:4]]
            context_rows = [
                {
                    "content": (
                        f"delay_percentage={delayed_pct:.2f}, delayed_rows={delayed_rows}, "
                        f"total_rows={total_rows}, delay_columns={','.join(delay_norms)}"
                    ),
                    "source_object_key": source_object_key,
                    "metadata": {
                        "title": "SQL delay percentage summary",
                        "source_org": "Uploaded CSV",
                        "source_object_key": source_object_key,
                    },
                }
            ]
            return {
                "route": "file_sql_generic_delay_percentage",
                "answer": "\n".join(
                    [
                        "Delay percentage computed from SQL on this uploaded file:",
                        f"- Delayed rows: {delayed_rows}",
                        f"- Total rows: {total_rows}",
                        f"- Percentage delayed: {delayed_pct:.2f}%",
                        (
                            f"- Delay columns used: {', '.join(delay_labels)}"
                            if delay_labels
                            else ""
                        ),
                    ]
                ).rstrip(),
                "context_rows": context_rows,
                "citations": build_citations(context_rows),
                "coverage": "high",
                "timings_ms": {"db_file_sql_ms": db_ms},
            }

    if most_delayed_departures_query:
        airport_col = _pick_airport_group_column(columns)
        dep_delay_col = _pick_departure_delay_column(columns)
        if airport_col is not None and dep_delay_col is not None:
            delay_threshold = _extract_delay_threshold_minutes(question)
            airport_norm = str(airport_col.get("norm") or "")
            airport_display = str(airport_col.get("display") or airport_norm or "airport")
            dep_delay_norm = str(dep_delay_col.get("norm") or "")
            dep_delay_display = str(dep_delay_col.get("display") or dep_delay_norm or "dep_delay")
            rows = await conn.fetch(
                f"""
                WITH file_rows AS (
                    SELECT metadata
                    FROM {relation}
                    WHERE source_bucket = $1
                      AND source_object_key = $2
                      AND chunk_index = 0
                ),
                parsed AS (
                    SELECT
                        NULLIF(
                            btrim(
                                COALESCE(
                                    (
                                        SELECT e.value
                                        FROM jsonb_each_text(metadata) e
                                        WHERE regexp_replace(lower(e.key), '[^a-z0-9]+', '', 'g') = $3
                                        LIMIT 1
                                    ),
                                    ''
                                )
                            ),
                            ''
                        ) AS airport_raw,
                        (
                            SELECT e.value
                            FROM jsonb_each_text(metadata) e
                            WHERE regexp_replace(lower(e.key), '[^a-z0-9]+', '', 'g') = $4
                            LIMIT 1
                        ) AS dep_delay_raw
                    FROM file_rows
                ),
                typed AS (
                    SELECT
                        airport_raw,
                        CASE
                            WHEN regexp_replace(COALESCE(dep_delay_raw, ''), '[^0-9\\.-]', '', 'g')
                                ~ '^-?[0-9]+(\\.[0-9]+)?$'
                            THEN regexp_replace(dep_delay_raw, '[^0-9\\.-]', '', 'g')::numeric
                            ELSE NULL
                        END AS dep_delay_num
                    FROM parsed
                )
                SELECT
                    COALESCE(airport_raw, 'unknown') AS airport,
                    count(*) FILTER (WHERE dep_delay_num > $5::numeric) AS delayed_departures,
                    count(*) AS total_departures
                FROM typed
                GROUP BY 1
                HAVING count(*) FILTER (WHERE dep_delay_num > $5::numeric) > 0
                ORDER BY delayed_departures DESC, total_departures DESC, airport ASC
                LIMIT 10
                """,
                USER_UPLOADS_SOURCE_BUCKET,
                source_object_key,
                airport_norm,
                dep_delay_norm,
                delay_threshold,
            )
            db_ms = (time.perf_counter() - started) * 1000.0
            if rows:
                table_rows: list[list[object]] = []
                context_rows: list[dict] = []
                for idx, row in enumerate(rows, start=1):
                    airport = str(row["airport"] or "unknown")
                    delayed = int(row["delayed_departures"] or 0)
                    total = int(row["total_departures"] or 0)
                    delayed_pct = (delayed * 100.0 / total) if total else 0.0
                    table_rows.append([airport, delayed, total, f"{delayed_pct:.2f}%"])
                    context_rows.append(
                        {
                            "content": (
                                f"{idx}. airport={airport}, delayed_departures={delayed}, "
                                f"total_departures={total}, delayed_pct={delayed_pct:.2f}%"
                            ),
                            "source_object_key": source_object_key,
                            "metadata": {
                                "title": f"airport-delay-{idx}",
                                "source_org": "Uploaded CSV",
                                "source_object_key": source_object_key,
                            },
                        }
                    )
                md_table = _build_markdown_table(
                    [airport_display, "Delayed Departures", "Total Departures", "Delayed %"],
                    table_rows,
                )
                top_airport = str(rows[0]["airport"] or "unknown")
                top_count = int(rows[0]["delayed_departures"] or 0)
                answer_lines = [
                    f"Airport with most delayed departures: {top_airport} ({top_count} delayed departures).",
                    "",
                    "Top airports by delayed departures (SQL):",
                    "",
                    md_table,
                    "",
                    f"- Delay column used: {dep_delay_display}",
                    f"- Delay threshold used: > {delay_threshold} minutes",
                ]
                return {
                    "route": "file_sql_generic_most_delayed_departures",
                    "answer": "\n".join(answer_lines).rstrip(),
                    "context_rows": context_rows,
                    "citations": build_citations(context_rows),
                    "coverage": "high",
                    "timings_ms": {"db_file_sql_ms": db_ms},
                }

            return {
                "route": "file_sql_generic_most_delayed_departures",
                "answer": (
                    "No delayed departures were found in this uploaded file "
                    f"using column `{dep_delay_display}` above {delay_threshold} minutes."
                ),
                "context_rows": [
                    {
                        "content": (
                            f"no delayed departures found for dep delay column {dep_delay_display}"
                        ),
                        "source_object_key": source_object_key,
                        "metadata": {
                            "title": "SQL delayed departure summary",
                            "source_org": "Uploaded CSV",
                            "source_object_key": source_object_key,
                        },
                    }
                ],
                "citations": [
                    {
                        "index": 1,
                        "title": "SQL delayed departure summary",
                        "source_file": source_object_key,
                        "source_org": "Uploaded CSV",
                        "last_updated_at": None,
                        "row_number": None,
                    }
                ],
                "coverage": "high",
                "timings_ms": {"db_file_sql_ms": db_ms},
            }

    if most_delayed_carrier_query:
        carrier_col = _pick_carrier_group_column(columns)
        dep_delay_col = _pick_departure_delay_column(columns)
        if carrier_col is not None and dep_delay_col is not None:
            delay_threshold = _extract_delay_threshold_minutes(question)
            carrier_norm = str(carrier_col.get("norm") or "")
            carrier_display = str(carrier_col.get("display") or carrier_norm or "carrier")
            dep_delay_norm = str(dep_delay_col.get("norm") or "")
            dep_delay_display = str(dep_delay_col.get("display") or dep_delay_norm or "dep_delay")
            rows = await conn.fetch(
                f"""
                WITH file_rows AS (
                    SELECT metadata
                    FROM {relation}
                    WHERE source_bucket = $1
                      AND source_object_key = $2
                      AND chunk_index = 0
                ),
                parsed AS (
                    SELECT
                        NULLIF(
                            btrim(
                                COALESCE(
                                    (
                                        SELECT e.value
                                        FROM jsonb_each_text(metadata) e
                                        WHERE regexp_replace(lower(e.key), '[^a-z0-9]+', '', 'g') = $3
                                        LIMIT 1
                                    ),
                                    ''
                                )
                            ),
                            ''
                        ) AS carrier_raw,
                        (
                            SELECT e.value
                            FROM jsonb_each_text(metadata) e
                            WHERE regexp_replace(lower(e.key), '[^a-z0-9]+', '', 'g') = $4
                            LIMIT 1
                        ) AS dep_delay_raw
                    FROM file_rows
                ),
                typed AS (
                    SELECT
                        carrier_raw,
                        CASE
                            WHEN regexp_replace(COALESCE(dep_delay_raw, ''), '[^0-9\\.-]', '', 'g')
                                ~ '^-?[0-9]+(\\.[0-9]+)?$'
                            THEN regexp_replace(dep_delay_raw, '[^0-9\\.-]', '', 'g')::numeric
                            ELSE NULL
                        END AS dep_delay_num
                    FROM parsed
                )
                SELECT
                    COALESCE(carrier_raw, 'unknown') AS carrier,
                    count(*) FILTER (WHERE dep_delay_num > $5::numeric) AS delayed_flights,
                    count(*) AS total_flights
                FROM typed
                GROUP BY 1
                HAVING count(*) FILTER (WHERE dep_delay_num > $5::numeric) > 0
                ORDER BY delayed_flights DESC, total_flights DESC, carrier ASC
                LIMIT 10
                """,
                USER_UPLOADS_SOURCE_BUCKET,
                source_object_key,
                carrier_norm,
                dep_delay_norm,
                delay_threshold,
            )
            db_ms = (time.perf_counter() - started) * 1000.0
            if rows:
                table_rows: list[list[object]] = []
                context_rows: list[dict] = []
                for idx, row in enumerate(rows, start=1):
                    carrier = str(row["carrier"] or "unknown")
                    delayed = int(row["delayed_flights"] or 0)
                    total = int(row["total_flights"] or 0)
                    delayed_pct = (delayed * 100.0 / total) if total else 0.0
                    table_rows.append([carrier, delayed, total, f"{delayed_pct:.2f}%"])
                    context_rows.append(
                        {
                            "content": (
                                f"{idx}. carrier={carrier}, delayed_flights={delayed}, "
                                f"total_flights={total}, delayed_pct={delayed_pct:.2f}%"
                            ),
                            "source_object_key": source_object_key,
                            "metadata": {
                                "title": f"carrier-delay-{idx}",
                                "source_org": "Uploaded CSV",
                                "source_object_key": source_object_key,
                            },
                        }
                    )
                md_table = _build_markdown_table(
                    [carrier_display, "Delayed Flights", "Total Flights", "Delayed %"],
                    table_rows,
                )
                top_carrier = str(rows[0]["carrier"] or "unknown")
                top_count = int(rows[0]["delayed_flights"] or 0)
                answer_lines = [
                    f"Airline with most delayed flights: {top_carrier} ({top_count} delayed flights).",
                    "",
                    "Top airlines by delayed flights (SQL):",
                    "",
                    md_table,
                    "",
                    f"- Delay column used: {dep_delay_display}",
                    f"- Delay threshold used: > {delay_threshold} minutes",
                ]
                return {
                    "route": "file_sql_generic_most_delayed_carrier",
                    "answer": "\n".join(answer_lines).rstrip(),
                    "context_rows": context_rows,
                    "citations": build_citations(context_rows),
                    "coverage": "high",
                    "timings_ms": {"db_file_sql_ms": db_ms},
                }

            return {
                "route": "file_sql_generic_most_delayed_carrier",
                "answer": (
                    "No delayed flights were found in this uploaded file "
                    f"using column `{dep_delay_display}` above {delay_threshold} minutes."
                ),
                "context_rows": [
                    {
                        "content": (
                            f"no delayed flights found for dep delay column {dep_delay_display}"
                        ),
                        "source_object_key": source_object_key,
                        "metadata": {
                            "title": "SQL delayed carrier summary",
                            "source_org": "Uploaded CSV",
                            "source_object_key": source_object_key,
                        },
                    }
                ],
                "citations": [
                    {
                        "index": 1,
                        "title": "SQL delayed carrier summary",
                        "source_file": source_object_key,
                        "source_org": "Uploaded CSV",
                        "last_updated_at": None,
                        "row_number": None,
                    }
                ],
                "coverage": "high",
                "timings_ms": {"db_file_sql_ms": db_ms},
            }

    strongest_correlation_query = (
        ("strongest correlation" in q or "most correlated" in q)
        and ("rainfall" in q or "rain" in q)
    )
    if strongest_correlation_query:
        target_col = _pick_schema_column("rainfall", columns, require_numeric=True)
        if target_col is None:
            target_col = _pick_schema_column(question, columns, require_numeric=True)
        if target_col is not None:
            target_norm = str(target_col.get("norm") or "")
            target_display = str(target_col.get("display") or target_norm or "target")
            numeric_cols = [
                col
                for col in columns
                if float(col.get("numeric_ratio") or 0.0) >= 0.5
                and str(col.get("norm") or "") != target_norm
            ][:20]

            corr_rows: list[tuple[str, str, int, Decimal]] = []
            for cand in numeric_cols:
                cand_norm = str(cand.get("norm") or "")
                cand_display = str(cand.get("display") or cand_norm)
                row = await conn.fetchrow(
                    f"""
                    WITH file_rows AS (
                        SELECT metadata
                        FROM {relation}
                        WHERE source_bucket = $1
                          AND source_object_key = $2
                          AND chunk_index = 0
                    ),
                    parsed AS (
                        SELECT
                            (
                                SELECT e.value
                                FROM jsonb_each_text(metadata) e
                                WHERE regexp_replace(lower(e.key), '[^a-z0-9]+', '', 'g') = $3
                                LIMIT 1
                            ) AS target_raw,
                            (
                                SELECT e.value
                                FROM jsonb_each_text(metadata) e
                                WHERE regexp_replace(lower(e.key), '[^a-z0-9]+', '', 'g') = $4
                                LIMIT 1
                            ) AS cand_raw
                        FROM file_rows
                    ),
                    typed AS (
                        SELECT
                            CASE
                                WHEN regexp_replace(COALESCE(target_raw, ''), '[^0-9\\.-]', '', 'g')
                                    ~ '^-?[0-9]+(\\.[0-9]+)?$'
                                THEN regexp_replace(target_raw, '[^0-9\\.-]', '', 'g')::numeric
                                ELSE NULL
                            END AS target_num,
                            CASE
                                WHEN regexp_replace(COALESCE(cand_raw, ''), '[^0-9\\.-]', '', 'g')
                                    ~ '^-?[0-9]+(\\.[0-9]+)?$'
                                THEN regexp_replace(cand_raw, '[^0-9\\.-]', '', 'g')::numeric
                                ELSE NULL
                            END AS cand_num
                        FROM parsed
                    )
                    SELECT
                        count(*) FILTER (WHERE target_num IS NOT NULL AND cand_num IS NOT NULL) AS pair_rows,
                        corr(target_num::double precision, cand_num::double precision) AS corr_value
                    FROM typed
                    """,
                    USER_UPLOADS_SOURCE_BUCKET,
                    source_object_key,
                    target_norm,
                    cand_norm,
                )
                pair_rows = int((row or {}).get("pair_rows") or 0)
                corr_value = (row or {}).get("corr_value")
                if pair_rows < 5 or corr_value is None:
                    continue
                corr_rows.append(
                    (
                        target_display,
                        cand_display,
                        pair_rows,
                        Decimal(str(corr_value)),
                    )
                )

            db_ms = (time.perf_counter() - started) * 1000.0
            if corr_rows:
                corr_rows.sort(key=lambda item: abs(item[3]), reverse=True)
                top_rows = corr_rows[:5]
                lines = []
                context_rows: list[dict] = []
                for idx, (_, cand_display, pair_rows, corr_value) in enumerate(top_rows, start=1):
                    strength = "positive" if corr_value > 0 else "negative"
                    lines.append(
                        f"{idx}. {cand_display}: corr={corr_value:.4f} ({strength}), paired_rows={pair_rows}"
                    )
                    context_rows.append(
                        {
                            "content": lines[-1],
                            "source_object_key": source_object_key,
                            "metadata": {
                                "title": f"correlation-{idx}",
                                "source_org": "Uploaded CSV",
                                "source_object_key": source_object_key,
                            },
                        }
                    )
                return {
                    "route": "file_sql_generic_strongest_correlation",
                    "answer": (
                        f"Strongest correlations with {target_display} (SQL):\n"
                        + "\n".join(lines)
                    ),
                    "context_rows": context_rows,
                    "citations": build_citations(context_rows),
                    "coverage": "high",
                    "timings_ms": {"db_file_sql_ms": db_ms},
                }

    is_listing_query = (
        _is_file_list_query(question)
        or q.startswith("show ")
        or q.startswith("find ")
        or q.startswith("list ")
    )
    if generic_filter and is_listing_query:
        condition_col = _pick_schema_column(
            str(generic_filter.get("column_phrase") or ""),
            columns,
            require_numeric=bool(generic_filter.get("is_numeric")),
        )
        if condition_col is None:
            condition_col = _pick_schema_column(
                str(generic_filter.get("column_phrase") or ""),
                columns,
                require_numeric=False,
            )
        if condition_col is not None:
            condition_norm = str(condition_col.get("norm") or "")
            condition_display = str(condition_col.get("display") or condition_norm or "column")
            operator = str(generic_filter.get("operator") or "=")
            if operator in {"<", "<=", ">", ">=", "="}:
                limit_rows = _extract_top_n(question, default_value=max(top_k, 20))
                rhs_raw_value = str(generic_filter.get("raw_value") or "")
                rhs_column: dict | None = None
                if (
                    not generic_filter.get("is_numeric")
                    and _looks_like_column_reference(rhs_raw_value)
                ):
                    rhs_require_numeric = operator != "="
                    rhs_column = _pick_schema_column(
                        rhs_raw_value,
                        columns,
                        require_numeric=rhs_require_numeric,
                    )
                    if rhs_column is None and operator == "=":
                        rhs_column = _pick_schema_column(
                            rhs_raw_value,
                            columns,
                            require_numeric=False,
                        )

                if rhs_column is not None:
                    rhs_norm = str(rhs_column.get("norm") or "")
                    rhs_display = str(rhs_column.get("display") or rhs_norm or "column")
                    if rhs_norm:
                        rows = await conn.fetch(
                            f"""
                            WITH file_rows AS (
                                SELECT row_number, metadata
                                FROM {relation}
                                WHERE source_bucket = $1
                                  AND source_object_key = $2
                                  AND chunk_index = 0
                            ),
                            parsed AS (
                                SELECT
                                    row_number,
                                    metadata,
                                    (
                                        SELECT e.value
                                        FROM jsonb_each_text(metadata) e
                                        WHERE regexp_replace(lower(e.key), '[^a-z0-9]+', '', 'g') = $3
                                        LIMIT 1
                                    ) AS lhs_raw,
                                    (
                                        SELECT e.value
                                        FROM jsonb_each_text(metadata) e
                                        WHERE regexp_replace(lower(e.key), '[^a-z0-9]+', '', 'g') = $4
                                        LIMIT 1
                                    ) AS rhs_raw
                                FROM file_rows
                            ),
                            typed AS (
                                SELECT
                                    row_number,
                                    metadata,
                                    lhs_raw,
                                    rhs_raw,
                                    CASE
                                        WHEN regexp_replace(COALESCE(lhs_raw, ''), '[^0-9\\.-]', '', 'g')
                                            ~ '^-?[0-9]+(\\.[0-9]+)?$'
                                        THEN regexp_replace(lhs_raw, '[^0-9\\.-]', '', 'g')::numeric
                                        ELSE NULL
                                    END AS lhs_num,
                                    CASE
                                        WHEN regexp_replace(COALESCE(rhs_raw, ''), '[^0-9\\.-]', '', 'g')
                                            ~ '^-?[0-9]+(\\.[0-9]+)?$'
                                        THEN regexp_replace(rhs_raw, '[^0-9\\.-]', '', 'g')::numeric
                                        ELSE NULL
                                    END AS rhs_num
                                FROM parsed
                            )
                            SELECT row_number, metadata, lhs_raw, rhs_raw
                            FROM typed
                            WHERE lhs_num IS NOT NULL
                              AND rhs_num IS NOT NULL
                              AND lhs_num {operator} rhs_num
                            ORDER BY row_number ASC NULLS LAST
                            LIMIT {int(limit_rows)}
                            """,
                            USER_UPLOADS_SOURCE_BUCKET,
                            source_object_key,
                            condition_norm,
                            rhs_norm,
                        )
                        db_ms = (time.perf_counter() - started) * 1000.0
                        if rows:
                            lines = []
                            context_rows: list[dict] = []
                            for idx, row in enumerate(rows[:30], start=1):
                                row_number = row.get("row_number")
                                row_label = f"row-{row_number}" if row_number is not None else f"row-{idx}"
                                lhs_value = row.get("lhs_raw")
                                rhs_value = row.get("rhs_raw")
                                lines.append(
                                    f"{idx}. {row_label}: {condition_display}={lhs_value}, {rhs_display}={rhs_value}"
                                )
                                row_meta = dict(row.get("metadata") or {})
                                context_rows.append(
                                    {
                                        "content": lines[-1],
                                        "source_object_key": source_object_key,
                                        "metadata": {
                                            **row_meta,
                                            "title": row_meta.get("title") or row_meta.get("project_name_en") or row_label,
                                            "source_org": row_meta.get("source_org") or "Uploaded CSV",
                                            "source_object_key": source_object_key,
                                            "row_number": row_number,
                                        },
                                    }
                                )
                            table_cols = _choose_table_columns(question, columns, max_cols=8)
                            md_table = _build_markdown_table_from_metadata(
                                rows,
                                table_cols,
                                max_rows=min(10, int(limit_rows)),
                            )
                            answer_lines = [
                                f"Showing {len(rows)} rows where {condition_display} {operator} {rhs_display} (SQL):"
                            ]
                            if md_table:
                                answer_lines.extend(["", md_table])
                            else:
                                answer_lines.extend(lines[:10])
                            return {
                                "route": "file_sql_generic_filter_list",
                                "answer": "\n".join(answer_lines),
                                "context_rows": context_rows,
                                "citations": build_citations(context_rows),
                                "coverage": "high",
                                "timings_ms": {"db_file_sql_ms": db_ms},
                            }

                        return {
                            "route": "file_sql_generic_filter_list",
                            "answer": (
                                f"No records match {condition_display} {operator} "
                                f"{rhs_display} in this uploaded file."
                            ),
                            "context_rows": [
                                {
                                    "content": (
                                        f"No rows matched {condition_display} {operator} {rhs_display}"
                                    ),
                                    "source_object_key": source_object_key,
                                    "metadata": {
                                        "title": "SQL filter summary",
                                        "source_org": "Uploaded CSV",
                                        "source_object_key": source_object_key,
                                    },
                                }
                            ],
                            "citations": [
                                {
                                    "index": 1,
                                    "title": "SQL filter summary",
                                    "source_file": source_object_key,
                                    "source_org": "Uploaded CSV",
                                    "last_updated_at": None,
                                    "row_number": None,
                                }
                            ],
                            "coverage": "high",
                            "timings_ms": {"db_file_sql_ms": db_ms},
                        }

                if generic_filter.get("is_numeric"):
                    rows = await conn.fetch(
                        f"""
                        WITH file_rows AS (
                            SELECT row_number, metadata
                            FROM {relation}
                            WHERE source_bucket = $1
                              AND source_object_key = $2
                              AND chunk_index = 0
                        ),
                        parsed AS (
                            SELECT
                                row_number,
                                metadata,
                                (
                                    SELECT e.value
                                    FROM jsonb_each_text(metadata) e
                                    WHERE regexp_replace(lower(e.key), '[^a-z0-9]+', '', 'g') = $3
                                    LIMIT 1
                                ) AS condition_raw
                            FROM file_rows
                        ),
                        typed AS (
                            SELECT
                                row_number,
                                metadata,
                                condition_raw,
                                CASE
                                    WHEN regexp_replace(COALESCE(condition_raw, ''), '[^0-9\\.-]', '', 'g')
                                        ~ '^-?[0-9]+(\\.[0-9]+)?$'
                                    THEN regexp_replace(condition_raw, '[^0-9\\.-]', '', 'g')::numeric
                                    ELSE NULL
                                END AS condition_num
                            FROM parsed
                        )
                        SELECT row_number, metadata, condition_raw, condition_num
                        FROM typed
                        WHERE condition_num IS NOT NULL
                          AND condition_num {operator} $4::numeric
                        ORDER BY row_number ASC NULLS LAST
                        LIMIT {int(limit_rows)}
                        """,
                        USER_UPLOADS_SOURCE_BUCKET,
                        source_object_key,
                        condition_norm,
                        generic_filter["numeric_value"],
                    )
                else:
                    if operator != "=":
                        rows = []
                    else:
                        rows = await conn.fetch(
                            f"""
                            WITH file_rows AS (
                                SELECT row_number, metadata
                                FROM {relation}
                                WHERE source_bucket = $1
                                  AND source_object_key = $2
                                  AND chunk_index = 0
                            ),
                            parsed AS (
                                SELECT
                                    row_number,
                                    metadata,
                                    (
                                        SELECT e.value
                                        FROM jsonb_each_text(metadata) e
                                        WHERE regexp_replace(lower(e.key), '[^a-z0-9]+', '', 'g') = $3
                                        LIMIT 1
                                    ) AS condition_raw
                                FROM file_rows
                            )
                            SELECT row_number, metadata, condition_raw
                            FROM parsed
                            WHERE lower(COALESCE(condition_raw, '')) = lower($4::text)
                            ORDER BY row_number ASC NULLS LAST
                            LIMIT {int(limit_rows)}
                            """,
                            USER_UPLOADS_SOURCE_BUCKET,
                            source_object_key,
                            condition_norm,
                            str(generic_filter.get("raw_value") or ""),
                        )

                db_ms = (time.perf_counter() - started) * 1000.0
                if rows:
                    lines = []
                    context_rows: list[dict] = []
                    for idx, row in enumerate(rows[:30], start=1):
                        row_number = row.get("row_number")
                        row_label = f"row-{row_number}" if row_number is not None else f"row-{idx}"
                        raw_value = row.get("condition_raw")
                        lines.append(f"{idx}. {row_label}: {condition_display}={raw_value}")
                        row_meta = dict(row.get("metadata") or {})
                        context_rows.append(
                            {
                                "content": lines[-1],
                                "source_object_key": source_object_key,
                                "metadata": {
                                    **row_meta,
                                    "title": row_meta.get("title") or row_meta.get("project_name_en") or row_label,
                                    "source_org": row_meta.get("source_org") or "Uploaded CSV",
                                    "source_object_key": source_object_key,
                                    "row_number": row_number,
                                },
                            }
                        )
                    table_cols = _choose_table_columns(question, columns, max_cols=8)
                    md_table = _build_markdown_table_from_metadata(rows, table_cols, max_rows=min(10, int(limit_rows)))
                    answer_lines = [
                        f"Showing {len(rows)} rows where {condition_display} {operator} {generic_filter.get('raw_value')} (SQL):"
                    ]
                    if md_table:
                        answer_lines.extend(["", md_table])
                    else:
                        answer_lines.extend(lines[:10])
                    return {
                        "route": "file_sql_generic_filter_list",
                        "answer": "\n".join(answer_lines),
                        "context_rows": context_rows,
                        "citations": build_citations(context_rows),
                        "coverage": "high",
                        "timings_ms": {"db_file_sql_ms": db_ms},
                    }

                return {
                    "route": "file_sql_generic_filter_list",
                    "answer": (
                        f"No records match {condition_display} {operator} "
                        f"{generic_filter.get('raw_value')} in this uploaded file."
                    ),
                    "context_rows": [
                        {
                            "content": (
                                f"No rows matched {condition_display} {operator} "
                                f"{generic_filter.get('raw_value')}"
                            ),
                            "source_object_key": source_object_key,
                            "metadata": {
                                "title": "SQL filter summary",
                                "source_org": "Uploaded CSV",
                                "source_object_key": source_object_key,
                            },
                        }
                    ],
                    "citations": [
                        {
                            "index": 1,
                            "title": "SQL filter summary",
                            "source_file": source_object_key,
                            "source_org": "Uploaded CSV",
                            "last_updated_at": None,
                            "row_number": None,
                        }
                    ],
                    "coverage": "high",
                    "timings_ms": {"db_file_sql_ms": db_ms},
                }

    if operation == "count" and not group_phrase:
        if filter_spec:
            row_count = await conn.fetchval(
                base_cte + "SELECT count(*) FROM typed WHERE filter_num = 0",
                USER_UPLOADS_SOURCE_BUCKET,
                source_object_key,
                metric_norm,
                group_norm,
                filter_norm,
            )
        else:
            row_count = await conn.fetchval(
                f"""
                SELECT count(*)
                FROM {relation}
                WHERE source_bucket = $1
                  AND source_object_key = $2
                  AND chunk_index = 0
                """,
                USER_UPLOADS_SOURCE_BUCKET,
                source_object_key,
            )
        db_ms = (time.perf_counter() - started) * 1000.0
        context_rows = [
            {
                "content": f"row_count={int(row_count or 0)}",
                "source_object_key": source_object_key,
                "metadata": {
                    "title": "SQL row count",
                    "source_org": "Uploaded CSV",
                    "source_object_key": source_object_key,
                },
            }
        ]
        return {
            "route": "file_sql_generic_count_rows",
            "answer": (
                f"Count computed from SQL on this uploaded file:\n"
                f"- Matching rows: {int(row_count or 0)}{filter_note}"
            ),
            "context_rows": context_rows,
            "citations": build_citations(context_rows),
            "coverage": "high",
            "timings_ms": {"db_file_sql_ms": db_ms},
        }

    if group_phrase and group_col is not None:
        if operation == "count" or operation is None:
            rows = await conn.fetch(
                base_cte
                + f"""
                SELECT
                    COALESCE(group_value, 'unknown') AS group_key,
                    count(*) AS row_count
                FROM typed
                {where_clause}
                GROUP BY 1
                ORDER BY row_count DESC, group_key ASC
                LIMIT 100
                """,
                USER_UPLOADS_SOURCE_BUCKET,
                source_object_key,
                metric_norm,
                group_norm,
                filter_norm,
            )
            db_ms = (time.perf_counter() - started) * 1000.0
            if not rows:
                return None
            lines = []
            context_rows: list[dict] = []
            table_rows: list[list[object]] = []
            for idx, row in enumerate(rows[:30], start=1):
                key = str(row["group_key"] or "unknown")
                cnt = int(row["row_count"] or 0)
                lines.append(f"{idx}. {key}: {cnt} rows")
                table_rows.append([key, cnt])
                context_rows.append(
                    {
                        "content": lines[-1],
                        "source_object_key": source_object_key,
                        "metadata": {
                            "title": f"{group_display}: {key}",
                            "source_org": "Uploaded CSV",
                            "source_object_key": source_object_key,
                        },
                    }
                )
            md_table = _build_markdown_table([group_display, "Rows"], table_rows[:20])
            answer_lines = [f"Count grouped by {group_display} (SQL):"]
            if md_table:
                answer_lines.extend(["", md_table])
            else:
                answer_lines.extend(lines)
            if filter_note:
                answer_lines.append(filter_note.strip())
            return {
                "route": "file_sql_generic_group_count",
                "answer": "\n".join(answer_lines),
                "context_rows": context_rows,
                "citations": build_citations(context_rows),
                "coverage": "high",
                "timings_ms": {"db_file_sql_ms": db_ms},
            }

        if metric_col is not None:
            agg_sql_map = {
                "avg": "avg(metric_num)",
                "sum": "sum(metric_num)",
                "min": "min(metric_num)",
                "max": "max(metric_num)",
                "median": "percentile_cont(0.5) WITHIN GROUP (ORDER BY metric_num)",
                "stddev": "stddev_samp(metric_num)",
            }
            agg_expr = agg_sql_map.get(operation or "avg", "avg(metric_num)")
            rows = await conn.fetch(
                base_cte
                + f"""
                SELECT
                    COALESCE(group_value, 'unknown') AS group_key,
                    count(*) FILTER (WHERE metric_num IS NOT NULL) AS metric_rows,
                    {agg_expr} AS metric_value
                FROM typed
                {where_clause}
                GROUP BY 1
                ORDER BY metric_value DESC NULLS LAST, group_key ASC
                LIMIT 100
                """,
                USER_UPLOADS_SOURCE_BUCKET,
                source_object_key,
                metric_norm,
                group_norm,
                filter_norm,
            )
            db_ms = (time.perf_counter() - started) * 1000.0
            if not rows:
                return None
            lines = []
            context_rows: list[dict] = []
            table_rows: list[list[object]] = []
            for idx, row in enumerate(rows[:30], start=1):
                key = str(row["group_key"] or "unknown")
                metric_rows = int(row["metric_rows"] or 0)
                metric_value = Decimal(str(row["metric_value"])) if row["metric_value"] is not None else None
                lines.append(
                    f"{idx}. {key}: value={metric_value if metric_value is not None else 'N/A'} ({metric_rows} rows)"
                )
                table_rows.append([key, metric_value if metric_value is not None else "N/A", metric_rows])
                context_rows.append(
                    {
                        "content": lines[-1],
                        "source_object_key": source_object_key,
                        "metadata": {
                            "title": f"{group_display}: {key}",
                            "source_org": "Uploaded CSV",
                            "source_object_key": source_object_key,
                        },
                    }
                )
            md_table = _build_markdown_table(
                [group_display, f"{(operation or 'avg').upper()}({metric_display})", "Rows"],
                table_rows[:20],
            )
            answer_lines = [f"{(operation or 'avg').upper()} of {metric_display} grouped by {group_display} (SQL):"]
            if md_table:
                answer_lines.extend(["", md_table])
            else:
                answer_lines.extend(lines)
            if filter_note:
                answer_lines.append(filter_note.strip())
            return {
                "route": "file_sql_generic_group_metric",
                "answer": "\n".join(answer_lines),
                "context_rows": context_rows,
                "citations": build_citations(context_rows),
                "coverage": "high",
                "timings_ms": {"db_file_sql_ms": db_ms},
            }

    if _is_generic_top_query(question) and metric_col is not None:
        descending = not ("cheapest" in q or "lowest" in q or "smallest" in q)
        limit_rows = _extract_top_n(question, default_value=max(top_k, 10))
        label_col = _pick_schema_column(question, columns, require_numeric=False)
        if (
            label_col is None
            or str(label_col.get("norm") or "") == metric_norm
            or float(label_col.get("numeric_ratio") or 0.0) >= 0.5
        ):
            preferred_label_tokens = ("id", "name", "title", "label", "product", "region", "category")
            non_numeric_columns = [
                col for col in columns if float(col.get("numeric_ratio") or 0.0) < 0.5
            ]
            label_col = next(
                (
                    col
                    for col in non_numeric_columns
                    if any(token in str(col.get("norm") or "") for token in preferred_label_tokens)
                ),
                non_numeric_columns[0] if non_numeric_columns else label_col,
            )
        label_norm = str((label_col or {}).get("norm") or "")
        rows = await conn.fetch(
            base_cte
            + f"""
            SELECT
                COALESCE(group_value, 'row') AS label_value,
                metric_num,
                metadata
            FROM typed
            WHERE metric_num IS NOT NULL
              {"AND filter_num = 0" if filter_spec else ""}
            ORDER BY metric_num {'DESC' if descending else 'ASC'} NULLS LAST
            LIMIT {int(limit_rows)}
            """,
            USER_UPLOADS_SOURCE_BUCKET,
            source_object_key,
            metric_norm,
            label_norm,
            filter_norm,
        )
        db_ms = (time.perf_counter() - started) * 1000.0
        if not rows:
            return None
        lines = []
        context_rows: list[dict] = []
        for idx, row in enumerate(rows[:30], start=1):
            label_value = str(row["label_value"] or f"row-{idx}")
            metric_value = Decimal(str(row["metric_num"])) if row["metric_num"] is not None else None
            lines.append(f"{idx}. {label_value}: {metric_value if metric_value is not None else 'N/A'}")
            context_rows.append(
                {
                    "content": lines[-1],
                    "source_object_key": source_object_key,
                    "metadata": {
                        "title": f"rank-{idx}",
                        "source_org": "Uploaded CSV",
                        "source_object_key": source_object_key,
                    },
                    }
                )
        table_cols = _choose_table_columns(question, columns, max_cols=8)
        md_table = _build_markdown_table_from_metadata(rows, table_cols, max_rows=min(10, int(limit_rows)))
        answer_lines = [f"Top {len(rows)} rows by {metric_display} (SQL):"]
        if md_table:
            answer_lines.extend(["", md_table])
        else:
            answer_lines.extend(lines[:10])
        if filter_note:
            answer_lines.append(filter_note.strip())
        return {
            "route": "file_sql_generic_top_n",
            "answer": "\n".join(answer_lines),
            "context_rows": context_rows,
            "citations": build_citations(context_rows),
            "coverage": "high",
            "timings_ms": {"db_file_sql_ms": db_ms},
        }

    if metric_col is not None and operation is not None:
        agg_sql_map = {
            "avg": "avg(metric_num)",
            "sum": "sum(metric_num)",
            "min": "min(metric_num)",
            "max": "max(metric_num)",
            "median": "percentile_cont(0.5) WITHIN GROUP (ORDER BY metric_num)",
            "stddev": "stddev_samp(metric_num)",
        }
        agg_expr = agg_sql_map.get(operation)
        if agg_expr:
            row = await conn.fetchrow(
                base_cte
                + f"""
                SELECT
                    count(*) FILTER (WHERE metric_num IS NOT NULL) AS metric_rows,
                    {agg_expr} AS metric_value
                FROM typed
                {where_clause}
                """,
                USER_UPLOADS_SOURCE_BUCKET,
                source_object_key,
                metric_norm,
                "",
                filter_norm,
            )
            db_ms = (time.perf_counter() - started) * 1000.0
            metric_rows = int((row or {}).get("metric_rows") or 0)
            metric_value = (
                Decimal(str((row or {}).get("metric_value")))
                if (row or {}).get("metric_value") is not None
                else None
            )
            context_rows = [
                {
                    "content": f"{operation}({metric_display})={metric_value}, rows={metric_rows}",
                    "source_object_key": source_object_key,
                    "metadata": {
                        "title": f"SQL {operation} summary",
                        "source_org": "Uploaded CSV",
                        "source_object_key": source_object_key,
                    },
                }
            ]
            return {
                "route": "file_sql_generic_metric_agg",
                "answer": "\n".join(
                    [
                        f"{operation.upper()} computed from SQL on this uploaded file ({metric_display}):",
                        f"- Rows with numeric values: {metric_rows}",
                        f"- {operation.upper()} value: {metric_value if metric_value is not None else 'N/A'}",
                        f"- Filter: {filter_display} = 0 (non-rainy rows)" if filter_spec else "",
                    ]
                ).rstrip(),
                "context_rows": context_rows,
                "citations": build_citations(context_rows),
                "coverage": "high",
                "timings_ms": {"db_file_sql_ms": db_ms},
            }

    return None


async def _resolve_file_query_relation(
    conn: asyncpg.Connection, source_object_key: str
) -> tuple[str | None, int]:
    embedded_rows = await conn.fetchval(
        """
        SELECT count(*)
        FROM rag_documents
        WHERE source_bucket = $1
          AND source_object_key = $2
          AND chunk_index = 0
        """,
        USER_UPLOADS_SOURCE_BUCKET,
        source_object_key,
    )
    if int(embedded_rows or 0) > 0:
        return "rag_documents", int(embedded_rows)

    staged_rows = await conn.fetchval(
        """
        SELECT count(*)
        FROM rag_documents_raw
        WHERE source_bucket = $1
          AND source_object_key = $2
          AND chunk_index = 0
        """,
        USER_UPLOADS_SOURCE_BUCKET,
        source_object_key,
    )
    if int(staged_rows or 0) > 0:
        return "rag_documents_raw", int(staged_rows)

    return None, 0


def _file_rows_cte_sql(relation: str) -> str:
    if relation not in {"rag_documents", "rag_documents_raw"}:
        raise ValueError("invalid relation")
    return f"""
        WITH file_rows AS (
            SELECT metadata, content
            FROM {relation}
            WHERE source_bucket = $1
              AND source_object_key = $2
              AND chunk_index = 0
        ),
        normalized AS (
            SELECT
                NULLIF(
                    btrim(
                        COALESCE(
                            metadata->>'transaction_id',
                            metadata->>'TRANSACTION_ID',
                            metadata->>'procedure_id',
                            metadata->>'PROCEDURE_ID',
                            metadata->>'transaction id',
                            ''
                        )
                    ),
                    ''
                ) AS transaction_id,
                lower(
                    NULLIF(
                        btrim(
                            COALESCE(
                                metadata->>'property_type',
                                metadata->>'PROPERTY_TYPE',
                                metadata->>'property_type_en',
                                metadata->>'PROPERTY_TYPE_EN',
                                metadata->>'prop_type_en',
                                metadata->>'property type',
                                (
                                    SELECT e.value
                                    FROM jsonb_each_text(metadata) AS e(key, value)
                                    WHERE lower(
                                        replace(replace(replace(e.key, ' ', '_'), '-', '_'), '__', '_')
                                    ) IN ('property_type', 'property_type_en', 'prop_type_en')
                                    LIMIT 1
                                ),
                                ''
                            )
                        ),
                        ''
                    )
                ) AS property_type,
                lower(COALESCE(content, '')) || ' ' || lower(COALESCE(metadata::text, '')) AS row_text,
                NULLIF(
                    btrim(
                        COALESCE(
                            metadata->>'area_name',
                            metadata->>'area_name_en',
                            metadata->>'AREA_NAME_EN',
                            metadata->>'area_en',
                            metadata->>'area',
                            ''
                        )
                    ),
                    ''
                ) AS area_name,
                NULLIF(
                    btrim(
                        COALESCE(
                            metadata->>'usage',
                            metadata->>'USAGE',
                            metadata->>'usage_en',
                            metadata->>'property_usage',
                            ''
                        )
                    ),
                    ''
                ) AS usage,
                NULLIF(
                    btrim(
                        COALESCE(
                            metadata->>'transaction_date',
                            metadata->>'TRANSACTION_DATE',
                            metadata->>'instance_date',
                            metadata->>'date',
                            ''
                        )
                    ),
                    ''
                ) AS transaction_date,
                regexp_replace(
                    COALESCE(
                        NULLIF(metadata->>'rooms', ''),
                        NULLIF(metadata->>'ROOMS', ''),
                        NULLIF(metadata->>'room', ''),
                        NULLIF(metadata->>'bedrooms', ''),
                        NULLIF(metadata->>'BEDROOMS', ''),
                        ''
                    ),
                    '[^0-9\\.-]',
                    '',
                    'g'
                ) AS rooms_clean,
                regexp_replace(
                    COALESCE(
                        NULLIF(metadata->>'bathrooms', ''),
                        NULLIF(metadata->>'BATHROOMS', ''),
                        NULLIF(metadata->>'bathroom', ''),
                        ''
                    ),
                    '[^0-9\\.-]',
                    '',
                    'g'
                ) AS bathrooms_clean,
                regexp_replace(
                    COALESCE(
                        NULLIF(metadata->>'parking', ''),
                        NULLIF(metadata->>'PARKING', ''),
                        NULLIF(metadata->>'parking spaces', ''),
                        ''
                    ),
                    '[^0-9\\.-]',
                    '',
                    'g'
                ) AS parking_clean,
                regexp_replace(
                    COALESCE(
                        NULLIF(metadata->>'stories', ''),
                        NULLIF(metadata->>'STORIES', ''),
                        NULLIF(metadata->>'story', ''),
                        ''
                    ),
                    '[^0-9\\.-]',
                    '',
                    'g'
                ) AS stories_clean,
                regexp_replace(
                    COALESCE(
                        NULLIF(metadata->>'area', ''),
                        NULLIF(metadata->>'AREA', ''),
                        NULLIF(metadata->>'area_sqft', ''),
                        NULLIF(metadata->>'area_sqm', ''),
                        ''
                    ),
                    '[^0-9\\.-]',
                    '',
                    'g'
                ) AS area_clean,
                regexp_replace(
                    COALESCE(
                        NULLIF(metadata->>'actual_worth', ''),
                        NULLIF(metadata->>'ACTUAL_WORTH', ''),
                        NULLIF(metadata->>'actual worth', ''),
                        NULLIF(metadata->>'sale_price', ''),
                        NULLIF(metadata->>'price', ''),
                        ''
                    ),
                    '[^0-9\\.-]',
                    '',
                    'g'
                ) AS actual_worth_clean,
                regexp_replace(
                    COALESCE(
                        NULLIF(metadata->>'meter_sale_price', ''),
                        NULLIF(metadata->>'METER_SALE_PRICE', ''),
                        NULLIF(metadata->>'meter sale price', ''),
                        NULLIF(metadata->>'price_per_sqm', ''),
                        NULLIF(metadata->>'price per sqm', ''),
                        ''
                    ),
                    '[^0-9\\.-]',
                    '',
                    'g'
                ) AS meter_sale_price_clean,
                lower(
                    NULLIF(
                        btrim(
                            COALESCE(
                                metadata->>'furnishingstatus',
                                metadata->>'furnishing_status',
                                metadata->>'furnishing status',
                                ''
                            )
                        ),
                        ''
                    )
                ) AS furnishing_status,
                lower(
                    NULLIF(
                        btrim(
                            COALESCE(
                                metadata->>'airconditioning',
                                metadata->>'air_conditioning',
                                metadata->>'air conditioning',
                                ''
                            )
                        ),
                        ''
                    )
                ) AS airconditioning_raw,
                lower(
                    NULLIF(
                        btrim(
                            COALESCE(
                                metadata->>'guestroom',
                                metadata->>'guest_room',
                                metadata->>'guest room',
                                ''
                            )
                        ),
                        ''
                    )
                ) AS guestroom_raw,
                lower(
                    NULLIF(
                        btrim(
                            COALESCE(
                                metadata->>'basement',
                                ''
                            )
                        ),
                        ''
                    )
                ) AS basement_raw,
                lower(
                    NULLIF(
                        btrim(
                            COALESCE(
                                metadata->>'hotwaterheating',
                                metadata->>'hot_water_heating',
                                metadata->>'hot water heating',
                                ''
                            )
                        ),
                        ''
                    )
                ) AS hotwaterheating_raw,
                lower(
                    NULLIF(
                        btrim(
                            COALESCE(
                                metadata->>'prefarea',
                                metadata->>'preferred_area',
                                metadata->>'preferred area',
                                ''
                            )
                        ),
                        ''
                    )
                ) AS prefarea_raw,
                lower(
                    NULLIF(
                        btrim(
                            COALESCE(
                                metadata->>'mainroad',
                                metadata->>'main_road',
                                metadata->>'main road',
                                ''
                            )
                        ),
                        ''
                    )
                ) AS mainroad_raw
            FROM file_rows
        ),
        typed AS (
            SELECT
                transaction_id,
                property_type,
                row_text,
                area_name,
                usage,
                transaction_date,
                furnishing_status,
                CASE
                    WHEN actual_worth_clean ~ '^-?[0-9]+(\\.[0-9]+)?$'
                    THEN actual_worth_clean::numeric
                    ELSE NULL
                END AS actual_worth_num,
                CASE
                    WHEN meter_sale_price_clean ~ '^-?[0-9]+(\\.[0-9]+)?$'
                    THEN meter_sale_price_clean::numeric
                    ELSE NULL
                END AS meter_sale_price_num,
                CASE
                    WHEN rooms_clean ~ '^-?[0-9]+$'
                    THEN rooms_clean::int
                    ELSE NULL
                END AS rooms_num,
                CASE
                    WHEN bathrooms_clean ~ '^-?[0-9]+$'
                    THEN bathrooms_clean::int
                    ELSE NULL
                END AS bathrooms_num,
                CASE
                    WHEN parking_clean ~ '^-?[0-9]+$'
                    THEN parking_clean::int
                    ELSE NULL
                END AS parking_num,
                CASE
                    WHEN stories_clean ~ '^-?[0-9]+$'
                    THEN stories_clean::int
                    ELSE NULL
                END AS stories_num,
                CASE
                    WHEN area_clean ~ '^-?[0-9]+(\\.[0-9]+)?$'
                    THEN area_clean::numeric
                    ELSE NULL
                END AS area_num,
                CASE
                    WHEN airconditioning_raw IN ('yes', 'true', '1', 'y', 't') THEN TRUE
                    WHEN airconditioning_raw IN ('no', 'false', '0', 'n', 'f') THEN FALSE
                    ELSE NULL
                END AS airconditioning_bool,
                CASE
                    WHEN guestroom_raw IN ('yes', 'true', '1', 'y', 't') THEN TRUE
                    WHEN guestroom_raw IN ('no', 'false', '0', 'n', 'f') THEN FALSE
                    ELSE NULL
                END AS guestroom_bool,
                CASE
                    WHEN basement_raw IN ('yes', 'true', '1', 'y', 't') THEN TRUE
                    WHEN basement_raw IN ('no', 'false', '0', 'n', 'f') THEN FALSE
                    ELSE NULL
                END AS basement_bool,
                CASE
                    WHEN hotwaterheating_raw IN ('yes', 'true', '1', 'y', 't') THEN TRUE
                    WHEN hotwaterheating_raw IN ('no', 'false', '0', 'n', 'f') THEN FALSE
                    ELSE NULL
                END AS hotwaterheating_bool,
                CASE
                    WHEN prefarea_raw IN ('yes', 'true', '1', 'y', 't') THEN TRUE
                    WHEN prefarea_raw IN ('no', 'false', '0', 'n', 'f') THEN FALSE
                    ELSE NULL
                END AS prefarea_bool,
                CASE
                    WHEN mainroad_raw IN ('yes', 'true', '1', 'y', 't') THEN TRUE
                    WHEN mainroad_raw IN ('no', 'false', '0', 'n', 'f') THEN FALSE
                    ELSE NULL
                END AS mainroad_bool
            FROM normalized
        )
    """


async def _run_file_sql_analytics(
    conn: asyncpg.Connection,
    source_object_key: str,
    question: str,
    top_k: int,
) -> dict | None:
    if not _should_route_file_question_to_sql(question):
        return None

    relation, _ = await _resolve_file_query_relation(conn, source_object_key)
    if relation is None:
        return None

    q = _normalize_question_text(question)
    cte_sql = _file_rows_cte_sql(relation)
    schema_profile = await _load_file_schema_profile(conn, relation, source_object_key)
    property_type_hint = _extract_property_type_hint(question)
    property_type_terms = _extract_property_type_terms(question)
    effective_property_type_terms = property_type_terms
    property_type_filter_ignored = False
    bedrooms_filter = _extract_bedrooms_filter(question)
    bathrooms_filter = _extract_bathrooms_filter(question)
    parking_spaces_filter = _extract_parking_spaces_filter(question)
    stories_filter = _extract_stories_filter(question)
    area_filter = _extract_area_filter(question)
    price_filter = _extract_price_filter(question)
    comparison_query = _is_file_comparison_query(question)
    percentage_query = _is_file_percentage_query(question)
    ranking_query = _is_file_ranking_query(question)
    group_dimension = _extract_group_dimension(question)
    multi_group_bedrooms_furnishing = (
        ("group by" in q or "grouped by" in q or "distribution" in q or "breakdown" in q)
        and "bedroom" in q
        and "furnishing" in q
    )
    has_sqm_phrase = (
        "per sqm" in q
        or "per sq m" in q
        or "per square meter" in q
        or "price per sqm" in q
        or "price per area" in q
    )
    area_average_query = (
        ("average area" in q or "avg area" in q or "mean area" in q)
        and "price per" not in q
        and "group by" not in q
        and "grouped by" not in q
    )
    price_range_query = "price range" in q
    median_price_query = "median" in q and ("price" in q or "worth" in q)
    stddev_price_query = "standard deviation" in q and ("price" in q or "worth" in q)
    percentage_above_average_price_query = (
        ("percentage" in q or "percent" in q)
        and ("above the average price" in q or "above average price" in q)
    )
    most_common_bedrooms_query = "most common" in q and "bedroom" in q
    most_common_furnishing_query = "most common" in q and "furnishing" in q
    highest_price_per_bedroom_query = "highest price per bedroom" in q
    highest_price_per_bathroom_query = "highest price per bathroom" in q
    average_price_per_story_query = (
        "average price per story" in q
        or "avg price per story" in q
        or "average price per stories" in q
    )
    best_price_per_area_value_query = (
        "best price per area value" in q
        or "best price per area" in q
        or "best value per area" in q
    )
    multi_group_bedrooms_bathrooms_furnishing = (
        ("group by" in q or "grouped by" in q or "distribution" in q or "breakdown" in q)
        and "bedroom" in q
        and "bathroom" in q
        and "furnishing" in q
    )
    db_started = time.perf_counter()

    use_generic_schema_path = _should_use_generic_schema_path(question)
    if use_generic_schema_path:
        generic_result = await _run_generic_schema_sql_analytics(
            conn,
            relation,
            source_object_key,
            question,
            top_k,
            schema_profile,
        )
        if generic_result is not None:
            return generic_result
        # Avoid falling back to house/property-specific heuristics for non-house datasets.
        return {
            "route": "file_sql_generic_unmapped",
            "answer": (
                "I could not map this question to a supported SQL pattern for the selected file yet. "
                "Try a more explicit query (for example: `average <column>`, "
                "`count where <column> > <value>`, or `top 10 by <column>`)."
            ),
            "context_rows": [
                {
                    "content": "generic_schema_router_unmapped",
                    "source_object_key": source_object_key,
                    "metadata": {
                        "title": "SQL router note",
                        "source_org": "Uploaded CSV",
                        "source_object_key": source_object_key,
                    },
                }
            ],
            "citations": [
                {
                    "index": 1,
                    "title": "SQL router note",
                    "source_file": source_object_key,
                    "source_org": "Uploaded CSV",
                    "last_updated_at": None,
                    "row_number": None,
                }
            ],
            "coverage": "low",
            "timings_ms": {"db_file_sql_ms": (time.perf_counter() - db_started) * 1000.0},
        }

    if property_type_terms:
        coverage_row = await conn.fetchrow(
            cte_sql
            + """
            SELECT
                count(*) AS total_rows,
                count(*) FILTER (WHERE property_type IS NOT NULL AND btrim(property_type) <> '') AS property_type_rows
            FROM typed
            """,
            USER_UPLOADS_SOURCE_BUCKET,
            source_object_key,
        )
        total_rows = int((coverage_row or {}).get("total_rows") or 0)
        property_type_rows = int((coverage_row or {}).get("property_type_rows") or 0)
        if (
            total_rows > 0
            and property_type_rows == 0
            and _source_key_suggests_terms(source_object_key, property_type_terms)
        ):
            # Uploaded CSV has no property_type column; treat "house/villa/..." as dataset-level.
            effective_property_type_terms = None
            property_type_filter_ignored = True

    boolean_feature_filters: dict[str, bool] = {}
    if not comparison_query and not percentage_query:
        boolean_feature_filters = _extract_boolean_feature_filters(question)

    parking_presence_filter: bool | None = None
    if (
        not percentage_query
        and not comparison_query
        and
        "parking" in q
        and parking_spaces_filter is None
        and not ("by parking" in q or "grouped by parking" in q or "more parking" in q)
    ):
        if (
            "with parking" in q
            or "have parking" in q
            or "has parking" in q
            or "houses have parking" in q
        ):
            parking_presence_filter = True
        if "without parking" in q or "no parking" in q:
            parking_presence_filter = False

    def _num_literal(value: Decimal) -> str:
        return format(value, "f")

    where_clauses: list[str] = [
        """(
            $3::text[] IS NULL
            OR EXISTS (
                SELECT 1
                FROM unnest($3::text[]) AS term(value)
                WHERE (property_type IS NOT NULL AND property_type LIKE ('%' || term.value || '%'))
                   OR row_text LIKE ('%' || term.value || '%')
            )
        )"""
    ]
    if bedrooms_filter is not None:
        where_clauses.append(f"rooms_num = {int(bedrooms_filter)}")
    if bathrooms_filter is not None:
        op, value = bathrooms_filter
        where_clauses.append(f"bathrooms_num {op} {int(value)}")
    if parking_spaces_filter is not None:
        op, value = parking_spaces_filter
        where_clauses.append(f"parking_num {op} {int(value)}")
    if stories_filter is not None:
        op, value = stories_filter
        where_clauses.append(f"stories_num {op} {int(value)}")
    if area_filter is not None:
        op, value = area_filter
        where_clauses.append(f"area_num {op} {_num_literal(value)}")
    if price_filter is not None:
        op, value = price_filter
        where_clauses.append(f"actual_worth_num {op} {_num_literal(value)}")
    if "negative price" in q:
        where_clauses.append("actual_worth_num IS NOT NULL AND actual_worth_num < 0")
    if "basement = unknown" in q or "basement=unknown" in q or "basement unknown" in q:
        where_clauses.append("basement_bool IS NULL")
    for column, enabled in boolean_feature_filters.items():
        where_clauses.append(f"{column} IS {'TRUE' if enabled else 'FALSE'}")
    if parking_presence_filter is not None:
        if parking_presence_filter:
            where_clauses.append("parking_num IS NOT NULL AND parking_num > 0")
        else:
            where_clauses.append("COALESCE(parking_num, 0) = 0")
    where_sql = "WHERE " + " AND ".join(where_clauses)

    filter_parts = [property_type_hint or "all property types"]
    if bedrooms_filter is not None:
        filter_parts.append(f"{bedrooms_filter} bedrooms")
    if bathrooms_filter is not None:
        filter_parts.append(f"bathrooms {bathrooms_filter[0]} {bathrooms_filter[1]}")
    if parking_spaces_filter is not None:
        filter_parts.append(f"parking {parking_spaces_filter[0]} {parking_spaces_filter[1]}")
    if stories_filter is not None:
        filter_parts.append(f"stories {stories_filter[0]} {stories_filter[1]}")
    if area_filter is not None:
        filter_parts.append(f"area {area_filter[0]} {area_filter[1]}")
    if price_filter is not None:
        filter_parts.append(f"price {price_filter[0]} {price_filter[1]}")
    if "negative price" in q:
        filter_parts.append("negative price values")
    if "basement = unknown" in q or "basement=unknown" in q or "basement unknown" in q:
        filter_parts.append("basement unknown")
    for column, enabled in boolean_feature_filters.items():
        filter_parts.append(f"{column}={'yes' if enabled else 'no'}")
    if parking_presence_filter is True:
        filter_parts.append("with parking")
    if parking_presence_filter is False:
        filter_parts.append("without parking")
    filter_label = ", ".join(filter_parts)

    if multi_group_bedrooms_bathrooms_furnishing:
        rows = await conn.fetch(
            cte_sql
            + f"""
            SELECT
                COALESCE(rooms_num::text, 'unknown') AS bedrooms,
                COALESCE(bathrooms_num::text, 'unknown') AS bathrooms,
                COALESCE(furnishing_status, 'unknown') AS furnishing_status,
                count(*) AS row_count,
                avg(actual_worth_num) AS avg_price
            FROM typed
            {where_sql}
            GROUP BY 1, 2, 3
            ORDER BY avg_price DESC NULLS LAST, row_count DESC
            LIMIT 300
            """,
            USER_UPLOADS_SOURCE_BUCKET,
            source_object_key,
            effective_property_type_terms,
        )
        db_ms = (time.perf_counter() - db_started) * 1000.0
        if not rows:
            return {
                "route": "file_sql_group_by_bedrooms_bathrooms_furnishing",
                "answer": "No matching rows found to compute grouped averages by bedrooms, bathrooms, and furnishing status.",
                "context_rows": [],
                "citations": [],
                "coverage": "none",
                "timings_ms": {"db_file_sql_ms": db_ms},
            }
        lines = []
        context_rows: list[dict] = []
        table_rows: list[list[object]] = []
        for idx, row in enumerate(rows[:40], start=1):
            bedrooms = str(row["bedrooms"] or "unknown")
            bathrooms = str(row["bathrooms"] or "unknown")
            furnishing = str(row["furnishing_status"] or "unknown")
            row_count = int(row["row_count"] or 0)
            avg_price = Decimal(str(row["avg_price"])) if row["avg_price"] is not None else None
            lines.append(
                f"{idx}. bedrooms={bedrooms}, bathrooms={bathrooms}, furnishing={furnishing}: "
                f"{_format_aed(avg_price)} ({row_count} rows)"
            )
            table_rows.append([bedrooms, bathrooms, furnishing, _format_aed(avg_price), row_count])
            context_rows.append(
                {
                    "content": lines[-1],
                    "source_object_key": source_object_key,
                    "metadata": {
                        "title": f"b={bedrooms},ba={bathrooms},f={furnishing}",
                        "source_org": "Uploaded CSV",
                        "source_object_key": source_object_key,
                    },
                }
            )
        md_table = _build_markdown_table(
            ["Bedrooms", "Bathrooms", "Furnishing", "Avg Price", "Rows"],
            table_rows[:30],
        )
        answer_lines = ["Average house price grouped by bedrooms, bathrooms, and furnishing status (SQL):"]
        if md_table:
            answer_lines.extend(["", md_table])
        else:
            answer_lines.extend(lines)
        return {
            "route": "file_sql_group_by_bedrooms_bathrooms_furnishing",
            "answer": "\n".join(answer_lines),
            "context_rows": context_rows,
            "citations": build_citations(context_rows),
            "coverage": "high",
            "timings_ms": {"db_file_sql_ms": db_ms},
        }

    if multi_group_bedrooms_furnishing:
        rows = await conn.fetch(
            cte_sql
            + f"""
            SELECT
                COALESCE(rooms_num::text, 'unknown') AS bedrooms,
                COALESCE(furnishing_status, 'unknown') AS furnishing_status,
                count(*) AS row_count,
                avg(actual_worth_num) AS avg_price
            FROM typed
            {where_sql}
            GROUP BY 1, 2
            ORDER BY avg_price DESC NULLS LAST, row_count DESC
            LIMIT 200
            """,
            USER_UPLOADS_SOURCE_BUCKET,
            source_object_key,
            effective_property_type_terms,
        )
        db_ms = (time.perf_counter() - db_started) * 1000.0
        if not rows:
            return {
                "route": "file_sql_group_by_bedrooms_furnishing",
                "answer": "No matching rows found to compute grouped averages by bedrooms and furnishing status.",
                "context_rows": [],
                "citations": [],
                "coverage": "none",
                "timings_ms": {"db_file_sql_ms": db_ms},
            }
        lines = []
        context_rows: list[dict] = []
        table_rows: list[list[object]] = []
        for idx, row in enumerate(rows[:30], start=1):
            bedrooms = str(row["bedrooms"] or "unknown")
            furnishing = str(row["furnishing_status"] or "unknown")
            row_count = int(row["row_count"] or 0)
            avg_price = Decimal(str(row["avg_price"])) if row["avg_price"] is not None else None
            lines.append(
                f"{idx}. bedrooms={bedrooms}, furnishing={furnishing}: {_format_aed(avg_price)} ({row_count} rows)"
            )
            table_rows.append([bedrooms, furnishing, _format_aed(avg_price), row_count])
            context_rows.append(
                {
                    "content": f"bedrooms={bedrooms}, furnishing={furnishing}, avg={_format_aed(avg_price)}, rows={row_count}",
                    "source_object_key": source_object_key,
                    "metadata": {
                        "title": f"bedrooms={bedrooms}, furnishing={furnishing}",
                        "source_org": "Uploaded CSV",
                        "source_object_key": source_object_key,
                    },
                }
            )
        answer_lines = [
            "Average house price grouped by bedrooms and furnishing status (SQL):",
        ]
        md_table = _build_markdown_table(["Bedrooms", "Furnishing", "Avg Price", "Rows"], table_rows)
        if md_table:
            answer_lines.extend(["", md_table])
        else:
            answer_lines.extend(lines)
        if property_type_filter_ignored:
            answer_lines.append(
                "- Note: property_type column was not found; used full selected CSV rows for this dataset-level query."
            )
        return {
            "route": "file_sql_group_by_bedrooms_furnishing",
            "answer": "\n".join(answer_lines),
            "context_rows": context_rows,
            "citations": build_citations(context_rows),
            "coverage": "high",
            "timings_ms": {"db_file_sql_ms": db_ms},
        }

    if median_price_query:
        row = await conn.fetchrow(
            cte_sql
            + f"""
            SELECT
                count(*) FILTER (WHERE actual_worth_num IS NOT NULL) AS row_count,
                percentile_cont(0.5) WITHIN GROUP (ORDER BY actual_worth_num) AS median_price
            FROM typed
            {where_sql}
            """,
            USER_UPLOADS_SOURCE_BUCKET,
            source_object_key,
            effective_property_type_terms,
        )
        db_ms = (time.perf_counter() - db_started) * 1000.0
        row_count = int((row or {}).get("row_count") or 0)
        median_price = (
            Decimal(str((row or {}).get("median_price")))
            if (row or {}).get("median_price") is not None
            else None
        )
        context_rows = [
            {
                "content": f"median_price={_format_aed(median_price)}, rows={row_count}",
                "source_object_key": source_object_key,
                "metadata": {
                    "title": "SQL median price",
                    "source_org": "Uploaded CSV",
                    "source_object_key": source_object_key,
                },
            }
        ]
        return {
            "route": "file_sql_median_price",
            "answer": "\n".join(
                [
                    f"Median price computed from SQL on this uploaded file ({filter_label}):",
                    f"- Rows with numeric price: {row_count}",
                    f"- Median price: {_format_aed(median_price)}",
                ]
            ),
            "context_rows": context_rows,
            "citations": build_citations(context_rows),
            "coverage": "high",
            "timings_ms": {"db_file_sql_ms": db_ms},
        }

    if stddev_price_query:
        row = await conn.fetchrow(
            cte_sql
            + f"""
            SELECT
                count(*) FILTER (WHERE actual_worth_num IS NOT NULL) AS row_count,
                stddev_samp(actual_worth_num) AS stddev_price
            FROM typed
            {where_sql}
            """,
            USER_UPLOADS_SOURCE_BUCKET,
            source_object_key,
            effective_property_type_terms,
        )
        db_ms = (time.perf_counter() - db_started) * 1000.0
        row_count = int((row or {}).get("row_count") or 0)
        stddev_price = (
            Decimal(str((row or {}).get("stddev_price")))
            if (row or {}).get("stddev_price") is not None
            else None
        )
        context_rows = [
            {
                "content": f"stddev_price={_format_aed(stddev_price)}, rows={row_count}",
                "source_object_key": source_object_key,
                "metadata": {
                    "title": "SQL price standard deviation",
                    "source_org": "Uploaded CSV",
                    "source_object_key": source_object_key,
                },
            }
        ]
        return {
            "route": "file_sql_stddev_price",
            "answer": "\n".join(
                [
                    f"Price standard deviation computed from SQL on this uploaded file ({filter_label}):",
                    f"- Rows with numeric price: {row_count}",
                    f"- Standard deviation: {_format_aed(stddev_price)}",
                ]
            ),
            "context_rows": context_rows,
            "citations": build_citations(context_rows),
            "coverage": "high",
            "timings_ms": {"db_file_sql_ms": db_ms},
        }

    if percentage_above_average_price_query:
        row = await conn.fetchrow(
            cte_sql
            + f"""
            SELECT
                max(avg_price) AS avg_price,
                count(*) FILTER (WHERE actual_worth_num IS NOT NULL) AS total_numeric_rows,
                count(*) FILTER (
                    WHERE actual_worth_num IS NOT NULL
                      AND actual_worth_num > avg_price
                ) AS above_avg_rows
            FROM (
                SELECT
                    actual_worth_num,
                    (
                        SELECT avg(actual_worth_num)
                        FROM typed
                        {where_sql}
                    ) AS avg_price
                FROM typed
                {where_sql}
            ) base
            """,
            USER_UPLOADS_SOURCE_BUCKET,
            source_object_key,
            effective_property_type_terms,
        )
        db_ms = (time.perf_counter() - db_started) * 1000.0
        total_numeric_rows = int((row or {}).get("total_numeric_rows") or 0)
        above_avg_rows = int((row or {}).get("above_avg_rows") or 0)
        avg_price = (
            Decimal(str((row or {}).get("avg_price")))
            if (row or {}).get("avg_price") is not None
            else None
        )
        pct = (above_avg_rows * 100.0 / total_numeric_rows) if total_numeric_rows else 0.0
        context_rows = [
            {
                "content": (
                    f"avg_price={_format_aed(avg_price)}, above_avg_rows={above_avg_rows}, "
                    f"total_numeric_rows={total_numeric_rows}, pct={pct:.2f}"
                ),
                "source_object_key": source_object_key,
                "metadata": {
                    "title": "SQL percentage above average price",
                    "source_org": "Uploaded CSV",
                    "source_object_key": source_object_key,
                },
            }
        ]
        return {
            "route": "file_sql_percentage_above_avg_price",
            "answer": "\n".join(
                [
                    f"Percentage above average price from SQL ({filter_label}):",
                    f"- Average price: {_format_aed(avg_price)}",
                    f"- Rows above average: {above_avg_rows}",
                    f"- Rows with numeric price: {total_numeric_rows}",
                    f"- Percentage above average: {pct:.2f}%",
                ]
            ),
            "context_rows": context_rows,
            "citations": build_citations(context_rows),
            "coverage": "high",
            "timings_ms": {"db_file_sql_ms": db_ms},
        }

    if most_common_bedrooms_query or most_common_furnishing_query:
        if most_common_bedrooms_query:
            common_expr = "COALESCE(rooms_num::text, 'unknown')"
            common_label = "bedrooms"
            route_name = "file_sql_most_common_bedrooms"
        else:
            common_expr = "COALESCE(furnishing_status, 'unknown')"
            common_label = "furnishing status"
            route_name = "file_sql_most_common_furnishing"
        rows = await conn.fetch(
            cte_sql
            + f"""
            SELECT
                {common_expr} AS group_key,
                count(*) AS row_count
            FROM typed
            {where_sql}
            GROUP BY 1
            ORDER BY row_count DESC, group_key ASC
            LIMIT 5
            """,
            USER_UPLOADS_SOURCE_BUCKET,
            source_object_key,
            effective_property_type_terms,
        )
        db_ms = (time.perf_counter() - db_started) * 1000.0
        if not rows:
            return {
                "route": route_name,
                "answer": f"No matching rows found to compute most common {common_label}.",
                "context_rows": [],
                "citations": [],
                "coverage": "none",
                "timings_ms": {"db_file_sql_ms": db_ms},
            }
        top = rows[0]
        top_key = str(top["group_key"] or "unknown")
        top_count = int(top["row_count"] or 0)
        lines = [f"- Most common {common_label}: {top_key} ({top_count} rows)"]
        for idx, row in enumerate(rows[1:5], start=2):
            lines.append(f"- {idx}. {row['group_key']}: {int(row['row_count'] or 0)} rows")
        context_rows = [
            {
                "content": f"{common_label}={row['group_key']}, rows={int(row['row_count'] or 0)}",
                "source_object_key": source_object_key,
                "metadata": {
                    "title": f"{common_label}: {row['group_key']}",
                    "source_org": "Uploaded CSV",
                    "source_object_key": source_object_key,
                },
            }
            for row in rows[:5]
        ]
        return {
            "route": route_name,
            "answer": "\n".join([f"Most common {common_label} from SQL ({filter_label}):", *lines]),
            "context_rows": context_rows,
            "citations": build_citations(context_rows),
            "coverage": "high",
            "timings_ms": {"db_file_sql_ms": db_ms},
        }

    if highest_price_per_bedroom_query or highest_price_per_bathroom_query or best_price_per_area_value_query:
        if highest_price_per_bedroom_query:
            ratio_expr = "actual_worth_num / NULLIF(rooms_num, 0)"
            route_name = "file_sql_rank_price_per_bedroom"
            ratio_label = "price_per_bedroom"
            direction = "DESC"
            extra_condition = "rooms_num IS NOT NULL AND rooms_num > 0"
            title = "house with highest price per bedroom"
        elif highest_price_per_bathroom_query:
            ratio_expr = "actual_worth_num / NULLIF(bathrooms_num, 0)"
            route_name = "file_sql_rank_price_per_bathroom"
            ratio_label = "price_per_bathroom"
            direction = "DESC"
            extra_condition = "bathrooms_num IS NOT NULL AND bathrooms_num > 0"
            title = "house with highest price per bathroom"
        else:
            ratio_expr = "actual_worth_num / NULLIF(area_num, 0)"
            route_name = "file_sql_rank_best_price_per_area"
            ratio_label = "price_per_area"
            direction = "ASC"
            extra_condition = "area_num IS NOT NULL AND area_num > 0"
            title = "house with best (lowest) price per area"

        rows = await conn.fetch(
            cte_sql
            + f"""
            SELECT
                transaction_id,
                rooms_num,
                bathrooms_num,
                area_num,
                actual_worth_num,
                {ratio_expr} AS ratio_value
            FROM typed
            {where_sql}
              AND actual_worth_num IS NOT NULL
              AND {extra_condition}
            ORDER BY ratio_value {direction} NULLS LAST, actual_worth_num DESC NULLS LAST
            LIMIT 1
            """,
            USER_UPLOADS_SOURCE_BUCKET,
            source_object_key,
            effective_property_type_terms,
        )
        db_ms = (time.perf_counter() - db_started) * 1000.0
        if not rows:
            return {
                "route": route_name,
                "answer": f"No matching rows found to compute {ratio_label}.",
                "context_rows": [],
                "citations": [],
                "coverage": "none",
                "timings_ms": {"db_file_sql_ms": db_ms},
            }
        row = rows[0]
        txn = str(row["transaction_id"] or "unknown")
        ratio_value = Decimal(str(row["ratio_value"])) if row["ratio_value"] is not None else None
        price_value = Decimal(str(row["actual_worth_num"])) if row["actual_worth_num"] is not None else None
        line = (
            f"{txn} | price={_format_aed(price_value)} | bedrooms={row['rooms_num']} | "
            f"bathrooms={row['bathrooms_num']} | area={row['area_num']} | {ratio_label}={_format_aed(ratio_value)}"
        )
        context_rows = [
            {
                "content": line,
                "source_object_key": source_object_key,
                "metadata": {
                    "title": txn,
                    "source_org": "Uploaded CSV",
                    "source_object_key": source_object_key,
                },
            }
        ]
        return {
            "route": route_name,
            "answer": f"Top match from SQL ({title}):\n1. {line}",
            "context_rows": context_rows,
            "citations": build_citations(context_rows),
            "coverage": "high",
            "timings_ms": {"db_file_sql_ms": db_ms},
        }

    if average_price_per_story_query:
        row = await conn.fetchrow(
            cte_sql
            + f"""
            SELECT
                count(*) FILTER (WHERE stories_num IS NOT NULL AND stories_num > 0 AND actual_worth_num IS NOT NULL) AS row_count,
                avg(actual_worth_num / NULLIF(stories_num, 0)) AS avg_price_per_story
            FROM typed
            {where_sql}
            """,
            USER_UPLOADS_SOURCE_BUCKET,
            source_object_key,
            effective_property_type_terms,
        )
        db_ms = (time.perf_counter() - db_started) * 1000.0
        row_count = int((row or {}).get("row_count") or 0)
        avg_per_story = (
            Decimal(str((row or {}).get("avg_price_per_story")))
            if (row or {}).get("avg_price_per_story") is not None
            else None
        )
        context_rows = [
            {
                "content": f"avg_price_per_story={_format_aed(avg_per_story)}, rows={row_count}",
                "source_object_key": source_object_key,
                "metadata": {
                    "title": "SQL avg price per story",
                    "source_org": "Uploaded CSV",
                    "source_object_key": source_object_key,
                },
            }
        ]
        return {
            "route": "file_sql_avg_price_per_story",
            "answer": "\n".join(
                [
                    f"Average price per story from SQL ({filter_label}):",
                    f"- Matching rows with valid stories and price: {row_count}",
                    f"- Average price per story: {_format_aed(avg_per_story)}",
                ]
            ),
            "context_rows": context_rows,
            "citations": build_citations(context_rows),
            "coverage": "high",
            "timings_ms": {"db_file_sql_ms": db_ms},
        }

    if comparison_query:
        comparison_on_area = "area" in q and not ("price" in q or "worth" in q)
        comparison_cases = (
            ("bathroom", "COALESCE(bathrooms_num::text, 'unknown')", "bathrooms"),
            ("parking", "COALESCE(parking_num::text, 'unknown')", "parking"),
            ("furnish", "COALESCE(furnishing_status, 'unknown')", "furnishing"),
            ("preferred area", "COALESCE(prefarea_bool::text, 'unknown')", "preferred area"),
            ("prefarea", "COALESCE(prefarea_bool::text, 'unknown')", "preferred area"),
            ("main road", "COALESCE(mainroad_bool::text, 'unknown')", "main road"),
            ("mainroad", "COALESCE(mainroad_bool::text, 'unknown')", "main road"),
            ("guestroom", "COALESCE(guestroom_bool::text, 'unknown')", "guest room"),
            ("guest room", "COALESCE(guestroom_bool::text, 'unknown')", "guest room"),
            ("air conditioning", "COALESCE(airconditioning_bool::text, 'unknown')", "air conditioning"),
        )
        dimension_expr = None
        comparison_label = "feature"
        for needle, expr, label in comparison_cases:
            if needle in q:
                dimension_expr = expr
                comparison_label = label
                break
        if dimension_expr is not None:
            rows = await conn.fetch(
                cte_sql
                + f"""
                SELECT
                    {dimension_expr} AS group_key,
                    count(*) AS row_count,
                    avg(actual_worth_num) AS avg_price,
                    avg(area_num) AS avg_area
                FROM typed
                {where_sql}
                GROUP BY 1
                ORDER BY group_key ASC
                LIMIT 200
                """,
                USER_UPLOADS_SOURCE_BUCKET,
                source_object_key,
                effective_property_type_terms,
            )
            db_ms = (time.perf_counter() - db_started) * 1000.0
            if not rows:
                return {
                    "route": "file_sql_comparison",
                    "answer": f"No matching rows found to compare by {comparison_label}.",
                    "context_rows": [],
                    "citations": [],
                    "coverage": "none",
                    "timings_ms": {"db_file_sql_ms": db_ms},
                }

            lines = []
            context_rows: list[dict] = []
            table_rows: list[list[object]] = []
            numeric_pairs: list[tuple[int, Decimal]] = []
            yes_avg: Decimal | None = None
            no_avg: Decimal | None = None
            yes_area: Decimal | None = None
            no_area: Decimal | None = None
            for idx, row in enumerate(rows, start=1):
                key = str(row["group_key"] or "unknown")
                row_count = int(row["row_count"] or 0)
                avg_price = Decimal(str(row["avg_price"])) if row["avg_price"] is not None else None
                avg_area = Decimal(str(row["avg_area"])) if row["avg_area"] is not None else None
                if comparison_on_area:
                    lines.append(
                        f"{idx}. {comparison_label}={key}: avg_area={avg_area if avg_area is not None else 'N/A'} ({row_count} rows)"
                    )
                else:
                    lines.append(
                        f"{idx}. {comparison_label}={key}: avg={_format_aed(avg_price)} ({row_count} rows)"
                    )
                table_rows.append(
                    [
                        key,
                        row_count,
                        avg_area if avg_area is not None else "N/A",
                        _format_aed(avg_price),
                    ]
                )
                context_rows.append(
                    {
                        "content": (
                            f"{comparison_label}={key}, avg_price={_format_aed(avg_price)}, "
                            f"avg_area={avg_area if avg_area is not None else 'N/A'}, rows={row_count}"
                        ),
                        "source_object_key": source_object_key,
                        "metadata": {
                            "title": f"{comparison_label}={key}",
                            "source_org": "Uploaded CSV",
                            "source_object_key": source_object_key,
                        },
                    }
                )
                if re.fullmatch(r"[0-9]+", key) and avg_price is not None:
                    numeric_pairs.append((int(key), avg_price))
                if key == "true" and avg_price is not None:
                    yes_avg = avg_price
                if key == "false" and avg_price is not None:
                    no_avg = avg_price
                if key == "true" and avg_area is not None:
                    yes_area = avg_area
                if key == "false" and avg_area is not None:
                    no_area = avg_area

            conclusion = "Trend is mixed."
            if numeric_pairs and ("increase" in q or "more" in q):
                numeric_pairs.sort(key=lambda item: item[0])
                non_decreasing = all(
                    numeric_pairs[idx + 1][1] >= numeric_pairs[idx][1]
                    for idx in range(len(numeric_pairs) - 1)
                )
                conclusion = (
                    "Average price generally increases as the feature value increases."
                    if non_decreasing
                    else "Average price does not consistently increase with this feature."
                )
            elif comparison_on_area and yes_area is not None and no_area is not None:
                if yes_area > no_area:
                    conclusion = f"Rows with {comparison_label}=yes have larger average area."
                elif yes_area < no_area:
                    conclusion = f"Rows with {comparison_label}=no have larger average area."
                else:
                    conclusion = "Average area is equal between compared groups."
            elif yes_avg is not None and no_avg is not None:
                if yes_avg > no_avg:
                    conclusion = f"Rows with {comparison_label}=yes are more expensive on average."
                elif yes_avg < no_avg:
                    conclusion = f"Rows with {comparison_label}=no are more expensive on average."
                else:
                    conclusion = "Average prices are equal between compared groups."
            if "difference" in q and yes_avg is not None and no_avg is not None:
                diff = yes_avg - no_avg
                conclusion = f"Average price difference (yes - no) is {_format_aed(diff)}."

            answer_lines = [
                f"Comparison computed from SQL on this uploaded file ({filter_label}):",
            ]
            md_table = _build_markdown_table(
                [comparison_label, "Rows", "Avg Area", "Avg Price"],
                table_rows[:20],
            )
            if md_table:
                answer_lines.extend(["", md_table])
            else:
                answer_lines.extend(lines[:30])
            answer_lines.append(f"- Conclusion: {conclusion}")
            return {
                "route": "file_sql_comparison",
                "answer": "\n".join(answer_lines),
                "context_rows": context_rows,
                "citations": build_citations(context_rows),
                "coverage": "high",
                "timings_ms": {"db_file_sql_ms": db_ms},
            }

    if percentage_query:
        percentage_condition = None
        percentage_label = ""
        if "air conditioning" in q or "airconditioning" in q:
            percentage_condition = "airconditioning_bool IS TRUE"
            percentage_label = "air conditioning"
        elif "basement" in q:
            percentage_condition = "basement_bool IS TRUE"
            percentage_label = "basement"
        elif "guestroom" in q or "guest room" in q:
            percentage_condition = "guestroom_bool IS TRUE"
            percentage_label = "guest room"
        elif "hot water heating" in q or "hotwaterheating" in q:
            percentage_condition = "hotwaterheating_bool IS TRUE"
            percentage_label = "hot water heating"
        elif "preferred area" in q or "prefarea" in q:
            percentage_condition = "prefarea_bool IS TRUE"
            percentage_label = "preferred area"
        elif "parking" in q:
            percentage_condition = "parking_num IS NOT NULL AND parking_num > 0"
            percentage_label = "parking"

        if percentage_condition is not None:
            pct_row = await conn.fetchrow(
                cte_sql
                + f"""
                SELECT
                    count(*) AS total_rows,
                    count(*) FILTER (WHERE {percentage_condition}) AS matched_rows
                FROM typed
                {where_sql}
                """,
                USER_UPLOADS_SOURCE_BUCKET,
                source_object_key,
                effective_property_type_terms,
            )
            db_ms = (time.perf_counter() - db_started) * 1000.0
            total_rows = int((pct_row or {}).get("total_rows") or 0)
            matched_rows = int((pct_row or {}).get("matched_rows") or 0)
            percentage_value = (matched_rows * 100.0 / total_rows) if total_rows else 0.0
            answer_lines = [
                f"Percentage computed from SQL on this uploaded file ({filter_label}):",
                f"- {percentage_label.title()} rows: {matched_rows}",
                f"- Total rows: {total_rows}",
                f"- Percentage: {percentage_value:.2f}%",
            ]
            context_rows = [
                {
                    "content": (
                        f"percentage_label={percentage_label}, matched_rows={matched_rows}, "
                        f"total_rows={total_rows}, pct={percentage_value:.2f}"
                    ),
                    "source_object_key": source_object_key,
                    "metadata": {
                        "title": "SQL percentage summary",
                        "source_org": "Uploaded CSV",
                        "source_object_key": source_object_key,
                    },
                }
            ]
            return {
                "route": "file_sql_percentage",
                "answer": "\n".join(answer_lines),
                "context_rows": context_rows,
                "citations": build_citations(context_rows),
                "coverage": "high",
                "timings_ms": {"db_file_sql_ms": db_ms},
            }

    if ranking_query:
        limit_rows = _extract_top_n(question, default_value=10)
        if "which house has the largest area" in q or "highest price per area" in q:
            limit_rows = 1
        select_extra = ""
        ranking_route = "file_sql_rank_generic"
        ranking_label = "ranked results"
        order_by = "actual_worth_num DESC NULLS LAST"
        ranking_conditions: list[str] = []

        if "highest price per bedroom" in q:
            ranking_route = "file_sql_rank_price_per_bedroom"
            ranking_label = "house with highest price per bedroom"
            select_extra = ", CASE WHEN rooms_num > 0 THEN actual_worth_num / rooms_num ELSE NULL END AS price_per_bedroom"
            order_by = "price_per_bedroom DESC NULLS LAST, actual_worth_num DESC NULLS LAST"
            ranking_conditions.extend(["actual_worth_num IS NOT NULL", "rooms_num IS NOT NULL", "rooms_num > 0"])
            limit_rows = 1
        elif "highest price per bathroom" in q:
            ranking_route = "file_sql_rank_price_per_bathroom"
            ranking_label = "house with highest price per bathroom"
            select_extra = ", CASE WHEN bathrooms_num > 0 THEN actual_worth_num / bathrooms_num ELSE NULL END AS price_per_bathroom"
            order_by = "price_per_bathroom DESC NULLS LAST, actual_worth_num DESC NULLS LAST"
            ranking_conditions.extend(
                ["actual_worth_num IS NOT NULL", "bathrooms_num IS NOT NULL", "bathrooms_num > 0"]
            )
            limit_rows = 1
        elif "best price per area" in q:
            ranking_route = "file_sql_rank_best_price_per_area"
            ranking_label = "house with best (lowest) price per area"
            select_extra = ", CASE WHEN area_num > 0 THEN actual_worth_num / area_num ELSE NULL END AS price_per_area"
            order_by = "price_per_area ASC NULLS LAST, actual_worth_num ASC NULLS LAST"
            ranking_conditions.extend(["actual_worth_num IS NOT NULL", "area_num IS NOT NULL", "area_num > 0"])
            limit_rows = 1
        elif "highest price per area" in q:
            ranking_route = "file_sql_rank_price_per_area"
            ranking_label = "house with highest price per area"
            select_extra = ", CASE WHEN area_num > 0 THEN actual_worth_num / area_num ELSE NULL END AS price_per_area"
            order_by = "price_per_area DESC NULLS LAST, actual_worth_num DESC NULLS LAST"
            ranking_conditions.extend(["actual_worth_num IS NOT NULL", "area_num IS NOT NULL", "area_num > 0"])
        elif "largest area" in q:
            ranking_route = "file_sql_rank_largest_area"
            ranking_label = "houses with largest area"
            order_by = "area_num DESC NULLS LAST, actual_worth_num DESC NULLS LAST"
            ranking_conditions.append("area_num IS NOT NULL")
            if "which house has the largest area" in q:
                limit_rows = 1
            elif "top " not in q:
                limit_rows = max(1, min(limit_rows, 5))
        elif "cheapest" in q:
            ranking_route = "file_sql_rank_cheapest"
            ranking_label = "cheapest houses"
            order_by = "actual_worth_num ASC NULLS LAST"
            ranking_conditions.append("actual_worth_num IS NOT NULL")
        elif "most bedrooms" in q:
            ranking_route = "file_sql_rank_most_bedrooms"
            ranking_label = "houses with most bedrooms"
            order_by = "rooms_num DESC NULLS LAST, actual_worth_num DESC NULLS LAST"
            ranking_conditions.append("rooms_num IS NOT NULL")
        elif "most bathrooms" in q:
            ranking_route = "file_sql_rank_most_bathrooms"
            ranking_label = "houses with most bathrooms"
            order_by = "bathrooms_num DESC NULLS LAST, actual_worth_num DESC NULLS LAST"
            ranking_conditions.append("bathrooms_num IS NOT NULL")
        elif "most expensive" in q or "highest price" in q:
            ranking_route = "file_sql_rank_most_expensive"
            ranking_label = "most expensive houses"
            order_by = "actual_worth_num DESC NULLS LAST"
            ranking_conditions.append("actual_worth_num IS NOT NULL")
            if "which house" in q:
                limit_rows = 1

        ranking_where_sql = where_sql
        if ranking_conditions:
            ranking_where_sql += " AND " + " AND ".join(ranking_conditions)
        rows = await conn.fetch(
            cte_sql
            + f"""
            SELECT
                transaction_id,
                property_type,
                area_name,
                rooms_num,
                bathrooms_num,
                parking_num,
                stories_num,
                area_num,
                furnishing_status,
                actual_worth_num
                {select_extra}
            FROM typed
            {ranking_where_sql}
            ORDER BY {order_by}
            LIMIT {int(limit_rows)}
            """,
            USER_UPLOADS_SOURCE_BUCKET,
            source_object_key,
            effective_property_type_terms,
        )
        db_ms = (time.perf_counter() - db_started) * 1000.0
        if not rows:
            return {
                "route": ranking_route,
                "answer": "No matching rows found for this ranking query in the selected uploaded file.",
                "context_rows": [],
                "citations": [],
                "coverage": "none",
                "timings_ms": {"db_file_sql_ms": db_ms},
            }

        lines = []
        context_rows: list[dict] = []
        for idx, row in enumerate(rows[:30], start=1):
            txn_id = str(row["transaction_id"] or f"row-{idx}")
            price = Decimal(str(row["actual_worth_num"])) if row["actual_worth_num"] is not None else None
            area_num = Decimal(str(row["area_num"])) if row["area_num"] is not None else None
            extra = ""
            if "price_per_area" in row:
                ppa = Decimal(str(row["price_per_area"])) if row["price_per_area"] is not None else None
                extra = f", price_per_area={_format_aed(ppa)}"
            if "price_per_bedroom" in row:
                ppb = (
                    Decimal(str(row["price_per_bedroom"]))
                    if row["price_per_bedroom"] is not None
                    else None
                )
                extra = f"{extra}, price_per_bedroom={_format_aed(ppb)}"
            if "price_per_bathroom" in row:
                ppba = (
                    Decimal(str(row["price_per_bathroom"]))
                    if row["price_per_bathroom"] is not None
                    else None
                )
                extra = f"{extra}, price_per_bathroom={_format_aed(ppba)}"
            lines.append(
                f"{idx}. {txn_id} | price={_format_aed(price)} | bedrooms={row['rooms_num']} | area={area_num}{extra}"
            )
            context_rows.append(
                {
                    "content": lines[-1],
                    "source_object_key": source_object_key,
                    "metadata": {
                        "title": txn_id,
                        "source_org": "Uploaded CSV",
                        "source_object_key": source_object_key,
                    },
                }
            )
        answer_title = (
            f"Top match from SQL ({ranking_label}):"
            if len(rows) == 1
            else f"Top {len(rows)} rows from SQL ({ranking_label}):"
        )
        return {
            "route": ranking_route,
            "answer": answer_title + "\n" + "\n".join(lines),
            "context_rows": context_rows,
            "citations": build_citations(context_rows),
            "coverage": "high",
            "timings_ms": {"db_file_sql_ms": db_ms},
        }

    if has_sqm_phrase:
        if _is_file_avg_per_sqm_query(question):
            rows = await conn.fetch(
                cte_sql
                + f"""
                SELECT
                    COALESCE(property_type, 'unknown') AS property_type,
                    count(*) AS row_count,
                    avg(actual_worth_num / NULLIF(area_num, 0)) AS avg_price_per_sqm
                FROM typed
                {where_sql}
                  AND area_num IS NOT NULL
                  AND area_num > 0
                  AND actual_worth_num IS NOT NULL
                GROUP BY 1
                ORDER BY avg_price_per_sqm DESC NULLS LAST
                LIMIT 100
                """,
                USER_UPLOADS_SOURCE_BUCKET,
                source_object_key,
                effective_property_type_terms,
            )
            db_ms = (time.perf_counter() - db_started) * 1000.0
            if not rows:
                return {
                    "route": "file_sql_avg_per_sqm_by_type",
                    "answer": "No rows with valid area and price were found for price-per-sqm calculation.",
                    "context_rows": [],
                    "citations": [],
                    "coverage": "none",
                    "timings_ms": {"db_file_sql_ms": db_ms},
                }
            lines = []
            context_rows: list[dict] = []
            for idx, row in enumerate(rows[:20], start=1):
                avg_value = Decimal(str(row["avg_price_per_sqm"])) if row["avg_price_per_sqm"] is not None else None
                row_count = int(row["row_count"] or 0)
                property_type = str(row["property_type"] or "unknown")
                lines.append(f"{idx}. {property_type}: {_format_aed(avg_value)} per sqm ({row_count} rows)")
                context_rows.append(
                    {
                        "content": lines[-1],
                        "source_object_key": source_object_key,
                        "metadata": {
                            "title": f"{property_type} avg price per sqm",
                            "source_org": "Uploaded CSV",
                            "source_object_key": source_object_key,
                        },
                    }
                )
            return {
                "route": "file_sql_avg_per_sqm_by_type",
                "answer": "Average price per sqm grouped by property type (SQL):\n" + "\n".join(lines),
                "context_rows": context_rows,
                "citations": build_citations(context_rows),
                "coverage": "high",
                "timings_ms": {"db_file_sql_ms": db_ms},
            }

        row = await conn.fetchrow(
            cte_sql
            + f"""
            SELECT
                count(*) FILTER (WHERE area_num IS NOT NULL AND area_num > 0 AND actual_worth_num IS NOT NULL) AS row_count,
                avg(actual_worth_num / NULLIF(area_num, 0)) AS avg_price_per_sqm
            FROM typed
            {where_sql}
            """,
            USER_UPLOADS_SOURCE_BUCKET,
            source_object_key,
            effective_property_type_terms,
        )
        db_ms = (time.perf_counter() - db_started) * 1000.0
        row_count = int((row or {}).get("row_count") or 0)
        avg_value = Decimal(str((row or {}).get("avg_price_per_sqm"))) if (row or {}).get("avg_price_per_sqm") is not None else None
        answer_lines = [
            f"Average price per square meter from SQL ({filter_label}):",
            f"- Matching rows with valid area and price: {row_count}",
            f"- Average price per sqm: {_format_aed(avg_value)}",
        ]
        return {
            "route": "file_sql_avg_per_sqm",
            "answer": "\n".join(answer_lines),
            "context_rows": [
                {
                    "content": f"avg_price_per_sqm={_format_aed(avg_value)}, rows={row_count}",
                    "source_object_key": source_object_key,
                    "metadata": {
                        "title": "SQL avg price per sqm",
                        "source_org": "Uploaded CSV",
                        "source_object_key": source_object_key,
                    },
                }
            ],
            "citations": build_citations(
                [
                    {
                        "content": f"avg_price_per_sqm={_format_aed(avg_value)}, rows={row_count}",
                        "source_object_key": source_object_key,
                        "metadata": {
                            "title": "SQL avg price per sqm",
                            "source_org": "Uploaded CSV",
                            "source_object_key": source_object_key,
                        },
                    }
                ]
            ),
            "coverage": "high",
            "timings_ms": {"db_file_sql_ms": db_ms},
        }

    if area_average_query:
        row = await conn.fetchrow(
            cte_sql
            + f"""
            SELECT
                count(*) FILTER (WHERE area_num IS NOT NULL) AS area_rows,
                avg(area_num) AS avg_area,
                min(area_num) AS min_area,
                max(area_num) AS max_area
            FROM typed
            {where_sql}
            """,
            USER_UPLOADS_SOURCE_BUCKET,
            source_object_key,
            effective_property_type_terms,
        )
        db_ms = (time.perf_counter() - db_started) * 1000.0
        area_rows = int((row or {}).get("area_rows") or 0)
        avg_area = Decimal(str((row or {}).get("avg_area"))) if (row or {}).get("avg_area") is not None else None
        min_area = Decimal(str((row or {}).get("min_area"))) if (row or {}).get("min_area") is not None else None
        max_area = Decimal(str((row or {}).get("max_area"))) if (row or {}).get("max_area") is not None else None
        return {
            "route": "file_sql_area_stats",
            "answer": "\n".join(
                [
                    f"Area statistics computed from SQL ({filter_label}):",
                    f"- Rows with area: {area_rows}",
                    f"- Average area: {avg_area if avg_area is not None else 'N/A'}",
                    f"- Minimum area: {min_area if min_area is not None else 'N/A'}",
                    f"- Maximum area: {max_area if max_area is not None else 'N/A'}",
                ]
            ),
            "context_rows": [
                {
                    "content": f"area_rows={area_rows}, avg_area={avg_area}, min_area={min_area}, max_area={max_area}",
                    "source_object_key": source_object_key,
                    "metadata": {
                        "title": "SQL area summary",
                        "source_org": "Uploaded CSV",
                        "source_object_key": source_object_key,
                    },
                }
            ],
            "citations": build_citations(
                [
                    {
                        "content": f"area_rows={area_rows}, avg_area={avg_area}, min_area={min_area}, max_area={max_area}",
                        "source_object_key": source_object_key,
                        "metadata": {
                            "title": "SQL area summary",
                            "source_org": "Uploaded CSV",
                            "source_object_key": source_object_key,
                        },
                    }
                ]
            ),
            "coverage": "high",
            "timings_ms": {"db_file_sql_ms": db_ms},
        }

    if _is_file_list_query(question):
        limit_rows = _extract_top_n(question, default_value=max(top_k, 50))
        rows = await conn.fetch(
            cte_sql
            + f"""
            SELECT
                transaction_id,
                property_type,
                area_name,
                usage,
                transaction_date,
                rooms_num,
                bathrooms_num,
                parking_num,
                area_num,
                actual_worth_num
            FROM typed
            {where_sql}
            ORDER BY actual_worth_num DESC NULLS LAST, transaction_date DESC NULLS LAST
            LIMIT {int(limit_rows)}
            """,
            USER_UPLOADS_SOURCE_BUCKET,
            source_object_key,
            effective_property_type_terms,
        )
        db_ms = (time.perf_counter() - db_started) * 1000.0
        if not rows:
            return {
                "route": "file_sql_list_transactions",
                "answer": f"No matching rows found for filter '{filter_label}' in this uploaded file.",
                "context_rows": [],
                "citations": [],
                "coverage": "none",
                "timings_ms": {"db_file_sql_ms": db_ms},
            }

        preview_lines = []
        context_rows: list[dict] = []
        for idx, row in enumerate(rows[:30], start=1):
            txn_id = str(row["transaction_id"] or f"row-{idx}")
            actual_dec = Decimal(str(row["actual_worth_num"])) if row["actual_worth_num"] is not None else None
            preview_lines.append(
                f"{idx}. {txn_id} | bedrooms={row['rooms_num']} | bathrooms={row['bathrooms_num']} | "
                f"parking={row['parking_num']} | area={row['area_num']} | price={_format_aed(actual_dec)}"
            )
            context_rows.append(
                {
                    "content": preview_lines[-1],
                    "source_object_key": source_object_key,
                    "metadata": {
                        "title": txn_id,
                        "source_org": "Uploaded CSV",
                        "source_object_key": source_object_key,
                    },
                }
            )
        answer = (
            f"Showing {len(rows)} rows from SQL on this uploaded file ({filter_label}, limit {limit_rows}).\n"
            + "\n".join(preview_lines)
        )
        return {
            "route": "file_sql_list_transactions",
            "answer": answer,
            "context_rows": context_rows,
            "citations": build_citations(context_rows),
            "coverage": "high",
            "timings_ms": {"db_file_sql_ms": db_ms},
        }

    if group_dimension is not None:
        dimension_col, dimension_label = group_dimension
        group_on_area = ("average area" in q or "avg area" in q or "mean area" in q) and (
            "price" not in q or ("price grouped" not in q and "price group" not in q)
        )
        dimension_expr_map = {
            "area_name": "COALESCE(area_name, 'unknown')",
            "property_type": "COALESCE(property_type, 'unknown')",
            "usage": "COALESCE(usage, 'unknown')",
            "rooms_num": "COALESCE(rooms_num::text, 'unknown')",
            "parking_num": "COALESCE(parking_num::text, 'unknown')",
            "stories_num": "COALESCE(stories_num::text, 'unknown')",
            "bathrooms_num": "COALESCE(bathrooms_num::text, 'unknown')",
            "furnishing_status": "COALESCE(furnishing_status, 'unknown')",
        }
        dimension_expr = dimension_expr_map.get(dimension_col)
        if dimension_expr:
            rows = await conn.fetch(
                cte_sql
                + f"""
                SELECT
                    {dimension_expr} AS group_key,
                    count(*) AS row_count,
                    avg(actual_worth_num) AS avg_price,
                    avg(area_num) AS avg_area,
                    min(actual_worth_num) AS min_price,
                    max(actual_worth_num) AS max_price
                FROM typed
                {where_sql}
                GROUP BY 1
                ORDER BY row_count DESC, group_key ASC
                LIMIT 500
                """,
                USER_UPLOADS_SOURCE_BUCKET,
                source_object_key,
                effective_property_type_terms,
            )
            db_ms = (time.perf_counter() - db_started) * 1000.0
            if not rows:
                return {
                    "route": f"file_sql_group_by_{dimension_col}",
                    "answer": f"No matching rows found to compute distribution by {dimension_label}.",
                    "context_rows": [],
                    "citations": [],
                    "coverage": "none",
                    "timings_ms": {"db_file_sql_ms": db_ms},
                }
            total_rows = sum(int(row["row_count"] or 0) for row in rows) or 1
            lines = []
            context_rows: list[dict] = []
            for idx, row in enumerate(rows[:30], start=1):
                key = str(row["group_key"] or "unknown")
                count_value = int(row["row_count"] or 0)
                share = (count_value * 100.0) / total_rows
                avg_price = Decimal(str(row["avg_price"])) if row["avg_price"] is not None else None
                avg_area = Decimal(str(row["avg_area"])) if row["avg_area"] is not None else None
                if group_on_area:
                    lines.append(
                        f"{idx}. {key}: {count_value} rows ({share:.2f}%), avg_area={avg_area if avg_area is not None else 'N/A'}"
                    )
                else:
                    lines.append(
                        f"{idx}. {key}: {count_value} rows ({share:.2f}%), avg={_format_aed(avg_price)}"
                    )
                context_rows.append(
                    {
                        "content": (
                            f"{dimension_label}={key}, rows={count_value}, share={share:.2f}%, "
                            f"avg_price={_format_aed(avg_price)}, avg_area={avg_area if avg_area is not None else 'N/A'}"
                        ),
                        "source_object_key": source_object_key,
                        "metadata": {
                            "title": f"{dimension_label}: {key}",
                            "source_org": "Uploaded CSV",
                            "source_object_key": source_object_key,
                        },
                    }
                )
            heading = (
                f"Average area by {dimension_label} (SQL over full uploaded file rows):"
                if group_on_area
                else f"Distribution by {dimension_label} (SQL over full uploaded file rows):"
            )
            return {
                "route": f"file_sql_group_by_{dimension_col}",
                "answer": heading + "\n" + "\n".join(lines),
                "context_rows": context_rows,
                "citations": build_citations(context_rows),
                "coverage": "high",
                "timings_ms": {"db_file_sql_ms": db_ms},
            }

    if price_range_query:
        row = await conn.fetchrow(
            cte_sql
            + f"""
            SELECT
                count(*) FILTER (WHERE actual_worth_num IS NOT NULL) AS row_count,
                min(actual_worth_num) AS min_price,
                max(actual_worth_num) AS max_price
            FROM typed
            {where_sql}
            """,
            USER_UPLOADS_SOURCE_BUCKET,
            source_object_key,
            effective_property_type_terms,
        )
        db_ms = (time.perf_counter() - db_started) * 1000.0
        row_count = int((row or {}).get("row_count") or 0)
        min_price = Decimal(str((row or {}).get("min_price"))) if (row or {}).get("min_price") is not None else None
        max_price = Decimal(str((row or {}).get("max_price"))) if (row or {}).get("max_price") is not None else None
        return {
            "route": "file_sql_price_range",
            "answer": "\n".join(
                [
                    f"Price range computed from SQL on this uploaded file ({filter_label}):",
                    f"- Matching rows: {row_count}",
                    f"- Minimum price: {_format_aed(min_price)}",
                    f"- Maximum price: {_format_aed(max_price)}",
                ]
            ),
            "context_rows": [
                {
                    "content": f"price_range rows={row_count}, min={_format_aed(min_price)}, max={_format_aed(max_price)}",
                    "source_object_key": source_object_key,
                    "metadata": {
                        "title": "SQL price range summary",
                        "source_org": "Uploaded CSV",
                        "source_object_key": source_object_key,
                    },
                }
            ],
            "citations": build_citations(
                [
                    {
                        "content": f"price_range rows={row_count}, min={_format_aed(min_price)}, max={_format_aed(max_price)}",
                        "source_object_key": source_object_key,
                        "metadata": {
                            "title": "SQL price range summary",
                            "source_org": "Uploaded CSV",
                            "source_object_key": source_object_key,
                        },
                    }
                ]
            ),
            "coverage": "high",
            "timings_ms": {"db_file_sql_ms": db_ms},
        }

    stats_row = await conn.fetchrow(
        cte_sql
        + f"""
        SELECT
            count(*) AS row_count,
            count(*) FILTER (WHERE actual_worth_num IS NOT NULL) AS numeric_price_rows,
            avg(actual_worth_num) AS avg_price,
            min(actual_worth_num) AS min_price,
            max(actual_worth_num) AS max_price,
            sum(actual_worth_num) AS total_price,
            (
                array_remove(
                    array_agg(transaction_id) FILTER (WHERE transaction_id IS NOT NULL),
                    NULL
                )
            )[1:10] AS sample_transaction_ids
        FROM typed
        {where_sql}
        """,
        USER_UPLOADS_SOURCE_BUCKET,
        source_object_key,
        effective_property_type_terms,
    )
    db_ms = (time.perf_counter() - db_started) * 1000.0
    if stats_row is None:
        return {
            "route": "file_sql_price_stats",
            "answer": "No matching rows found in this uploaded file.",
            "context_rows": [],
            "citations": [],
            "coverage": "none",
            "timings_ms": {"db_file_sql_ms": db_ms},
        }

    numeric_price_rows = int(stats_row["numeric_price_rows"] or 0)
    avg_price = Decimal(str(stats_row["avg_price"])) if stats_row["avg_price"] is not None else None
    min_price = Decimal(str(stats_row["min_price"])) if stats_row["min_price"] is not None else None
    max_price = Decimal(str(stats_row["max_price"])) if stats_row["max_price"] is not None else None
    total_price = Decimal(str(stats_row["total_price"])) if stats_row["total_price"] is not None else None
    row_count = int(stats_row["row_count"] or 0)
    sample_ids = list(stats_row["sample_transaction_ids"] or [])
    count_only_query = _is_file_count_query(question) and not any(
        marker in q
        for marker in (
            "average",
            "avg",
            "mean",
            "median",
            "sum",
            "total worth",
            "total price",
            "minimum",
            "min ",
            "maximum",
            "max ",
            "highest",
            "lowest",
        )
    )

    if row_count == 0:
        answer_lines = [
            f"Count computed from SQL on this uploaded file ({filter_label}):",
            "- Matching rows: 0",
        ]
    elif count_only_query:
        answer_lines = [
            f"Count computed from SQL on this uploaded file ({filter_label}):",
            f"- Matching rows: {row_count}",
        ]
    else:
        answer_lines = [
            f"Computed from SQL on this uploaded file ({filter_label}):",
            f"- Matching rows: {row_count}",
            f"- Rows with numeric price: {numeric_price_rows}",
            f"- Average price: {_format_aed(avg_price)}",
            f"- Minimum price: {_format_aed(min_price)}",
            f"- Maximum price: {_format_aed(max_price)}",
            f"- Total price: {_format_aed(total_price)}",
        ]
    if property_type_filter_ignored:
        answer_lines.append(
            "- Note: property_type column was not found; used full selected CSV rows for this dataset-level query."
        )
    if sample_ids:
        answer_lines.append("- Sample transaction IDs: " + ", ".join(str(item) for item in sample_ids[:10]))

    context_rows = [
        {
            "content": (
                f"SQL summary rows={row_count}, numeric_price_rows={numeric_price_rows}, "
                f"avg={_format_aed(avg_price)}, min={_format_aed(min_price)}, "
                f"max={_format_aed(max_price)}, sum={_format_aed(total_price)}"
            ),
            "source_object_key": source_object_key,
            "metadata": {
                "title": "SQL aggregate summary",
                "source_org": "Uploaded CSV",
                "source_object_key": source_object_key,
            },
        }
    ]
    for txn_id in sample_ids[:10]:
        context_rows.append(
            {
                "content": f"transaction_id={txn_id}",
                "source_object_key": source_object_key,
                "metadata": {
                    "title": str(txn_id),
                    "source_org": "Uploaded CSV",
                    "source_object_key": source_object_key,
                },
            }
        )

    return {
        "route": "file_sql_price_stats",
        "answer": "\n".join(answer_lines),
        "context_rows": context_rows,
        "citations": build_citations(context_rows),
        "coverage": "high",
        "timings_ms": {"db_file_sql_ms": db_ms},
    }


@router.get("/metrics/active-projects-total-aed")
async def get_active_projects_total_aed(
    request: Request,
    source_object_key: str | None = None,
    file_name_prefix: str | None = DEFAULT_PROJECTS_FILE_PREFIX,
):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    effective_source_key = source_object_key
    effective_file_prefix = (file_name_prefix or "").strip() or None
    sql = """
        WITH normalized AS (
            SELECT
                lower(
                    btrim(
                        COALESCE(
                            rd.metadata->>'project_status',
                            rd.metadata->>'PROJECT_STATUS',
                            rd.metadata->>'project status',
                            rd.metadata->>'status',
                            rd.metadata->>'STATUS',
                            ''
                        )
                    )
                ) AS status_value,
                regexp_replace(
                    COALESCE(
                        NULLIF(rd.metadata->>'project_value_aed', ''),
                        NULLIF(rd.metadata->>'PROJECT_VALUE_AED', ''),
                        NULLIF(rd.metadata->>'project value aed', ''),
                        NULLIF(rd.metadata->>'project value (aed)', ''),
                        NULLIF(rd.metadata->>'project_value', ''),
                        NULLIF(rd.metadata->>'PROJECT_VALUE', ''),
                        NULLIF(rd.metadata->>'project value', ''),
                        NULLIF(rd.metadata->>'value_aed', ''),
                        NULLIF(rd.metadata->>'aed_value', ''),
                        NULLIF(rd.metadata->>'contract_value_aed', ''),
                        NULLIF(rd.metadata->>'actual_worth', ''),
                        NULLIF(rd.metadata->>'actual worth', ''),
                        ''
                    ),
                    '[^0-9\\.-]',
                    '',
                    'g'
                ) AS aed_clean
            FROM rag_documents_raw rd
            WHERE ($1::text IS NULL OR rd.source_object_key = $1)
              AND (
                $2::text IS NULL
                OR rd.source_object_key ILIKE ($2 || '%')
                OR rd.source_object_key ILIKE ('%/' || $2 || '%')
              )
        )
        SELECT
            COALESCE(
                sum(
                    CASE
                        WHEN status_value = 'active'
                             AND aed_clean ~ '^-?[0-9]+(\\.[0-9]+)?$'
                        THEN aed_clean::numeric
                        ELSE 0::numeric
                    END
                ),
                0::numeric
            )::text AS total_aed,
            count(*) FILTER (WHERE status_value = 'active') AS active_rows,
            count(*) FILTER (
                WHERE status_value = 'active'
                  AND aed_clean ~ '^-?[0-9]+(\\.[0-9]+)?$'
            ) AS active_rows_with_numeric_value
        FROM normalized
    """

    client_ip = request.client.host if request.client else "-"
    user_id = str(getattr(request.state, "user_id", "anonymous"))
    db_started_at = _utc_now_iso()
    db_started_perf = time.perf_counter()
    logger.info(
        "db_start endpoint=%s phase=%s started_at=%s source_object_key=%s client_ip=%s user_id=%s",
        "/api/query/metrics/active-projects-total-aed",
        "fetch_total",
        db_started_at,
        effective_source_key or f"prefix:{effective_file_prefix or '-'}",
        client_ip,
        user_id,
    )
    async with pool.acquire() as conn:
        row = await conn.fetchrow(sql, effective_source_key, effective_file_prefix)
    db_ended_at = _utc_now_iso()
    db_duration_ms = (time.perf_counter() - db_started_perf) * 1000.0
    logger.info(
        "db_done endpoint=%s phase=%s started_at=%s ended_at=%s duration_ms=%.2f client_ip=%s user_id=%s",
        "/api/query/metrics/active-projects-total-aed",
        "fetch_total",
        db_started_at,
        db_ended_at,
        db_duration_ms,
        client_ip,
        user_id,
    )

    total_text = str(row["total_aed"] or "0")
    try:
        total_value = Decimal(total_text)
    except (InvalidOperation, TypeError):
        total_value = Decimal("0")

    return {
        "metric": "total_aed_value_of_active_projects",
        "source_object_key": effective_source_key,
        "file_name_prefix": effective_file_prefix,
        "total_aed_value": float(total_value),
        "total_aed_value_formatted": f"{total_value:,.2f}",
        "active_rows": int(row["active_rows"] or 0),
        "active_rows_with_numeric_value": int(row["active_rows_with_numeric_value"] or 0),
    }


@router.get("/metrics/top-pending-projects")
@router.get("/metrics/top-pending-commercial-projects")
async def get_top_pending_projects(
    request: Request,
    source_object_key: str | None = None,
    file_name_prefix: str | None = DEFAULT_PROJECTS_FILE_PREFIX,
    limit: int = 10,
):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    limit = max(1, min(limit, 100))

    client_ip = request.client.host if request.client else "-"
    user_id = str(getattr(request.state, "user_id", "anonymous"))
    db_started_at = _utc_now_iso()
    db_started_perf = time.perf_counter()
    effective_source_key = source_object_key
    effective_file_prefix = (file_name_prefix or "").strip() or None
    logger.info(
        "db_start endpoint=%s phase=%s started_at=%s source_object_key=%s client_ip=%s user_id=%s",
        "/api/query/metrics/top-pending-commercial-projects",
        "fetch_top_projects",
        db_started_at,
        effective_source_key or f"prefix:{effective_file_prefix or '-'}",
        client_ip,
        user_id,
    )

    sql = """
        WITH pending_projects AS (
            SELECT
                COALESCE(
                    NULLIF(btrim(rd.metadata->>'project_number'), ''),
                    NULLIF(btrim(rd.metadata->>'PROJECT_NUMBER'), ''),
                    NULLIF(btrim(rd.metadata->>'project_no'), ''),
                    NULLIF(btrim(rd.metadata->>'PROJECT_NO'), ''),
                    concat('row-', rd.id::text)
                ) AS project_key,
                regexp_replace(
                    COALESCE(
                        NULLIF(btrim(rd.metadata->>'project_number'), ''),
                        NULLIF(btrim(rd.metadata->>'PROJECT_NUMBER'), ''),
                        NULLIF(btrim(rd.metadata->>'project_no'), ''),
                        NULLIF(btrim(rd.metadata->>'PROJECT_NO'), ''),
                        ''
                    ),
                    '\\.0+$',
                    ''
                ) AS project_number_norm,
                COALESCE(
                    NULLIF(btrim(rd.metadata->>'project_en'), ''),
                    NULLIF(btrim(rd.metadata->>'PROJECT_EN'), ''),
                    NULLIF(btrim(rd.metadata->>'project_name_en'), ''),
                    NULLIF(btrim(rd.metadata->>'PROJECT_NAME_EN'), ''),
                    NULLIF(btrim(rd.metadata->>'project_name'), ''),
                    NULLIF(btrim(rd.metadata->>'project_en_name'), ''),
                    NULLIF(btrim(rd.metadata->>'PROJECT_NAME'), ''),
                    'Unknown Project'
                ) AS project_name,
                lower(
                    btrim(
                        COALESCE(
                            rd.metadata->>'project_status',
                            rd.metadata->>'PROJECT_STATUS',
                            rd.metadata->>'project status',
                            rd.metadata->>'status',
                            rd.metadata->>'STATUS',
                            ''
                        )
                    )
                ) AS status_value,
                regexp_replace(
                    COALESCE(
                        NULLIF(rd.metadata->>'project_value_aed', ''),
                        NULLIF(rd.metadata->>'PROJECT_VALUE_AED', ''),
                        NULLIF(rd.metadata->>'project value aed', ''),
                        NULLIF(rd.metadata->>'project value (aed)', ''),
                        NULLIF(rd.metadata->>'project_value', ''),
                        NULLIF(rd.metadata->>'PROJECT_VALUE', ''),
                        NULLIF(rd.metadata->>'project value', ''),
                        NULLIF(rd.metadata->>'value_aed', ''),
                        NULLIF(rd.metadata->>'aed_value', ''),
                        NULLIF(rd.metadata->>'contract_value_aed', ''),
                    NULLIF(rd.metadata->>'actual_worth', ''),
                    NULLIF(rd.metadata->>'actual worth', ''),
                    ''
                ),
                    '[^0-9\\.-]',
                    '',
                    'g'
                ) AS value_clean
            FROM rag_documents_raw rd
            WHERE ($1::text IS NULL OR rd.source_object_key = $1)
              AND (
                $2::text IS NULL
                OR rd.source_object_key ILIKE ($2 || '%')
                OR rd.source_object_key ILIKE ('%/' || $2 || '%')
              )
              AND lower(
                    btrim(
                        COALESCE(
                            rd.metadata->>'project_status',
                            rd.metadata->>'PROJECT_STATUS',
                            rd.metadata->>'project status',
                            rd.metadata->>'status',
                            rd.metadata->>'STATUS',
                            ''
                        )
                    )
                  ) LIKE '%pending%'
        ),
        tx_values AS (
            SELECT
                regexp_replace(
                    COALESCE(
                        NULLIF(btrim(tx.metadata->>'project_number'), ''),
                        NULLIF(btrim(tx.metadata->>'PROJECT_NUMBER'), ''),
                        ''
                    ),
                    '\\.0+$',
                    ''
                ) AS project_number_norm,
                max(
                    CASE
                        WHEN regexp_replace(
                            COALESCE(
                                NULLIF(tx.metadata->>'actual_worth', ''),
                                NULLIF(tx.metadata->>'actual worth', ''),
                                ''
                            ),
                            '[^0-9\\.-]',
                            '',
                            'g'
                        ) ~ '^-?[0-9]+(\\.[0-9]+)?$'
                        THEN regexp_replace(
                            COALESCE(
                                NULLIF(tx.metadata->>'actual_worth', ''),
                                NULLIF(tx.metadata->>'actual worth', ''),
                                ''
                            ),
                            '[^0-9\\.-]',
                            '',
                            'g'
                        )::numeric
                        ELSE NULL::numeric
                    END
                ) AS tx_value_num,
                max(
                    COALESCE(
                        NULLIF(btrim(tx.metadata->>'project_name_en'), ''),
                        NULLIF(btrim(tx.metadata->>'PROJECT_EN'), ''),
                        NULLIF(btrim(tx.metadata->>'project_en'), ''),
                        NULLIF(btrim(tx.metadata->>'project_name'), ''),
                        NULLIF(btrim(tx.metadata->>'PROJECT_NAME'), '')
                    )
                ) AS tx_project_name_en
            FROM rag_documents_raw tx
            WHERE (
                tx.source_object_key ILIKE ($4 || '%')
                OR tx.source_object_key ILIKE ('%/' || $4 || '%')
            )
              AND regexp_replace(
                    COALESCE(
                        NULLIF(btrim(tx.metadata->>'project_number'), ''),
                        NULLIF(btrim(tx.metadata->>'PROJECT_NUMBER'), ''),
                        ''
                    ),
                    '\\.0+$',
                    ''
                  ) IN (
                    SELECT project_number_norm
                    FROM pending_projects
                    WHERE project_number_norm <> ''
                  )
            GROUP BY 1
        ),
        filtered AS (
            SELECT
                p.project_key,
                COALESCE(tv.tx_project_name_en, p.project_name) AS project_name,
                CASE
                    WHEN p.value_clean ~ '^-?[0-9]+(\\.[0-9]+)?$' THEN p.value_clean::numeric
                    ELSE tv.tx_value_num
                END AS value_num
            FROM pending_projects p
            LEFT JOIN tx_values tv
              ON tv.project_number_norm = p.project_number_norm
        )
        SELECT
            project_key,
            project_name,
            max(value_num)::text AS value_text
        FROM filtered
        WHERE value_num IS NOT NULL
        GROUP BY project_key, project_name
        ORDER BY max(value_num) DESC
        LIMIT $3::int
    """

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            sql,
            effective_source_key,
            effective_file_prefix,
            limit,
            DEFAULT_TRANSACTIONS_FILE_PREFIX,
        )

    db_ended_at = _utc_now_iso()
    db_duration_ms = (time.perf_counter() - db_started_perf) * 1000.0
    logger.info(
        "db_done endpoint=%s phase=%s started_at=%s ended_at=%s duration_ms=%.2f client_ip=%s user_id=%s",
        "/api/query/metrics/top-pending-commercial-projects",
        "fetch_top_projects",
        db_started_at,
        db_ended_at,
        db_duration_ms,
        client_ip,
        user_id,
    )

    projects = []
    for row in rows:
        value_text = str(row["value_text"] or "0")
        try:
            value_dec = Decimal(value_text)
        except (InvalidOperation, TypeError):
            value_dec = Decimal("0")
        projects.append(
            {
                "project_key": str(row["project_key"]),
                "project_name": str(row["project_name"]),
                "value_aed": float(value_dec),
                "value_aed_formatted": f"{value_dec:,.2f}",
            }
        )

    return {
        "metric": "top_pending_projects_by_value",
        "source_object_key": effective_source_key,
        "file_name_prefix": effective_file_prefix,
        "count": len(projects),
        "projects": projects,
    }


def _looks_like_context_insufficient(answer: str) -> bool:
    text = (answer or "").lower()
    markers = (
        "don't have",
        "do not have",
        "context is insufficient",
        "insufficient context",
        "provided context",
        "not available in the context",
        "not in the context",
    )
    return any(marker in text for marker in markers)


def _looks_like_prompt_too_large_error(exc: APIStatusError) -> bool:
    text = str(exc).lower()
    markers = (
        "context length",
        "maximum context",
        "too many tokens",
        "token limit",
        "prompt is too long",
        "input too long",
    )
    return any(marker in text for marker in markers)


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


def _should_augment_with_web(question: str) -> bool:
    q = (question or "").strip().lower()
    if not q:
        return False
    return (
        any(s in q for s in _WEB_FRESHNESS_SIGNALS)
        or any(s in q for s in _WEB_GEO_SIGNALS)
        or any(s in q for s in _WEB_MARKET_DATA_SIGNALS)
        or any(s in q for s in _WEB_REGULATORY_SIGNALS)
    )


def _resolve_web_mode_for_legacy(
    requested_mode: Literal["off", "auto", "on"] | None,
    source_object_key: str | None,
) -> Literal["off", "auto", "on"]:
    if requested_mode in {"off", "auto", "on"}:
        return requested_mode
    # Preserve existing default behavior:
    # - file mode: no web search
    # - non-file legacy mode: always web search
    return "off" if source_object_key else "on"


def _parse_relative_time_hint(value: str, now: datetime) -> datetime | None:
    raw = (value or "").strip().lower()
    if not raw:
        return None
    if raw == "today":
        return now
    if raw == "yesterday":
        return now - timedelta(days=1)

    match = re.search(
        r"\b(\d+)\s+(minute|hour|day|week|month|year)s?\s+ago\b",
        raw,
    )
    if not match:
        return None

    amount = int(match.group(1))
    unit = match.group(2)
    if unit == "minute":
        return now - timedelta(minutes=amount)
    if unit == "hour":
        return now - timedelta(hours=amount)
    if unit == "day":
        return now - timedelta(days=amount)
    if unit == "week":
        return now - timedelta(weeks=amount)
    if unit == "month":
        return now - timedelta(days=30 * amount)
    if unit == "year":
        return now - timedelta(days=365 * amount)
    return None


def _parse_timestamp_candidate(value: str) -> datetime | None:
    raw = (value or "").strip()
    if not raw:
        return None

    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        pass

    patterns = (
        "%Y-%m-%d",
        "%d-%m-%Y",
        "%m/%d/%Y",
        "%d/%m/%Y",
        "%Y/%m/%d",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%d-%m-%Y %H:%M:%S",
        "%m/%d/%Y %H:%M:%S",
    )
    for pattern in patterns:
        try:
            parsed = datetime.strptime(raw, pattern)
            return parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _count_recent_web_citations(citations: list[dict], max_age_days: int = 30) -> int:
    now = datetime.now(timezone.utc)
    count = 0
    for citation in citations:
        source_org = str(citation.get("source_org") or "").lower()
        source_file = str(citation.get("source_file") or "").strip().lower()
        is_web = "web search" in source_org or source_file.startswith("http://") or source_file.startswith("https://")
        if not is_web:
            continue

        last_updated_raw = str(citation.get("last_updated_at") or "").strip()
        if not last_updated_raw:
            recency_days_hint = citation.get("recency_days_hint")
            try:
                hinted_days = int(recency_days_hint)
            except (TypeError, ValueError):
                hinted_days = None
            if hinted_days is not None and hinted_days > 0 and hinted_days <= max_age_days:
                count += 1
            continue

        parsed = _parse_timestamp_candidate(last_updated_raw) or _parse_relative_time_hint(last_updated_raw, now)
        if not parsed:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)

        age = now - parsed.astimezone(timezone.utc)
        if timedelta(0) <= age <= timedelta(days=max_age_days):
            count += 1
    return count


def _count_web_citations(citations: list[dict]) -> int:
    count = 0
    for citation in citations:
        source_org = str(citation.get("source_org") or "").lower()
        source_file = str(citation.get("source_file") or "").strip().lower()
        is_web = "web search" in source_org or source_file.startswith("http://") or source_file.startswith("https://")
        if is_web:
            count += 1
    return count


def _looks_like_final_verdict(answer: str) -> bool:
    text = (answer or "").lower()
    if any(marker in text for marker in _VERDICT_MARKERS):
        return True
    return bool(re.search(r"\b(?:strong\s+)?(?:buy|hold|avoid)\b", text))


def _evaluate_freshness_guard(
    question: str,
    answer: str,
    citations: list[dict],
    max_age_days: int = 30,
) -> dict[str, object]:
    requires_freshness = _should_augment_with_web(question)
    looks_like_verdict = _looks_like_final_verdict(answer)
    web_citations_count = _count_web_citations(citations)
    recent_web_citations_count = _count_recent_web_citations(citations, max_age_days=max_age_days)

    triggered = False
    reason: str | None = None
    if not requires_freshness:
        reason = "question_not_freshness_or_geopolitical"
    elif not looks_like_verdict:
        reason = "answer_not_final_verdict"
    elif recent_web_citations_count > 0:
        reason = "has_recent_web_citation"
    else:
        triggered = True
        if web_citations_count <= 0:
            reason = "no_web_citation"
        else:
            reason = "no_recent_web_citation"

    return {
        "triggered": triggered,
        "reason": reason,
        "requires_freshness": requires_freshness,
        "looks_like_verdict": looks_like_verdict,
        "web_citations_count": web_citations_count,
        "recent_web_citations_count": recent_web_citations_count,
    }


def _enforce_freshness_verdict_guard(
    question: str,
    answer: str,
    citations: list[dict],
) -> tuple[str, str | None]:
    guard = _evaluate_freshness_guard(question, answer, citations, max_age_days=30)
    if not bool(guard["triggered"]):
        return answer, None

    blocked_answer = (
        "I cannot provide a final investment verdict because the retrieved evidence does not include "
        "at least one recent web source from the last 30 days. "
        "Please retry with web_search_mode='on' or ask for a non-verdict evidence summary."
    )
    notice = "Final verdict blocked: missing recent web citation (<=30 days)."
    return blocked_answer, notice


def _has_recent_web_hits(web_hits: list[dict], max_age_days: int = 30) -> bool:
    now = datetime.now(timezone.utc)
    for hit in web_hits:
        recency_days_hint = hit.get("recency_days_hint")
        try:
            hinted_days = int(recency_days_hint)
        except (TypeError, ValueError):
            hinted_days = None
        if hinted_days is not None and hinted_days > 0 and hinted_days <= max_age_days:
            return True

        raw = str(hit.get("published_date") or "").strip()
        if not raw:
            continue
        parsed = _parse_timestamp_candidate(raw) or _parse_relative_time_hint(raw, now)
        if not parsed:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        age = now - parsed.astimezone(timezone.utc)
        if timedelta(0) <= age <= timedelta(days=max_age_days):
            return True
    return False


def _merge_unique_web_hits(base_hits: list[dict], extra_hits: list[dict]) -> list[dict]:
    out: list[dict] = list(base_hits)
    seen_keys: set[str] = set()
    for item in out:
        key = str(item.get("link") or "").strip() or str(item.get("title") or "").strip().lower()
        if key:
            seen_keys.add(key)
    for item in extra_hits:
        key = str(item.get("link") or "").strip() or str(item.get("title") or "").strip().lower()
        if key and key in seen_keys:
            continue
        out.append(item)
        if key:
            seen_keys.add(key)
    return out


_DUBAI_GEO_TERMS = frozenset([
    "dubai", "uae", "emirates", "abu dhabi", "sharjah", "ajman",
    "ras al khaimah", "fujairah", "umm al quwain",
])


def _enrich_query_for_dubai(question: str) -> str:
    """Prepend 'Dubai UAE' to the query when no geographic context is present."""
    q = (question or "").strip()
    q_lower = q.lower()
    if any(term in q_lower for term in _DUBAI_GEO_TERMS):
        return q
    return f"Dubai UAE {q}"


def _filter_non_uae_web_hits(hits: list[dict]) -> list[dict]:
    """Drop web results that contain no UAE/Dubai geographic signal.

    Google occasionally returns US or other non-UAE pages even when the query
    was prefixed with 'Dubai UAE'.  Feeding those into the LLM context causes
    the model to mention US costs/regulations in what should be a Dubai-only
    answer.  We keep a hit only when at least one of (title, snippet, link)
    contains a known UAE geo term.  If ALL hits get filtered out we fall back
    to keeping the original list so the answer can still degrade gracefully.
    """
    filtered = [
        h for h in hits
        if any(
            term in (
                str(h.get("title") or "") + " " +
                str(h.get("snippet") or "") + " " +
                str(h.get("link") or "")
            ).lower()
            for term in _DUBAI_GEO_TERMS
        )
    ]
    return filtered if filtered else hits


def _search_web_with_recency_retry(
    question: str,
    max_results: int = 3,
    max_age_days: int = 30,
) -> tuple[list[dict], dict[str, object]]:
    enriched_question = _enrich_query_for_dubai(question)
    first_hits, first_meta = search_web_multi(
        enriched_question,
        max_results=max_results,
        attempts=settings.web_search_attempts,
    )
    retried = False
    retry_hits: list[dict] = []
    retry_meta: dict[str, int] = {"web_attempts": 0, "web_attempt_target": settings.web_search_attempts}
    if _should_augment_with_web(question) and not _has_recent_web_hits(first_hits, max_age_days=max_age_days):
        retried = True
        retry_hits, retry_meta = search_web_multi(
            enriched_question,
            max_results=max_results,
            attempts=settings.web_search_attempts,
            recency_days=max_age_days,
        )
    merged = _filter_non_uae_web_hits(_merge_unique_web_hits(first_hits, retry_hits))
    return merged, {
        "web_recency_retry": retried,
        "web_recency_retry_hits": len(retry_hits),
        "web_attempts": int(first_meta.get("web_attempts", 0)) + int(retry_meta.get("web_attempts", 0)),
        "web_attempt_target": int(first_meta.get("web_attempt_target", settings.web_search_attempts)),
    }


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
) -> list[dict]:
    if not web_hits:
        return hybrid_rows[:top_k]

    web_rows = _web_hits_to_context_rows(web_hits)
    if not web_rows:
        return hybrid_rows[:top_k]
    if not hybrid_rows:
        return web_rows[:top_k]
    if top_k <= 1:
        return hybrid_rows[:1]

    web_budget = min(3, len(web_rows), max(1, top_k // 3))
    db_budget = max(1, top_k - web_budget)

    merged = hybrid_rows[:db_budget] + web_rows[:web_budget]
    if len(merged) < top_k:
        merged.extend(hybrid_rows[db_budget : db_budget + (top_k - len(merged))])
    return merged[:top_k]


def _rows_include_web_context(rows: list[dict]) -> bool:
    for row in rows:
        metadata = row.get("metadata") or {}
        if isinstance(metadata, str):
            try:
                metadata = json.loads(metadata)
            except (json.JSONDecodeError, TypeError):
                metadata = {}
        source_org = str(metadata.get("source_org") or "").strip().lower()
        source_key = str(row.get("source_object_key") or metadata.get("source_object_key") or "").strip().lower()
        if "web search" in source_org or source_key.startswith("http://") or source_key.startswith("https://"):
            return True
    return False


def _fallback_answer_when_chat_unavailable(
    question: str,
    rows: list[dict],
    web_hits: list[dict] | None = None,
    web_ms: float | None = None,
) -> tuple[str, dict[str, float | int | str]]:
    if web_hits is None:
        web_started = time.perf_counter()
        web_hits, web_multi_meta = search_web_multi(
            question,
            max_results=3,
            attempts=settings.web_search_attempts,
        )
        web_ms = (time.perf_counter() - web_started) * 1000.0
    else:
        web_multi_meta = {"web_attempts": 0}
    if web_ms is None:
        web_ms = 0.0
    if web_hits:
        formatted = []
        for idx, item in enumerate(web_hits, start=1):
            title = item.get("title") or "Untitled"
            snippet = item.get("snippet") or "No snippet available."
            link = item.get("link") or ""
            formatted.append(f"{idx}. {title} - {snippet} {link}".strip())
        return (
            "The chat model response path is currently unavailable, so I could not generate a normal response. "
            "I used SearchAPI web search and found the following public sources:\n"
            + "\n".join(formatted),
            {
                "google_search_ms": web_ms,
                "google_hits": len(web_hits),
                "fallback_source": "searchapi",
                "web_attempts": int(web_multi_meta.get("web_attempts", 0)),
            },
        )

    if rows:
        snippets = [str(row.get("content", "")).strip() for row in rows[:2]]
        snippets = [item for item in snippets if item]
        if snippets:
            joined = " ".join(snippets)
            summary = joined[:700].strip()
            return (
                "The chat model response path is currently unavailable, so I could not generate a normal response. "
                "Based on retrieved records, here is the best available summary: "
                f"{summary} "
                "If you need current market values, verify on Google and live listing portals.",
                {
                    "google_search_ms": web_ms,
                    "google_hits": len(web_hits),
                    "fallback_source": "retrieved_rows",
                    "web_attempts": int(web_multi_meta.get("web_attempts", 0)),
                },
            )
    return (
        "The chat model response path is currently unavailable, so I could not generate a normal response. "
        "I also could not reach the live model response path for this request. "
        f"Question received: \"{question}\". "
        "Please verify current facts on Google and relevant official or market sources.",
        {
            "google_search_ms": web_ms,
            "google_hits": len(web_hits),
            "fallback_source": "generic",
            "web_attempts": int(web_multi_meta.get("web_attempts", 0)),
        },
    )


async def _ensure_conversation(
    conn: asyncpg.Connection,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID | None,
) -> None:
    current = await conn.fetchrow(
        "SELECT id, user_id FROM chat_conversations WHERE id = $1",
        conversation_id,
    )
    if current is None:
        await conn.execute(
            """
            INSERT INTO chat_conversations (id, user_id, created_at, updated_at)
            VALUES ($1, $2, now(), now())
            """,
            conversation_id,
            user_id,
        )
        return
    current_owner = current["user_id"]
    if current_owner is not None and user_id is None:
        raise HTTPException(status_code=401, detail="Authentication required for this conversation")
    if current_owner is not None and user_id is not None and current_owner != user_id:
        raise HTTPException(status_code=403, detail="Conversation does not belong to current user")
    if current_owner is None and user_id is not None:
        await conn.execute(
            """
            UPDATE chat_conversations
            SET user_id = $2, updated_at = now()
            WHERE id = $1
            """,
            conversation_id,
            user_id,
        )
    else:
        await conn.execute(
            "UPDATE chat_conversations SET updated_at = now() WHERE id = $1",
            conversation_id,
        )


async def _load_recent_messages(
    conn: asyncpg.Connection,
    conversation_id: uuid.UUID,
    limit_messages: int,
) -> list[dict]:
    if limit_messages <= 0:
        return []
    rows = await conn.fetch(
        """
        SELECT role, content
        FROM (
            SELECT role, content, created_at
            FROM chat_messages
            WHERE conversation_id = $1
            ORDER BY created_at DESC, id DESC
            LIMIT $2
        ) t
        ORDER BY created_at ASC
        """,
        conversation_id,
        limit_messages,
    )
    return [{"role": row["role"], "content": row["content"]} for row in rows]


async def _store_turn(
    conn: asyncpg.Connection,
    conversation_id: uuid.UUID,
    question: str,
    answer: str,
) -> int:
    await conn.execute(
        """
        INSERT INTO chat_messages (conversation_id, role, content)
        VALUES ($1, $2, $3)
        """,
        conversation_id,
        "user",
        question,
    )
    assistant_id = await conn.fetchval(
        """
        INSERT INTO chat_messages (conversation_id, role, content)
        VALUES ($1, $2, $3)
        RETURNING id
        """,
        conversation_id,
        "assistant",
        answer,
    )
    await conn.execute(
        """
        UPDATE chat_conversations
        SET updated_at = now()
        WHERE id = $1
        """,
        conversation_id,
    )
    return int(assistant_id)


async def _run_agent_query(
    payload: "QueryRequest",
    request: "Request",
    authorization: str | None,
    pool,
) -> dict:
    """
    Execute the LangGraph agentic pipeline and return a response
    compatible with (and a superset of) the linear pipeline's contract.
    """
    import uuid as _uuid
    from app.agent.graph import get_graph
    from app.agent.memory_loader import load_memory_profile

    request_started = time.perf_counter()
    question = payload.question or payload.query or ""
    thread_id = str(_uuid.uuid4())

    if payload.conversation_id:
        try:
            conversation_id = _uuid.UUID(payload.conversation_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="conversation_id must be a valid UUID") from exc
    else:
        conversation_id = _uuid.uuid4()

    current_user_id: _uuid.UUID | None = None
    user_profile: dict | None = None
    memory_profile: dict | None = None
    history_messages: list[dict] = []

    history_turns = (
        payload.history_turns
        if payload.history_turns is not None
        else max(0, int(settings.query_history_turns))
    )
    history_messages_limit = max(0, history_turns * 2)

    answer_style = payload.answer_style
    web_search_mode: Literal["off", "auto", "on"] = payload.web_search_mode or "auto"

    async with pool.acquire() as conn:
        if authorization:
            session, _ = await get_active_session(conn, authorization)
            current_user_id = session["user_id"]

        if current_user_id:
            user_profile = await load_user_profile(conn, current_user_id)
            memory_profile = await load_memory_profile(conn, current_user_id)

        if user_profile and answer_style == "short_summary":
            stored_style = user_profile.get("assistant_style") or "short_summary"
            if stored_style in ("short_summary", "long_summary", "step_by_step"):
                answer_style = stored_style

        await _ensure_conversation(conn, conversation_id, current_user_id)
        history_messages = await _load_recent_messages(conn, conversation_id, history_messages_limit)

    # Build initial AgentState
    from app.agent.state import AgentState
    initial_state: AgentState = {
        "question": question,
        "conversation_id": str(conversation_id),
        "user_id": str(current_user_id) if current_user_id else None,
        "user_profile": user_profile,
        "memory_profile": memory_profile,
        "history": history_messages,
        "answer_style": answer_style,
        "top_k": payload.top_k,
        "thread_id": thread_id,
        "reasoning_trace": [],
        "timings_ms": {},
        "db_pool": pool,
        "web_search_mode": web_search_mode,
        # outputs — will be populated by graph nodes
        "intent": "semantic",
        "context_rows": [],
        "analytics_payload": None,
        "counterfactual_questions": [],
        "counterfactual_contexts": [],
        "answer": "",
        "citations": [],
        "coverage": "none",
        "safe_notice": None,
        "guardrail_notice": None,
    }

    graph = get_graph()
    final_state: AgentState = await graph.ainvoke(initial_state)

    answer = final_state.get("answer", "")
    context_rows = final_state.get("context_rows") or []
    analytics_payload = final_state.get("analytics_payload")
    citations = final_state.get("citations") or []
    coverage = final_state.get("coverage", "none")
    safe_notice = final_state.get("safe_notice")
    guardrail_notice = final_state.get("guardrail_notice")
    reasoning_trace = final_state.get("reasoning_trace") or []
    timings_ms = final_state.get("timings_ms") or {}

    guard_eval = _evaluate_freshness_guard(question, answer, citations, max_age_days=30)
    web_retry_hits = 0
    if bool(guard_eval.get("triggered")) and web_search_mode != "off":
        retry_started = time.perf_counter()
        retry_web_hits, retry_web_meta = search_web_multi(
            question,
            max_results=3,
            attempts=settings.web_search_attempts,
            recency_days=30,
        )
        timings_ms["agent_web_search_retry_ms"] = (time.perf_counter() - retry_started) * 1000.0
        web_retry_hits = len(retry_web_hits)
        timings_ms["agent_web_search_retry_attempts"] = float(int(retry_web_meta.get("web_attempts", 0)))

        if retry_web_hits:
            retry_rows = _merge_hybrid_and_web_rows(context_rows, retry_web_hits, payload.top_k)
            if retry_rows:
                try:
                    retry_answer = chat_with_context(
                        question,
                        retry_rows,
                        history_messages,
                        answer_style=answer_style,
                        user_profile=user_profile,
                    )
                    retry_citations = build_citations(retry_rows)
                    retry_coverage = assess_coverage(retry_rows)
                    retry_safe_notice = build_safe_notice(retry_answer, retry_coverage)
                    retry_answer, retry_guardrail_notice = apply_guardrails(
                        retry_answer,
                        retry_citations,
                        retry_coverage,
                    )
                    retry_guard_eval = _evaluate_freshness_guard(
                        question,
                        retry_answer,
                        retry_citations,
                        max_age_days=30,
                    )
                    if not bool(retry_guard_eval.get("triggered")):
                        answer = retry_answer
                        context_rows = retry_rows
                        citations = retry_citations
                        coverage = retry_coverage
                        safe_notice = retry_safe_notice
                        guard_eval = retry_guard_eval
                        if retry_guardrail_notice:
                            guardrail_notice = retry_guardrail_notice
                        reasoning_trace = list(reasoning_trace) + [
                            "GUARDRAIL: freshness retry succeeded with recency-filtered web results."
                        ]
                except (APIConnectionError, APIStatusError):
                    pass

    answer, freshness_guard_notice = _enforce_freshness_verdict_guard(question, answer, citations)
    if freshness_guard_notice:
        guardrail_notice = freshness_guard_notice
        safe_notice = (
            "A final verdict was withheld because recent web evidence (last 30 days) "
            "was not available in the retrieved context."
        )
        guard_eval = _evaluate_freshness_guard(question, answer, citations, max_age_days=30)
        reasoning_trace = list(reasoning_trace) + [f"GUARDRAIL: {freshness_guard_notice}"]

    # BE-QUERY-19: Translate answer when user's language is not English
    agent_user_lang = (user_profile or {}).get("language") or "en"
    if agent_user_lang != "en":
        translate_started = time.perf_counter()
        answer = translate_answer(answer, agent_user_lang)
        timings_ms["agent_translate_ms"] = (time.perf_counter() - translate_started) * 1000.0
        reasoning_trace = list(reasoning_trace) + [f"TRANSLATE: answer translated to {agent_user_lang}"]

    # Suggest follow-up questions
    suggested_questions: list[str] = []
    try:
        from app.ollama import suggest_followup_questions
        suggested_questions = suggest_followup_questions(
            question=question,
            answer=answer,
            context_rows=context_rows,
            history=history_messages,
            max_items=3,
            user_profile=user_profile,
            memory_profile=memory_profile,
        )
    except Exception as _e:
        logging.warning("suggest_followup_questions failed: %s", _e, exc_info=True)
        suggested_questions = []

    try:
        async with pool.acquire() as conn:
            widgets = await build_chat_widgets(
                conn,
                question=question,
                source_object_key=None,
            )
    except Exception:
        widgets = []

    if not widgets:
        try:
            context_rows = final_state.get("context_rows") or []
            if detect_table_request(question) or len(context_rows) >= 3:
                tbl = build_table_widget(context_rows)
                if tbl:
                    widgets = [tbl]
        except Exception:
            pass

    # Persist conversation turn
    async with pool.acquire() as conn:
        assistant_message_id = await _store_turn(conn, conversation_id, question, answer)

    total_ms = (time.perf_counter() - request_started) * 1000.0
    timings_ms["agent_total_ms"] = total_ms

    agent_intent = final_state.get("intent", "semantic")
    web_hits = _count_web_citations(citations)
    retrieval_mode = f"agent_{agent_intent}"
    if web_hits > 0:
        retrieval_mode = f"{retrieval_mode}_plus_web"

    # BE-QUERY-17: generate backend action cards
    action_cards = build_action_cards(
        question=question,
        answer=answer,
        intent=agent_intent,
        coverage=coverage,
        profile=user_profile,
    )

    response: dict = {
        "conversation_id": str(conversation_id),
        "assistant_message_id": assistant_message_id,
        "answer": answer,
        "answer_style": answer_style,
        "widgets": widgets,
        "suggested_questions": suggested_questions,
        "citations": citations,
        "coverage": coverage,
        "safe_notice": safe_notice,
        "guardrail_notice": guardrail_notice,
        "action_cards": action_cards,
        "matches": context_rows,
        "agent_thread_id": thread_id,
        "agent_intent": agent_intent,
        "retrieval_mode": retrieval_mode,
        "web_hits": web_hits,
        "web_search_mode": web_search_mode,
        "recent_web_citations_count": int(guard_eval.get("recent_web_citations_count") or 0),
        "freshness_guard_triggered": bool(guard_eval.get("triggered")),
        "freshness_guard_reason": str(guard_eval.get("reason") or "none"),
        "web_search_retry_hits": web_retry_hits,
        "web_search_attempts": int(timings_ms.get("agent_web_search_attempts", 0.0))
        + int(timings_ms.get("agent_web_search_retry_attempts", 0.0)),
        "web_search_attempt_target": settings.web_search_attempts,
    }

    if analytics_payload:
        response["analytics_payload"] = analytics_payload
        response["trend_payload"] = analytics_payload

    if payload.include_reasoning_trace:
        response["reasoning_trace"] = reasoning_trace

    return response


# ---------------------------------------------------------------------------
# Node → user-friendly thinking step label
# ---------------------------------------------------------------------------
_NODE_THINKING_LABELS: dict[str, dict[str, str]] = {
    "route_intent": {
        "title": "Understanding your question",
        "desc": "Classifying intent and selecting the best reasoning path...",
    },
    "retrieve": {
        "title": "Searching documents",
        "desc": "Querying the knowledge base with hybrid semantic search...",
    },
    "counterfactual_branch": {
        "title": "Analyzing multiple angles",
        "desc": "Generating counterfactual perspectives for richer context...",
    },
    "cot_generate": {
        "title": "Generating response",
        "desc": "Composing answer using chain-of-thought reasoning...",
    },
    "discovery_chat": {
        "title": "Exploring knowledge base",
        "desc": "Running discovery mode to surface relevant insights...",
    },
    "guardrail": {
        "title": "Applying quality checks",
        "desc": "Verifying citations, coverage, and safety filters...",
    },
}


def _enrich_thinking_step(node: str, state_update: dict) -> dict:
    """Return a thinking step dict, enriching with real state data where possible."""
    step = dict(_NODE_THINKING_LABELS.get(node, {"title": node, "desc": "Processing..."}))
    if node == "retrieve":
        docs = state_update.get("context_rows") or []
        step["desc"] = f"Found {len(docs)} relevant document{'s' if len(docs) != 1 else ''} from knowledge base."
    elif node == "route_intent":
        intent = state_update.get("intent")
        if intent:
            step["desc"] = f"Query classified as '{intent}' intent."
    elif node == "guardrail":
        coverage = state_update.get("coverage")
        if coverage:
            step["desc"] = f"Coverage assessed as '{coverage}'. Safety filters applied."
    return step


async def _legacy_stream_generate(
    payload: "QueryRequest",
    request: "Request",
    authorization: str | None,
    pool: Any,
    question: str,
):
    """
    SSE generator for the legacy RAG path.

    Yields:
      {"type": "status", "text": "..."}   — before retrieval / before generation
      {"type": "token",  "text": "..."}   — streamed answer tokens
      {"type": "result", "data": {...}}   — final full response
      {"type": "error",  "message": "..."} — on failure
    """
    request_started = time.perf_counter()
    try:
        import uuid as _uuid

        # ── Conversation / history setup ──────────────────────────────────────
        if payload.conversation_id:
            try:
                conversation_id = _uuid.UUID(payload.conversation_id)
            except ValueError:
                conversation_id = _uuid.uuid4()
        else:
            conversation_id = _uuid.uuid4()

        history_turns = (
            payload.history_turns
            if payload.history_turns is not None
            else max(0, int(settings.query_history_turns))
        )
        history_messages_limit = max(0, history_turns * 2)
        answer_style = payload.answer_style
        web_search_mode = _resolve_web_mode_for_legacy(payload.web_search_mode, payload.source_object_key)

        current_user_id = None
        user_profile: dict | None = None
        memory_profile = None
        history_messages: list[dict] = []
        rows: list[dict] = []
        retrieval_query = question

        # ── DB: auth + profile + history + retrieval ──────────────────────────
        yield f"data: {json.dumps({'type': 'status', 'text': 'Searching knowledge base...'})}\n\n"

        try:
            async with pool.acquire() as conn:
                if authorization:
                    session, _ = await get_active_session(conn, authorization)
                    current_user_id = session["user_id"]
                if current_user_id:
                    user_profile = await load_user_profile(conn, current_user_id)
                    try:
                        from app.agent.memory_loader import load_memory_profile
                        memory_profile = await load_memory_profile(conn, current_user_id)
                    except Exception:
                        memory_profile = None
                if user_profile and answer_style == "short_summary":
                    stored_style = user_profile.get("assistant_style") or "short_summary"
                    if stored_style in ("short_summary", "long_summary", "step_by_step"):
                        answer_style = stored_style

                await _ensure_conversation(conn, conversation_id, current_user_id)
                history_messages = await _load_recent_messages(conn, conversation_id, history_messages_limit)

                previous_user_questions = [
                    item["content"] for item in history_messages if item.get("role") == "user"
                ]
                if previous_user_questions:
                    retrieval_query = "\n".join(previous_user_questions + [question])

                if payload.source_object_key:
                    rows, _ = await file_scoped_keyword_search(
                        conn, retrieval_query, payload.top_k, payload.source_object_key
                    )
                else:
                    rows, _ = await personalized_hybrid_search(
                        conn, retrieval_query, payload.top_k, profile=user_profile
                    )
        except Exception as exc:
            yield f"data: {json.dumps({'type': 'error', 'message': str(exc)})}\n\n"
            return

        rows = _filter_non_dubai_rows(rows)

        # ── Stream the LLM answer token by token ─────────────────────────────
        yield f"data: {json.dumps({'type': 'status', 'text': 'Generating answer...'})}\n\n"

        answer_tokens: list[str] = []
        try:
            if not rows:
                gen = chat_direct_stream(question, history_messages, answer_style=answer_style, user_profile=user_profile)
            else:
                gen = chat_with_context_stream(question, rows, history_messages, answer_style=answer_style, user_profile=user_profile)

            async for token in gen:
                answer_tokens.append(token)
                yield f"data: {json.dumps({'type': 'token', 'text': token})}\n\n"
        except Exception as exc:
            yield f"data: {json.dumps({'type': 'error', 'message': f'LLM error: {exc}'})}\n\n"
            return

        answer = "".join(answer_tokens)

        # ── Post-processing (citations, coverage, guardrails) ─────────────────
        citations = build_citations(rows)
        coverage = assess_coverage(rows)
        if _is_off_topic_for_real_estate(question):
            coverage = "none"
        safe_notice = build_safe_notice(answer, coverage) if not payload.source_object_key else None
        answer, guardrail_notice = apply_guardrails(answer, citations, coverage)

        # Language translation
        user_lang = (user_profile or {}).get("language") or payload.language or "en"
        if user_lang != "en":
            try:
                answer = translate_answer(answer, user_lang)
            except Exception:
                pass

        action_cards = build_action_cards(
            question=question, answer=answer, intent="semantic",
            coverage=coverage, profile=user_profile,
        )

        suggested_questions: list[str] = []
        try:
            suggested_questions = suggest_followup_questions(
                question=question, answer=answer, context_rows=rows,
                history=history_messages, max_items=3,
                user_profile=user_profile, memory_profile=memory_profile,
            )
        except Exception:
            pass

        assistant_message_id: int | None = None
        widgets: list = []
        try:
            async with pool.acquire() as conn:
                assistant_message_id = await _store_turn(conn, conversation_id, question, answer)
                widgets = await build_chat_widgets(conn, question=question, source_object_key=payload.source_object_key)
        except Exception:
            pass

        # If no chart/ROI/trakheesi widget, try to build a table from retrieved rows
        if not widgets:
            try:
                if detect_table_request(question) or len(rows) >= 3:
                    tbl = build_table_widget(rows)
                    if tbl:
                        widgets = [tbl]
            except Exception:
                pass

        total_ms = (time.perf_counter() - request_started) * 1000.0

        result: dict = {
            "conversation_id": str(conversation_id),
            "assistant_message_id": assistant_message_id,
            "answer": answer,
            "answer_style": answer_style,
            "citations": citations,
            "coverage": coverage,
            "safe_notice": safe_notice,
            "guardrail_notice": guardrail_notice,
            "action_cards": action_cards,
            "suggested_questions": suggested_questions,
            "widgets": widgets,
            "timings_ms": {"total_ms": total_ms},
        }
        yield f"data: {json.dumps({'type': 'result', 'data': result})}\n\n"

    except Exception as exc:
        yield f"data: {json.dumps({'type': 'error', 'message': str(exc)})}\n\n"


@router.post("/stream")
async def query_knowledge_base_stream(
    payload: "QueryRequest",
    request: "Request",
    authorization: str | None = Header(default=None),
):
    """
    SSE streaming variant of POST /api/query.
    - Agent path: yields thinking steps then a final result event.
    - Legacy RAG path: yields status, then token-by-token answer, then a final result event.

    Event types:
      {"type": "status", "text": "..."}   — progress update before streaming starts
      {"type": "token",  "text": "..."}   — one streamed answer token
      {"type": "thinking", ...}            — agent thinking step (agent path only)
      {"type": "result", "data": {...}}   — final full QueryResponse payload
      {"type": "error",  "message": "..."} — unrecoverable error
    """
    import uuid as _uuid
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    question = payload.question or payload.query or ""
    if not question:
        raise HTTPException(status_code=422, detail="'question' or 'query' is required")

    # Route to the appropriate streaming generator
    use_agent = bool(payload.enable_agent) and not payload.source_object_key
    if not use_agent:
        return StreamingResponse(
            _legacy_stream_generate(payload, request, authorization, pool, question),
            media_type="text/event-stream",
        )

    from app.agent.graph import get_graph
    from app.agent.memory_loader import load_memory_profile

    async def generate():
        request_started = time.perf_counter()
        thread_id = str(_uuid.uuid4())

        if payload.conversation_id:
            try:
                conversation_id = _uuid.UUID(payload.conversation_id)
            except ValueError:
                conversation_id = _uuid.uuid4()
        else:
            conversation_id = _uuid.uuid4()

        current_user_id = None
        user_profile = None
        memory_profile = None
        history_messages: list[dict] = []

        history_turns = (
            payload.history_turns
            if payload.history_turns is not None
            else max(0, int(settings.query_history_turns))
        )
        history_messages_limit = max(0, history_turns * 2)
        answer_style = payload.answer_style
        web_search_mode = payload.web_search_mode or "auto"

        try:
            async with pool.acquire() as conn:
                if authorization:
                    session, _ = await get_active_session(conn, authorization)
                    current_user_id = session["user_id"]
                if current_user_id:
                    user_profile = await load_user_profile(conn, current_user_id)
                    memory_profile = await load_memory_profile(conn, current_user_id)
                if user_profile and answer_style == "short_summary":
                    stored_style = user_profile.get("assistant_style") or "short_summary"
                    if stored_style in ("short_summary", "long_summary", "step_by_step"):
                        answer_style = stored_style
                await _ensure_conversation(conn, conversation_id, current_user_id)
                history_messages = await _load_recent_messages(conn, conversation_id, history_messages_limit)
        except Exception as exc:
            yield f"data: {json.dumps({'type': 'error', 'message': str(exc)})}\n\n"
            return

        from app.agent.state import AgentState
        initial_state: AgentState = {
            "question": question,
            "conversation_id": str(conversation_id),
            "user_id": str(current_user_id) if current_user_id else None,
            "user_profile": user_profile,
            "memory_profile": memory_profile,
            "history": history_messages,
            "answer_style": answer_style,
            "top_k": payload.top_k,
            "thread_id": thread_id,
            "reasoning_trace": [],
            "timings_ms": {},
            "db_pool": pool,
            "web_search_mode": web_search_mode,
            "intent": "semantic",
            "context_rows": [],
            "analytics_payload": None,
            "counterfactual_questions": [],
            "counterfactual_contexts": [],
            "answer": "",
            "citations": [],
            "coverage": "none",
            "safe_notice": None,
            "guardrail_notice": None,
        }

        graph = get_graph()
        final_state: AgentState = initial_state
        reasoning_trace: list[str] = []

        # Stream node-by-node events
        try:
            async for chunk in graph.astream(initial_state):
                for node_name, state_update in chunk.items():
                    if node_name == "checkpoint_store":
                        continue  # internal, skip
                    if node_name in _NODE_THINKING_LABELS:
                        step = _enrich_thinking_step(node_name, state_update)
                        yield f"data: {json.dumps({'type': 'thinking', **step})}\n\n"
                    # Accumulate final state
                    if isinstance(state_update, dict):
                        final_state = {**final_state, **state_update}
                        if state_update.get("reasoning_trace"):
                            reasoning_trace = list(state_update["reasoning_trace"])
        except Exception as exc:
            yield f"data: {json.dumps({'type': 'error', 'message': str(exc)})}\n\n"
            return

        # Post-graph steps (follow-ups, widgets, persist, action cards)
        answer = final_state.get("answer", "")
        context_rows = final_state.get("context_rows") or []
        citations = final_state.get("citations") or []
        coverage = final_state.get("coverage", "none")
        safe_notice = final_state.get("safe_notice")
        guardrail_notice = final_state.get("guardrail_notice")
        analytics_payload = final_state.get("analytics_payload")
        agent_intent = final_state.get("intent", "semantic")
        timings_ms: dict = final_state.get("timings_ms") or {}

        suggested_questions: list[str] = []
        try:
            from app.ollama import suggest_followup_questions
            suggested_questions = suggest_followup_questions(
                question=question, answer=answer, context_rows=context_rows,
                history=history_messages, max_items=3,
                user_profile=user_profile, memory_profile=memory_profile,
            )
        except Exception:
            pass

        widgets: list = []
        try:
            async with pool.acquire() as conn:
                widgets = await build_chat_widgets(conn, question=question, source_object_key=None)
        except Exception:
            pass

        assistant_message_id: int | None = None
        try:
            async with pool.acquire() as conn:
                assistant_message_id = await _store_turn(conn, conversation_id, question, answer)
        except Exception:
            pass

        total_ms = (time.perf_counter() - request_started) * 1000.0
        timings_ms["agent_total_ms"] = total_ms

        action_cards = build_action_cards(
            question=question, answer=answer, intent=agent_intent,
            coverage=coverage, profile=user_profile,
        )

        result: dict = {
            "conversation_id": str(conversation_id),
            "assistant_message_id": assistant_message_id,
            "answer": answer,
            "answer_style": answer_style,
            "widgets": widgets,
            "suggested_questions": suggested_questions,
            "citations": citations,
            "coverage": coverage,
            "safe_notice": safe_notice,
            "guardrail_notice": guardrail_notice,
            "action_cards": action_cards,
            "agent_intent": agent_intent,
            "reasoning_trace": reasoning_trace if payload.include_reasoning_trace else [],
        }
        if analytics_payload:
            result["analytics_payload"] = analytics_payload
            result["trend_payload"] = analytics_payload

        yield f"data: {json.dumps({'type': 'result', 'data': result})}\n\n"

    return StreamingResponse(generate(), media_type="text/event-stream")


@router.post("")
async def query_knowledge_base(
    payload: QueryRequest,
    request: Request,
    authorization: str | None = Header(default=None),
):
    request_started = time.perf_counter()
    timings_ms: dict[str, float] = {}
    meta: dict[str, str | int] = {}
    question = payload.question or payload.query
    if question is None:
        raise HTTPException(
            status_code=422,
            detail="Request body must include either 'question' or 'query'.",
        )

    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="Database unavailable")

    # ------------------------------------------------------------------
    # Agentic path (LangGraph)
    # ------------------------------------------------------------------
    if payload.enable_agent and not payload.source_object_key:
        return await _run_agent_query(payload, request, authorization, pool)

    # ------------------------------------------------------------------
    # Legacy linear path (unchanged behaviour)
    # ------------------------------------------------------------------
    history_turns = (
        payload.history_turns
        if payload.history_turns is not None
        else max(0, int(settings.query_history_turns))
    )
    web_search_mode = _resolve_web_mode_for_legacy(payload.web_search_mode, payload.source_object_key)
    meta["web_search_mode"] = web_search_mode
    history_messages_limit = max(0, history_turns * 2)
    if payload.conversation_id:
        try:
            conversation_id = uuid.UUID(payload.conversation_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="conversation_id must be a valid UUID") from exc
    else:
        conversation_id = uuid.uuid4()

    history_messages: list[dict] = []
    retrieval_query = question
    answer_style = payload.answer_style
    file_scoped_no_rows = False
    file_sql_result: dict | None = None
    current_user_id: uuid.UUID | None = None
    user_profile: dict | None = None
    memory_profile: dict | None = None
    rows: list[dict] = []
    client_ip = request.client.host if request.client else "-"
    middleware_user_id = str(getattr(request.state, "user_id", "anonymous"))
    db_started_at = _utc_now_iso()
    db_started_perf = time.perf_counter()
    logger.info(
        "db_start endpoint=%s phase=%s started_at=%s conversation_id=%s client_ip=%s user_id=%s",
        "/api/query",
        "fetch_context",
        db_started_at,
        conversation_id,
        client_ip,
        middleware_user_id,
    )
    try:
        async with pool.acquire() as conn:
            if authorization:
                step_started = time.perf_counter()
                session, _ = await get_active_session(conn, authorization)
                timings_ms["db_auth_ms"] = (time.perf_counter() - step_started) * 1000.0
                current_user_id = session["user_id"]
                meta["is_authenticated"] = 1
            else:
                meta["is_authenticated"] = 0

            # Load user profile for personalization
            if current_user_id:
                step_started = time.perf_counter()
                user_profile = await load_user_profile(conn, current_user_id)
                timings_ms["db_load_profile_ms"] = (time.perf_counter() - step_started) * 1000.0
                try:
                    from app.agent.memory_loader import load_memory_profile

                    step_started = time.perf_counter()
                    memory_profile = await load_memory_profile(conn, current_user_id)
                    timings_ms["db_load_memory_profile_ms"] = (
                        time.perf_counter() - step_started
                    ) * 1000.0
                except Exception:
                    # Memory profile is optional for legacy flow; ignore load failures.
                    memory_profile = None

            # Override answer_style from profile if user sent default
            if user_profile and answer_style == "short_summary":
                stored_style = user_profile.get("assistant_style") or "short_summary"
                if stored_style in ("short_summary", "long_summary", "step_by_step"):
                    answer_style = stored_style
                    meta["style_source"] = "profile"

            step_started = time.perf_counter()
            await _ensure_conversation(conn, conversation_id, current_user_id)
            timings_ms["db_ensure_conversation_ms"] = (time.perf_counter() - step_started) * 1000.0

            step_started = time.perf_counter()
            history_messages = await _load_recent_messages(conn, conversation_id, history_messages_limit)
            timings_ms["db_load_history_ms"] = (time.perf_counter() - step_started) * 1000.0
            previous_user_questions = [
                item["content"] for item in history_messages if item.get("role") == "user"
            ]
            if previous_user_questions:
                retrieval_query = "\n".join(previous_user_questions + [question])

            # BE-RAG-02: Query rewriting for improved retrieval
            if settings.query_rewriter_enabled and not payload.source_object_key:
                rewrite_started = time.perf_counter()
                retrieval_query, rewriter_timings = rewrite_query(
                    retrieval_query, history=history_messages
                )
                timings_ms["query_rewriter_ms"] = (time.perf_counter() - rewrite_started) * 1000.0
                timings_ms.update(rewriter_timings)
                meta["query_rewritten"] = 1

            step_started = time.perf_counter()
            if payload.source_object_key:
                sql_router_started = time.perf_counter()
                file_sql_result = await _run_file_sql_analytics(
                    conn,
                    payload.source_object_key,
                    question,
                    payload.top_k,
                )
                timings_ms["file_sql_router_ms"] = (time.perf_counter() - sql_router_started) * 1000.0
                if file_sql_result is not None:
                    rows = list(file_sql_result.get("context_rows") or [])
                    retrieval_timings = dict(file_sql_result.get("timings_ms") or {})
                    timings_ms["file_search_wrapper_ms"] = (time.perf_counter() - step_started) * 1000.0
                    meta["file_sql_route"] = str(file_sql_result.get("route") or "file_sql")
                else:
                    rows, retrieval_timings = await file_scoped_keyword_search(
                        conn,
                        retrieval_query,
                        payload.top_k,
                        payload.source_object_key,
                    )
                    timings_ms["file_search_wrapper_ms"] = (time.perf_counter() - step_started) * 1000.0
            else:
                rows, retrieval_timings = await personalized_hybrid_search(
                    conn, retrieval_query, payload.top_k, profile=user_profile
                )
                timings_ms["hybrid_search_wrapper_ms"] = (time.perf_counter() - step_started) * 1000.0
            timings_ms.update(retrieval_timings)
        db_ended_at = _utc_now_iso()
        db_duration_ms = (time.perf_counter() - db_started_perf) * 1000.0
        logger.info(
            "db_done endpoint=%s phase=%s started_at=%s ended_at=%s duration_ms=%.2f conversation_id=%s client_ip=%s user_id=%s",
            "/api/query",
            "fetch_context",
            db_started_at,
            db_ended_at,
            db_duration_ms,
            conversation_id,
            client_ip,
            str(current_user_id or middleware_user_id),
        )
        _log_handoff(
            phase="db_retrieval",
            started_at=db_started_at,
            started_perf=db_started_perf,
            question=question,
            destination="legacy_query_context_rows",
            rows=rows,
            extra={
                "conversation_id": str(conversation_id),
                "source_object_key": payload.source_object_key or "",
                "history_messages": len(history_messages),
            },
        )
    except asyncpg.PostgresError as exc:
        logger.exception("query_failed_db conversation_id=%s", conversation_id)
        raise HTTPException(status_code=503, detail=f"Database query failed: {exc}") from exc
    except (APIConnectionError, APIStatusError):
        # Degrade gracefully: skip retrieval and continue with direct chat fallback path.
        rows = []
        meta["retrieval_fallback"] = "embedding_or_search_error"

    if payload.source_object_key:
        web_hits: list[dict] = []
        if file_sql_result is not None:
            meta["web_hits"] = 0
            meta["retrieval_mode"] = str(file_sql_result.get("route") or "file_sql_analytics")
        else:
            should_search_web = web_search_mode == "on" or (
                web_search_mode == "auto" and _should_augment_with_web(question)
            )
            if should_search_web:
                web_started = time.perf_counter()
                web_started_at = _utc_now_iso()
                web_hits, web_retry_meta = _search_web_with_recency_retry(
                    question,
                    max_results=3,
                    max_age_days=30,
                )
                timings_ms["web_search_ms"] = (time.perf_counter() - web_started) * 1000.0
                if bool(web_retry_meta.get("web_recency_retry")):
                    meta["web_recency_retry"] = 1
                    meta["web_recency_retry_hits"] = int(web_retry_meta.get("web_recency_retry_hits") or 0)
                meta["web_search_attempts"] = int(web_retry_meta.get("web_attempts") or 0)
                meta["web_search_attempt_target"] = int(web_retry_meta.get("web_attempt_target") or settings.web_search_attempts)
                rows = _merge_hybrid_and_web_rows(rows, web_hits, payload.top_k)
                meta["web_hits"] = len(web_hits)
                meta["retrieval_mode"] = "file_plus_web" if web_hits else "file_keyword_only"
                _log_handoff(
                    phase="web_merge",
                    started_at=web_started_at,
                    started_perf=web_started,
                    question=question,
                    destination="legacy_query_rows_after_web_merge",
                    rows=rows,
                    extra={"web_hits": len(web_hits), "retrieval_mode": meta["retrieval_mode"]},
                )
            else:
                meta["web_hits"] = 0
                meta["retrieval_mode"] = "file_keyword_only"
    else:
        # Also trigger web search when RAG returned nothing and mode is not off
        _no_rag_rows = not rows
        should_search_web = (
            not _is_off_topic_for_real_estate(question)
            and (web_search_mode == "on" or (
                web_search_mode == "auto" and (
                    _should_augment_with_web(question) or _no_rag_rows
                )
            ))
        )
        if should_search_web:
            web_started = time.perf_counter()
            web_started_at = _utc_now_iso()
            web_hits, web_retry_meta = _search_web_with_recency_retry(
                question,
                max_results=3,
                max_age_days=30,
            )
            timings_ms["web_search_ms"] = (time.perf_counter() - web_started) * 1000.0
            if bool(web_retry_meta.get("web_recency_retry")):
                meta["web_recency_retry"] = 1
                meta["web_recency_retry_hits"] = int(web_retry_meta.get("web_recency_retry_hits") or 0)
            meta["web_search_attempts"] = int(web_retry_meta.get("web_attempts") or 0)
            meta["web_search_attempt_target"] = int(web_retry_meta.get("web_attempt_target") or settings.web_search_attempts)
            rows = _merge_hybrid_and_web_rows(rows, web_hits, payload.top_k)
            meta["web_hits"] = len(web_hits)
            meta["retrieval_mode"] = "hybrid_plus_web" if web_hits else "hybrid_only"
            _log_handoff(
                phase="web_merge",
                started_at=web_started_at,
                started_perf=web_started,
                question=question,
                destination="legacy_query_rows_after_web_merge",
                rows=rows,
                extra={"web_hits": len(web_hits), "retrieval_mode": meta["retrieval_mode"]},
            )
        else:
            web_hits = []
            meta["web_hits"] = 0
            meta["retrieval_mode"] = "hybrid_only"

    # Filter out non-Dubai documents to enforce Dubai-only mode
    rows = _filter_non_dubai_rows(rows)

    # If the user is asking to chart/reformat data already in the conversation
    # (e.g. "create a line chart based on the above data"), discard the freshly
    # retrieved RAG rows so the LLM uses conversation history instead of
    # irrelevant new context that causes confusion.
    if not payload.source_object_key and is_history_chart_request(question):
        rows = []
        meta["retrieval_mode"] = "history_reformat_chart"

    if file_sql_result is not None:
        answer = str(file_sql_result.get("answer") or "")
        meta["chat_path"] = "file_sql_analytics"
    else:
        try:
            chat_started = time.perf_counter()
            chat_started_at = _utc_now_iso()
            if not rows:
                if payload.source_object_key:
                    answer = (
                        "I could not find indexed content for this uploaded file yet. "
                        "Please wait for ingestion to finish via "
                        "GET /api/files/status?source_object_key=... and try again."
                    )
                    file_scoped_no_rows = True
                    meta["chat_path"] = "file_scoped_no_rows"
                else:
                    _log_handoff(
                        phase="llm_input_prepare",
                        started_at=chat_started_at,
                        started_perf=chat_started,
                        question=question,
                        destination="chat_direct",
                        rows=[],
                        extra={"history_messages": len(history_messages), "answer_style": answer_style},
                    )
                    answer = chat_direct(question, history_messages, answer_style=answer_style, user_profile=user_profile)
                    meta["chat_path"] = "direct_no_rows"
            else:
                if payload.source_object_key:
                    if _rows_include_web_context(rows):
                        _log_handoff(
                            phase="llm_input_prepare",
                            started_at=chat_started_at,
                            started_perf=chat_started,
                            question=question,
                            destination="chat_with_file_and_web_context",
                            rows=rows,
                            extra={"history_messages": len(history_messages), "answer_style": answer_style},
                        )
                        answer = chat_with_file_and_web_context(
                            question,
                            rows,
                            history_messages,
                            answer_style=answer_style,
                        )
                        meta["chat_path"] = "with_file_and_web_context"
                        if _looks_like_context_insufficient(answer):
                            answer = (
                                "I cannot answer confidently from the provided file and web context. "
                                "Please verify current information with authoritative live sources."
                            )
                            meta["chat_path"] = "with_file_and_web_context_insufficient"
                    else:
                        _log_handoff(
                            phase="llm_input_prepare",
                            started_at=chat_started_at,
                            started_perf=chat_started,
                            question=question,
                            destination="chat_with_file_context",
                            rows=rows,
                            extra={"history_messages": len(history_messages), "answer_style": answer_style},
                        )
                        answer = chat_with_file_context(
                            question,
                            rows,
                            history_messages,
                            answer_style=answer_style,
                        )
                        meta["chat_path"] = "with_file_context"
                        if _looks_like_context_insufficient(answer):
                            answer = (
                                "I cannot answer confidently from the selected file context. "
                                "Please ask using available columns, filters, or aggregations."
                            )
                            meta["chat_path"] = "with_file_context_insufficient"
                else:
                    _log_handoff(
                        phase="llm_input_prepare",
                        started_at=chat_started_at,
                        started_perf=chat_started,
                        question=question,
                        destination="chat_with_context",
                        rows=rows,
                        extra={"history_messages": len(history_messages), "answer_style": answer_style},
                    )
                    answer = chat_with_context(
                        question,
                        rows,
                        history_messages,
                        answer_style=answer_style,
                        user_profile=user_profile,
                    )
                    meta["chat_path"] = "with_context"
                    if _looks_like_context_insufficient(answer):
                        second_chat_started = time.perf_counter()
                        answer = chat_direct(question, history_messages, answer_style=answer_style, user_profile=user_profile)
                        timings_ms["ollama_chat_retry_direct_ms"] = (
                            time.perf_counter() - second_chat_started
                        ) * 1000.0
                        meta["chat_path"] = "with_context_then_direct"
            timings_ms["ollama_chat_ms"] = (time.perf_counter() - chat_started) * 1000.0
        except APIConnectionError:
            if payload.source_object_key:
                answer = (
                    "File answer generation is temporarily unavailable. "
                    "Please retry your question in a few moments."
                )
                meta["chat_path"] = "file_mode_api_connection_error"
            else:
                answer, fallback_meta = _fallback_answer_when_chat_unavailable(
                    question,
                    rows,
                    web_hits=web_hits,
                    web_ms=float(timings_ms.get("web_search_ms", 0.0)),
                )
                timings_ms["google_fallback_ms"] = float(fallback_meta.get("google_search_ms", 0.0))
                meta["fallback_source"] = str(fallback_meta.get("fallback_source", "unknown"))
                meta["google_hits"] = int(fallback_meta.get("google_hits", 0))
                meta["chat_path"] = "fallback_api_connection_error"
        except APIStatusError as exc:
            if _looks_like_prompt_too_large_error(exc):
                chat_retry_started = time.perf_counter()
                try:
                    if payload.source_object_key:
                        if _rows_include_web_context(rows):
                            answer = chat_with_file_and_web_context(
                                question,
                                rows,
                                history_messages[-2:],
                                answer_style=answer_style,
                            )
                        else:
                            answer = chat_with_file_context(
                                question,
                                rows,
                                history_messages[-2:],
                                answer_style=answer_style,
                            )
                        timings_ms["ollama_chat_retry_short_history_ms"] = (
                            time.perf_counter() - chat_retry_started
                        ) * 1000.0
                        meta["chat_path"] = (
                            "retry_file_and_web_context_short_history_after_status_error"
                            if _rows_include_web_context(rows)
                            else "retry_file_context_short_history_after_status_error"
                        )
                    else:
                        answer = chat_direct(
                            question,
                            history_messages[-2:],
                            answer_style=answer_style,
                            user_profile=user_profile,
                        )
                        timings_ms["ollama_chat_retry_short_history_ms"] = (
                            time.perf_counter() - chat_retry_started
                        ) * 1000.0
                        meta["chat_path"] = "retry_short_history_after_status_error"
                except (APIConnectionError, APIStatusError):
                    if payload.source_object_key:
                        answer = (
                            "File answer generation is temporarily unavailable. "
                            "Please retry your question in a few moments."
                        )
                        meta["chat_path"] = "file_mode_fallback_after_retry_short_history_failed"
                    else:
                        answer, fallback_meta = _fallback_answer_when_chat_unavailable(
                            question,
                            rows,
                            web_hits=web_hits,
                            web_ms=float(timings_ms.get("web_search_ms", 0.0)),
                        )
                        timings_ms["google_fallback_ms"] = float(fallback_meta.get("google_search_ms", 0.0))
                        meta["fallback_source"] = str(fallback_meta.get("fallback_source", "unknown"))
                        meta["google_hits"] = int(fallback_meta.get("google_hits", 0))
                        meta["chat_path"] = "fallback_after_retry_short_history_failed"
            else:
                if payload.source_object_key:
                    answer = (
                        "File answer generation is temporarily unavailable. "
                        "Please retry your question in a few moments."
                    )
                    meta["chat_path"] = "file_mode_fallback_api_status_error"
                else:
                    answer, fallback_meta = _fallback_answer_when_chat_unavailable(
                        question,
                        rows,
                        web_hits=web_hits,
                        web_ms=float(timings_ms.get("web_search_ms", 0.0)),
                    )
                    timings_ms["google_fallback_ms"] = float(fallback_meta.get("google_search_ms", 0.0))
                    meta["fallback_source"] = str(fallback_meta.get("fallback_source", "unknown"))
                    meta["google_hits"] = int(fallback_meta.get("google_hits", 0))
                    meta["chat_path"] = "fallback_api_status_error"
        except Exception as exc:
            if _is_quota_error(exc):
                answer = _quota_error_message(exc)
                meta["chat_path"] = "quota_exceeded"
            else:
                raise

    # Build citation contract
    if file_sql_result is not None:
        citations = list(file_sql_result.get("citations") or build_citations(rows))
        coverage = str(file_sql_result.get("coverage") or assess_coverage(rows))
        safe_notice = None
        guardrail_notice = None
    elif file_scoped_no_rows:
        citations = []
        coverage = "none"
        safe_notice = None
        guardrail_notice = None
    elif payload.source_object_key:
        citations = build_citations(rows)
        coverage = assess_coverage(rows)
        safe_notice = None
        answer, guardrail_notice = apply_guardrails(answer, citations, coverage)
        if guardrail_notice:
            meta["guardrail_notice"] = guardrail_notice
    else:
        citations = build_citations(rows)
        coverage = assess_coverage(rows)
        # Off-topic queries have no real coverage regardless of retrieved rows
        if _is_off_topic_for_real_estate(question):
            coverage = "none"
        safe_notice = build_safe_notice(answer, coverage)

        # Apply guardrails
        answer, guardrail_notice = apply_guardrails(answer, citations, coverage)
        if guardrail_notice:
            meta["guardrail_notice"] = guardrail_notice

    guard_eval = _evaluate_freshness_guard(question, answer, citations, max_age_days=30)

    if bool(guard_eval.get("triggered")) and web_search_mode != "off" and not file_scoped_no_rows:
        retry_started = time.perf_counter()
        retry_web_hits, retry_web_meta = search_web_multi(
            question,
            max_results=3,
            attempts=settings.web_search_attempts,
            recency_days=30,
        )
        timings_ms["web_search_retry_ms"] = (time.perf_counter() - retry_started) * 1000.0
        meta["web_search_retry_hits"] = len(retry_web_hits)
        meta["web_search_retry_attempts"] = int(retry_web_meta.get("web_attempts", 0))

        if retry_web_hits:
            retry_rows = _merge_hybrid_and_web_rows(rows, retry_web_hits, payload.top_k)
            if retry_rows:
                try:
                    if payload.source_object_key:
                        if _rows_include_web_context(retry_rows):
                            retry_answer = chat_with_file_and_web_context(
                                question,
                                retry_rows,
                                history_messages,
                                answer_style=answer_style,
                            )
                        else:
                            retry_answer = chat_with_file_context(
                                question,
                                retry_rows,
                                history_messages,
                                answer_style=answer_style,
                            )
                        retry_safe_notice = None
                    else:
                        retry_answer = chat_with_context(
                            question,
                            retry_rows,
                            history_messages,
                            answer_style=answer_style,
                            user_profile=user_profile,
                        )
                        retry_safe_notice = build_safe_notice(retry_answer, assess_coverage(retry_rows))

                    retry_citations = build_citations(retry_rows)
                    retry_coverage = assess_coverage(retry_rows)
                    retry_answer, retry_guardrail_notice = apply_guardrails(
                        retry_answer,
                        retry_citations,
                        retry_coverage,
                    )
                    retry_guard_eval = _evaluate_freshness_guard(
                        question,
                        retry_answer,
                        retry_citations,
                        max_age_days=30,
                    )

                    if not bool(retry_guard_eval.get("triggered")):
                        rows = retry_rows
                        citations = retry_citations
                        coverage = retry_coverage
                        answer = retry_answer
                        safe_notice = retry_safe_notice
                        guard_eval = retry_guard_eval
                        meta["retrieval_mode"] = str(meta.get("retrieval_mode") or "") + "_recency_retry"
                        meta["web_hits"] = len(retry_web_hits)
                        if retry_guardrail_notice:
                            meta["guardrail_notice"] = retry_guardrail_notice
                except (APIConnectionError, APIStatusError):
                    pass

    answer, freshness_guard_notice = _enforce_freshness_verdict_guard(question, answer, citations)
    if freshness_guard_notice:
        meta["guardrail_notice"] = freshness_guard_notice
        safe_notice = (
            "A final verdict was withheld because recent web evidence (last 30 days) "
            "was not available in the retrieved context."
        )
        guard_eval = _evaluate_freshness_guard(question, answer, citations, max_age_days=30)

    meta["freshness_guard_triggered"] = int(bool(guard_eval.get("triggered")))
    meta["freshness_guard_reason"] = str(guard_eval.get("reason") or "none")
    meta["recent_web_citations_count"] = int(guard_eval.get("recent_web_citations_count") or 0)

    # BE-QUERY-19: Translate answer when user's language is not English
    user_lang = (user_profile or {}).get("language") or "en"
    if user_lang != "en":
        translate_started = time.perf_counter()
        answer = translate_answer(answer, user_lang)
        timings_ms["translate_ms"] = (time.perf_counter() - translate_started) * 1000.0

    suggested_questions: list[str] = []
    if file_sql_result is None and not file_scoped_no_rows and not payload.source_object_key:
        try:
            suggest_started = time.perf_counter()
            suggested_questions = suggest_followup_questions(
                question=question,
                answer=answer,
                context_rows=rows,
                history=history_messages,
                max_items=3,
                user_profile=user_profile,
                memory_profile=memory_profile,
            )
            timings_ms["ollama_suggest_ms"] = (time.perf_counter() - suggest_started) * 1000.0
        except Exception as _e:
            logging.warning("suggest_followup_questions failed: %s", _e, exc_info=True)
            suggested_questions = []
            meta["suggestions_fallback"] = "disabled_due_to_api_error"

    try:
        widgets_started_at = _utc_now_iso()
        widgets_started_perf = time.perf_counter()
        async with pool.acquire() as conn:
            widgets = await build_chat_widgets(
                conn,
                question=question,
                source_object_key=payload.source_object_key,
            )
        _log_handoff(
            phase="widget_build",
            started_at=widgets_started_at,
            started_perf=widgets_started_perf,
            question=question,
            destination="query_response_widgets",
            rows=rows,
            extra={"widgets_count": len(widgets)},
        )
    except Exception:
        widgets = []

    if not widgets:
        try:
            if detect_table_request(question) or len(rows) >= 3:
                tbl = build_table_widget(rows)
                if tbl:
                    widgets = [tbl]
        except Exception:
            pass

    assistant_message_id: int | None = None
    db_store_started_at = _utc_now_iso()
    db_store_started_perf = time.perf_counter()
    logger.info(
        "db_start endpoint=%s phase=%s started_at=%s conversation_id=%s client_ip=%s user_id=%s",
        "/api/query",
        "store_turn",
        db_store_started_at,
        conversation_id,
        client_ip,
        str(current_user_id or middleware_user_id),
    )
    try:
        store_started = time.perf_counter()
        async with pool.acquire() as conn:
            assistant_message_id = await _store_turn(conn, conversation_id, question, answer)
        timings_ms["db_store_turn_ms"] = (time.perf_counter() - store_started) * 1000.0
        db_store_ended_at = _utc_now_iso()
        db_store_duration_ms = (time.perf_counter() - db_store_started_perf) * 1000.0
        logger.info(
            "db_done endpoint=%s phase=%s started_at=%s ended_at=%s duration_ms=%.2f conversation_id=%s client_ip=%s user_id=%s",
            "/api/query",
            "store_turn",
            db_store_started_at,
            db_store_ended_at,
            db_store_duration_ms,
            conversation_id,
            client_ip,
            str(current_user_id or middleware_user_id),
        )
    except asyncpg.PostgresError as exc:
        logger.exception("query_failed_store conversation_id=%s", conversation_id)
        raise HTTPException(status_code=503, detail=f"Failed to persist conversation: {exc}") from exc

    total_ms = (time.perf_counter() - request_started) * 1000.0
    timings_ms["query_total_ms"] = total_ms
    timings_text = " ".join(f"{k}={v:.2f}" for k, v in sorted(timings_ms.items()))
    meta_text = " ".join(f"{k}={v}" for k, v in sorted(meta.items()))
    logger.info(
        "query_timing conversation_id=%s top_k=%s rows=%s history_turns=%s question_chars=%s %s %s",
        conversation_id,
        payload.top_k,
        len(rows),
        history_turns,
        len(question),
        timings_text,
        meta_text,
    )

    # BE-QUERY-17: generate backend action cards
    action_cards = build_action_cards(
        question=question,
        answer=answer,
        intent=meta.get("retrieval_mode"),
        coverage=coverage,
        profile=user_profile,
    )

    # BE-OBS-01: Record observability event
    user_lang = (user_profile or {}).get("language") or "en"
    metrics.record(QueryEvent(
        timestamp=time.time(),
        question_len=len(question),
        retrieval_ms=float(timings_ms.get("hybrid_search_wrapper_ms", timings_ms.get("file_search_wrapper_ms", 0.0))),
        reranker_ms=float(timings_ms.get("reranker_ms", 0.0)),
        rewriter_ms=float(timings_ms.get("query_rewriter_ms", 0.0)),
        llm_ms=float(timings_ms.get("ollama_chat_ms", 0.0)),
        total_ms=total_ms,
        coverage=coverage,
        citation_count=len(citations),
        safe_notice_shown=safe_notice is not None and len(safe_notice) > 0,
        action_card_count=len(action_cards),
        retrieval_count=len(rows),
        web_hits=int(meta.get("web_hits", 0)),
        user_language=user_lang,
        answer_style=answer_style,
        reranker_used=bool(timings_ms.get("reranker_ms")),
        rewriter_used=bool(meta.get("query_rewritten")),
    ))

    return {
        "conversation_id": str(conversation_id),
        "assistant_message_id": assistant_message_id,
        "answer": answer,
        "answer_style": answer_style,
        "widgets": widgets,
        "suggested_questions": suggested_questions,
        "citations": citations,
        "coverage": coverage,
        "safe_notice": safe_notice,
        "guardrail_notice": meta.get("guardrail_notice"),
        "action_cards": action_cards,
        "matches": rows,
        "retrieval_mode": meta.get("retrieval_mode"),
        "web_hits": meta.get("web_hits"),
        "web_search_mode": web_search_mode,
        "recent_web_citations_count": meta.get("recent_web_citations_count", 0),
        "freshness_guard_triggered": bool(meta.get("freshness_guard_triggered", 0)),
        "freshness_guard_reason": meta.get("freshness_guard_reason"),
        "web_search_retry_hits": meta.get("web_search_retry_hits", 0),
        "web_search_attempts": meta.get("web_search_attempts", 0),
        "web_search_attempt_target": meta.get("web_search_attempt_target", settings.web_search_attempts),
    }
