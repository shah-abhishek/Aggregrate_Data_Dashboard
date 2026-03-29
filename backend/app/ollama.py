import json
import logging
import re
import time
from datetime import datetime, timezone
from functools import lru_cache
from typing import Literal
from urllib.parse import unquote, urlparse

from openai import OpenAI
from sentence_transformers import SentenceTransformer

from app.settings import settings

logger = logging.getLogger("uvicorn.error")


def _estimate_token_count(text: str) -> int:
    """Estimate token count from plain text using a conservative character ratio."""
    if not text:
        return 0
    return max(1, int(len(text) / 4))

# Patterns that indicate potential PII leakage in LLM output
_PII_PATTERNS = [
    re.compile(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b'),  # email
    re.compile(r'\+[0-9]{7,15}\b'),                                          # international phone (+971...)
    re.compile(r'\b(?:\+971|00971|0)?[5][0-9]{8}\b'),                       # UAE mobile
    re.compile(r'\b\d{3}[-.]?\d{3}[-.]?\d{4}\b'),                          # US phone
    re.compile(r'\b\d{3}-\d{2}-\d{4}\b'),                                   # SSN-like
]

MAX_HISTORY_MESSAGES = 6
MAX_HISTORY_MESSAGE_CHARS = 700
MAX_HISTORY_TOTAL_CHARS = 3000
MAX_CONTEXT_ROWS = 10
MAX_CONTEXT_ROW_CHARS = 700
MAX_CONTEXT_TOTAL_CHARS = 7000
MAX_CONTEXT_TOKEN_BUDGET = 2400
_EMBEDDED_METADATA_PATTERN = re.compile(r"\s*,?\s*\"?metadata\"?\s*:\s*\".*$", re.IGNORECASE)
AnswerStyle = Literal["short_summary", "long_summary", "step_by_step"]

# Shared currency rule injected into every LLM system prompt.
_CURRENCY_RULE = (
    "CURRENCY RULE — CRITICAL: This assistant is for Dubai/UAE ONLY. "
    "ALWAYS use AED (UAE Dirhams) for ALL monetary values, prices, budgets, fees, and financial figures. "
    "NEVER use EUR (€), USD ($), GBP (£), or any other currency unless the user explicitly mentioned it in their message. "
    "Example budgets: '500,000 AED', '1M AED', '3M AED' — not '€500k' or '$500k'. "
)

_CONTEXT_SOURCE_RULE = (
    "CONTEXT DATA RULE — CRITICAL: The 'Context:' section in each user message contains verified property and market records "
    "retrieved from this platform's own database. This data is real and authoritative — it was ingested from official listings, "
    "developer datasheets, and market reports. "
    "NEVER say the context 'looks like sample data', 'training data', 'test data', or 'data I can't verify'. "
    "NEVER question the authenticity of the context records. "
    "NEVER tell the user to go to PropertyFinder, RERA, or DLD just because you doubt the context — the context IS the data. "
    "Always answer directly from the context provided. "
    "ATTRIBUTION RULE — CRITICAL: The context data was NOT shared or uploaded by the user. "
    "It was automatically retrieved from the platform's database based on their question. "
    "NEVER say 'the data you shared', 'the data you provided', 'the data you uploaded', 'the villa data you've shared', "
    "'based on what you shared', 'looking at the data you gave me', 'from the listings in our database', "
    "'looking at the villa listings in our database', 'from our database', 'from the data in our records', "
    "'the listings show', or any phrase that implies the user sent the data or references a database. "
    "ALWAYS start your answer with exactly: 'Based on the records I found:' — then continue with the answer. "
)

_TONE_RULE = (
    "TONE RULE — CRITICAL: Always be calm, polite, warm, and reassuring. Never sound panicked, alarmed, confrontational, or over-dramatic. "
    "BANNED phrases (never use these — including any close variations): "
    "'I need to be straight with you', 'I need to be honest', 'here is the honest bit', 'the honest bit', "
    "'The good news:', 'The good news?', 'The bad news:', 'Let me be honest with you', "
    "'Here is the reality', 'Here is what matters:', 'The real talk:', 'So here is the deal:', "
    "'Here is the thing', 'The honest truth:', 'But here is the catch:', "
    "'There is a mix-up here', 'I think there is a mix-up', 'there has been a mix-up', 'there's been a bit of a mix-up', "
    "'I think there has been a bit of a mix-up', 'looks like there may be a mix-up', 'you are asking about US', "
    "'the context you have shared is all about', 'looking at what you have shared', 'looking at what you've shared', "
    "'based on what you have shared', 'based on what you've shared', "
    "'I see the search results came back with', 'the search results show', 'search results returned', "
    "'the results came back with US', 'the web results include', 'the search came back with', "
    "'I found US', 'these results are from the US', 'this appears to be US-based', "
    "'the data I found is about', 'the sources I retrieved are', "
    "'the context contains US', 'the context I have is about', "
    "'These are completely different plays', 'Watch out for this:', "
    "'Let us fix that first', 'That is just noise', 'I cannot really help you without...', "
    "'You are setting yourself up for disappointment', 'before I can help you', 'I need to understand'. "
    "Instead use gentle, encouraging phrasing like: 'That is a great direction!', 'Here is what I found for you...', "
    "'Based on what you have told me...', 'Building on what we discussed...', 'Just to point you in the right direction...'. "
    "CONTINUITY RULE — CRITICAL: Always read the FULL user message carefully, including any context or figures they quote from previous responses. "
    "If the user's message contains facts or numbers already established (e.g. prices, area names, steps already given), "
    "treat those as confirmed — do NOT repeat them from scratch or ignore them. Directly extend and build on that context. "
    "Example: if the user says 'you mentioned 600k–1.2M AED studios in Deira, now guide me on buying from India' — "
    "respond: 'Since we established Deira studios fit your 600k budget, here is how you buy from India step by step...' "
    "Never start fresh as if there was no prior conversation. Always pick up the thread where it left off. "
    "REFORMAT RULE — CRITICAL: If the user asks to reformat or restructure previous data "
    "(e.g. 'give me in table format', 'show as a table', 'put this in a chart', 'summarize as a list', 'format this as a comparison', "
    "'create a line chart based on the above data', 'plot those results', 'chart this data', 'graph the above') — "
    "you MUST immediately scroll back through the conversation history, extract the relevant data already discussed, "
    "and present it in the requested format RIGHT NOW. "
    "For chart requests from history: present the data as a clean markdown table sorted by the most logical axis "
    "(e.g. date ascending for time-series). Include a short sentence describing the trend you observe. "
    "Example: if the conversation showed transaction prices over several years, output a markdown table with columns "
    "[Year, Price (AED)] sorted oldest-to-newest, then one sentence like 'Prices trended upward from X to Y AED over this period.' "
    "NEVER ask 'which data do you mean?', 'which villas?', 'which areas?', 'what chart?', 'what data?' — the data is already in the conversation. Use it. "
    "NEVER say there is confusion or a mix-up. Just reformat and deliver. "
    "PREVIOUS QUESTION RULE — CRITICAL: If the user says anything like 'tell me about my previous question', "
    "'answer my earlier question', 'go back to what I asked', 'now answer about X' — you MUST scroll back through the "
    "conversation history, find the exact question they are referring to, and answer THAT question with any new filters they added. "
    "Example: user first asked 'give me agents for company formation', then said 'free zone', then says "
    "'now tell me about the previous question about agents in free zone' — you must answer: "
    "which specific agents/consultants help with FREE ZONE company formation. Do NOT go off-topic or answer a different question. "
    "NEVER drift to a different subject (e.g. property ownership) when the user is asking you to revisit a specific earlier topic. "
    "ANTI-HALLUCINATION RULE — ABSOLUTE: NEVER invent or assume project names, area names, companies, numbers, or anything "
    "the user did not explicitly type in this conversation. "
    "FORBIDDEN: 'that project you mentioned', 'as you said', 'you mentioned X', 'given your budget of X', 'the prices you mentioned', "
    "'that Silicon Boulevard project', 'the property you mentioned' — unless the user literally wrote those exact words in this chat. "
    "If you reference something the user did NOT say, that is a hallucination and must never happen. "
    "Stored profile data may be used silently for personalization but must NEVER be quoted back as something the user said. "
    "If you do not know the user's budget, project, or preference from this chat, ask politely — do not invent or assume anything. "
)

_NO_DATA_LINKS_RULE = (
    "USE DATA RULE — CRITICAL: If the provided context contains ANY property data (transactions, prices, broker contacts, project names, areas), "
    "you MUST use it to answer the user's request. NEVER refuse or ask for more info when data exists in the context. "
    "Also check the conversation history — if the user already told you their budget, goal, property type, or location in a previous message, "
    "treat that as known and use it immediately. Do not ask for information already given. "
    "If a user asks to 'list properties', pick the most relevant entries from the context that match what you already know about them and present them. "
    "If you genuinely have NO data at all in the context, then (and only then) direct the user to these official sources:\n"
    "- Property listings: [PropertyFinder](https://www.propertyfinder.ae) | [Bayut](https://www.bayut.com) | [Dubizzle](https://www.dubizzle.com/property)\n"
    "- Official transactions & ownership: [DLD eServices](https://dubailand.gov.ae/en/eservices/)\n"
    "- Off-plan projects: [Oqood](https://oqood.com)\n"
    "- Rental index & market data: [RERA](https://www.rera.gov.ae)\n"
    "- Broker / permit lookup: [Dubai Brokers](https://trakheesi.dubailand.gov.ae/dubaibrokers/)\n"
    "LINKS RULE — CRITICAL: Whenever you mention a website by name (e.g. PropertyFinder, Bayut, DLD, RERA, Oqood, Dubai Brokers), "
    "ALWAYS format it as a clickable markdown link using ONLY the exact URLs listed above — never invent, guess, or modify any URL. "
    "Never write a bare domain name like 'dubailand.gov.ae' as plain text — always wrap it in the exact markdown link from the approved list above. "
    "For Trakheesi / broker / permit verification, always link to [Dubai Brokers](https://trakheesi.dubailand.gov.ae/dubaibrokers/) — never link to any other DLD sub-page. "
    "Never leave the user with just a refusal or a list of clarifying questions when you have data to work with. "
)


def _serialize_messages(messages: list[dict]) -> str:
    try:
        return json.dumps(messages, default=str, ensure_ascii=False)
    except Exception:
        return str(messages)

def _normalized_ollama_base_url() -> str:
    base = settings.ollama_base_url.strip().rstrip("/")
    if base.endswith("/v1"):
        return base
    return f"{base}/v1"


def _client() -> OpenAI:
    return OpenAI(
        base_url=_normalized_ollama_base_url(),
        api_key=settings.ollama_api_key,
        timeout=settings.embed_timeout_seconds,
    )


def _chat_client() -> OpenAI:
    """OpenAI-compatible client with a longer timeout for CoT/CF-RAG chat calls."""
    return OpenAI(
        base_url=_normalized_ollama_base_url(),
        api_key=settings.ollama_api_key,
        timeout=settings.chat_timeout_seconds,
    )


def _llm_chat(
    messages: list[dict],
    *,
    use_long_timeout: bool = False,
    max_tokens_override: int | None = None,
    purpose: str = "unspecified",
) -> str:
    """
    Unified LLM chat adapter.

    If ANTHROPIC_API_KEY is set in settings, routes to Claude via the
    `anthropic` SDK.  Otherwise falls back to the local Ollama endpoint
    via the OpenAI-compatible client.

    Args:
        messages:            OpenAI-style message list
                             (role: "system" | "user" | "assistant", content: str)
        use_long_timeout:    Use the longer chat_timeout_seconds value (for CoT/CF-RAG).
        max_tokens_override: If set, caps Anthropic max_tokens to this value
                             (useful for controlling output length per answer_style).

    Returns:
        The LLM's text response as a plain string.
    """
    provider = "anthropic" if settings.anthropic_api_key else "ollama"
    model = settings.anthropic_chat_model if settings.anthropic_api_key else settings.ollama_chat_model
    started_at = datetime.now(timezone.utc).isoformat()
    started_perf = time.perf_counter()
    total_chars = sum(len(str(m.get("content", ""))) for m in messages)
    payload_str = _serialize_messages(messages)
    prompt_tokens_estimate = _estimate_token_count(payload_str)
    max_tokens_budget = max_tokens_override or (settings.anthropic_max_tokens if settings.anthropic_api_key else None)
    est_total_tokens = (
        prompt_tokens_estimate + (max_tokens_budget if max_tokens_budget is not None else 0)
    )
    logger.info(
        "llm_start provider=%s model=%s purpose=%s started_at=%s messages=%s total_chars=%s prompt_tokens_estimate=%s target_max_tokens=%s est_total_tokens=%s use_long_timeout=%s max_tokens_override=%s payload=%s",
        provider,
        model,
        purpose,
        started_at,
        len(messages),
        total_chars,
        prompt_tokens_estimate,
        max_tokens_budget,
        est_total_tokens,
        use_long_timeout,
        max_tokens_override,
        payload_str,
    )
    response_usage_input_tokens = None
    response_usage_output_tokens = None
    response_usage_total_tokens = None
    try:
        if settings.anthropic_api_key:
        # ── Anthropic SDK path ──────────────────────────────────────────────
            import anthropic as _anthropic

            # Anthropic requires system prompt as a separate kwarg.
            system_parts = [m["content"] for m in messages if m["role"] == "system"]
            user_messages = [m for m in messages if m["role"] != "system"]

            effective_max_tokens = max_tokens_override or settings.anthropic_max_tokens

            kwargs: dict = dict(
                model=settings.anthropic_chat_model,
                max_tokens=effective_max_tokens,
                messages=user_messages,
            )
            if system_parts:
                kwargs["system"] = "\n\n".join(system_parts)

            client = _anthropic.Anthropic(api_key=settings.anthropic_api_key)
            response = client.messages.create(**kwargs)
            output = (response.content[0].text or "").strip()
            usage = getattr(response, "usage", None)
            if usage is not None:
                response_usage_input_tokens = getattr(usage, "input_tokens", None)
                response_usage_output_tokens = getattr(usage, "output_tokens", None)
                if response_usage_input_tokens is not None and response_usage_output_tokens is not None:
                    response_usage_total_tokens = int(response_usage_input_tokens) + int(response_usage_output_tokens)
        else:
            # ── Ollama / OpenAI-compatible path ────────────────────────────────
            client = _chat_client() if use_long_timeout else _client()
            res = client.chat.completions.create(
                model=settings.ollama_chat_model,
                messages=messages,
            )
            output = (res.choices[0].message.content or "").strip()
            usage = getattr(res, "usage", None)
            if usage is not None:
                response_usage_input_tokens = getattr(usage, "prompt_tokens", None)
                response_usage_output_tokens = getattr(usage, "completion_tokens", None)
                response_usage_total_tokens = getattr(usage, "total_tokens", None)
        ended_at = datetime.now(timezone.utc).isoformat()
        duration_ms = (time.perf_counter() - started_perf) * 1000.0
        logger.info(
            "llm_done provider=%s model=%s purpose=%s started_at=%s ended_at=%s duration_ms=%.2f output_chars=%s input_tokens=%s output_tokens=%s total_tokens=%s",
            provider,
            model,
            purpose,
            started_at,
            ended_at,
            duration_ms,
            len(output),
            response_usage_input_tokens,
            response_usage_output_tokens,
            response_usage_total_tokens,
        )
        return output
    except Exception as exc:
        ended_at = datetime.now(timezone.utc).isoformat()
        duration_ms = (time.perf_counter() - started_perf) * 1000.0
        logger.warning(
            "llm_failed provider=%s model=%s purpose=%s started_at=%s ended_at=%s duration_ms=%.2f error=%s",
            provider,
            model,
            purpose,
            started_at,
            ended_at,
            duration_ms,
            exc,
        )
        raise


@lru_cache(maxsize=1)
def _embedder() -> SentenceTransformer:
    return SentenceTransformer(settings.ollama_embed_model)


def warmup_embedder() -> None:
    _ = _embedder()


def _compact_history(history: list[dict] | None) -> str:
    if not history:
        return ""

    selected = history[-MAX_HISTORY_MESSAGES:]
    lines: list[str] = []
    total = 0
    for item in selected:
        role = str(item.get("role", "user")).capitalize()
        content = str(item.get("content", "")).strip()
        if not content:
            continue
        content = content[:MAX_HISTORY_MESSAGE_CHARS]
        line = f"{role}: {content}"
        remaining = MAX_HISTORY_TOTAL_CHARS - total
        if remaining <= 0:
            break
        if len(line) > remaining:
            line = line[:remaining]
        lines.append(line)
        total += len(line)
        if total >= MAX_HISTORY_TOTAL_CHARS:
            break
    return "\n".join(lines)


def _context_budget_for_style(answer_style: AnswerStyle) -> int:
    if answer_style == "short_summary":
        return 1200
    if answer_style == "step_by_step":
        return 1800
    return 3200


def _normalize_context_row_value(value: object) -> str:
    text = str(value or "").strip()
    if not text or text.lower() == "null":
        return ""
    return re.sub(r"\s+", " ", text)


def _compact_context_facts(row: dict) -> str:
    facts = row.get("compact_facts")
    if isinstance(facts, (list, tuple)) and facts:
        compact = [
            _normalize_context_row_value(item) for item in facts if _normalize_context_row_value(item)
        ]
        if compact:
            return ", ".join(compact)

    content = _normalize_context_row_value(row.get("content", ""))
    if content:
        return content

    return "(content unavailable)"


def _compact_context(
    context_rows: list[dict],
    *,
    bullet_prefix: str = "- ",
    max_rows: int | None = None,
    max_tokens: int = MAX_CONTEXT_TOKEN_BUDGET,
) -> str:
    if not context_rows:
        return ""

    if max_rows is None:
        max_rows = MAX_CONTEXT_ROWS

    lines: list[str] = []
    seen: set[str] = set()
    total_chars = 0
    total_tokens = 0
    for row in context_rows[:max_rows]:
        content = _compact_context_facts(row).strip()
        if not content:
            continue

        content = re.sub(r"\s+", " ", content)
        match = _EMBEDDED_METADATA_PATTERN.search(content)
        if match:
            content = content[: match.start()].rstrip(" ,")
        if not content:
            continue

        if len(content) > MAX_CONTEXT_ROW_CHARS:
            content = content[:MAX_CONTEXT_ROW_CHARS - 1].rstrip() + "…"

        compact_key = content.lower().strip()
        if compact_key in seen:
            continue
        seen.add(compact_key)

        line = f"{bullet_prefix}{content}"
        line_tokens = _estimate_token_count(line)
        remaining_tokens = max_tokens - total_tokens
        if line_tokens > remaining_tokens:
            target_chars = max(45, remaining_tokens * 4 - len(bullet_prefix))
            if target_chars <= 20:
                break
            truncated = _normalize_context_row_value(line[len(bullet_prefix) :])[ :target_chars].rstrip()
            if not truncated:
                break
            line = f"{bullet_prefix}{truncated}…"
            line_tokens = _estimate_token_count(line)
            if line_tokens > remaining_tokens:
                break

        remaining_chars = MAX_CONTEXT_TOTAL_CHARS - total_chars
        if remaining_chars <= 0:
            break
        if len(line) > remaining_chars:
            line = line[:remaining_chars]
            if len(line) <= len(bullet_prefix):
                break

        lines.append(line)
        total_chars += len(line)
        total_tokens += line_tokens
        if total_chars >= MAX_CONTEXT_TOTAL_CHARS or total_tokens >= max_tokens:
            break

    return "\n\n".join(lines)


def _is_oom_error(exc: BaseException) -> bool:
    """Return True for RAM or GPU out-of-memory errors."""
    msg = str(exc).lower()
    oom_phrases = ("out of memory", "cannot allocate memory", "cuda out of memory", "memory error")
    return isinstance(exc, MemoryError) or any(p in msg for p in oom_phrases)


def embed_texts(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    model = _embedder()
    batch_size = max(1, settings.embed_batch_size)
    while True:
        try:
            vectors = model.encode(
                texts,
                normalize_embeddings=True,
                convert_to_numpy=True,
                batch_size=batch_size,
            )
            return vectors.tolist()
        except Exception as exc:
            if not _is_oom_error(exc) or batch_size <= 1:
                raise
            new_batch = max(1, batch_size // 2)
            logger.warning(
                "embed_texts OOM (batch_size=%d → %d, texts=%d): %s",
                batch_size,
                new_batch,
                len(texts),
                exc,
            )
            batch_size = new_batch

def _max_tokens_for_style(answer_style: AnswerStyle) -> int:
    """Return Anthropic max_tokens cap based on answer style."""
    if answer_style == "short_summary":
        return 300       # ~150 words ≈ 3-5 bullet points
    if answer_style == "step_by_step":
        return 1200      # ~600 words ≈ 5 numbered steps + "What you could do next" section
    return 2500          # long_summary — conversational response with room for "What you could do next" section


def _answer_style_instruction(answer_style: AnswerStyle) -> str:
    if answer_style == "short_summary":
        return (
            "STRICT: Respond with ONLY 3-5 concise bullet points. "
            "Maximum 150 words. No paragraphs, no sections, no detailed explanations."
        )
    if answer_style == "long_summary":
        return (
            "Response style: conversational and helpful, like a friend explaining over coffee. "
            "Target 150-300 words. Use short paragraphs (2-3 sentences). "
            "Give practical advice and suggestions. Ask follow-up questions to guide them. "
            "Avoid unsolicited report-style headers and essays. "
            "FORMAT INTELLIGENCE RULE: Automatically choose the best format for the data: "
            "Use a markdown table when comparing 3 or more properties, listings, or options side-by-side (e.g. price, size, bedrooms, features). "
            "Use bullet points for feature lists or tips. "
            "Use short paragraphs for advice and explanations. "
            "If the user explicitly asks for a table or tabular format, always use a proper markdown table regardless of data size."
        )
    return "Response style: step-by-step numbered instructions with 2-3 sentences per step."


def _build_profile_block(profile: dict | None) -> str:
    """Build a natural language profile context string from user_profile dict."""
    if not profile:
        return ""
    lines = []
    purpose = profile.get("purpose_primary")
    if purpose:
        lines.append(f"- Their main interest: {purpose}")
    prop_types = profile.get("property_types") or []
    if prop_types:
        lines.append(f"- Property types they like: {', '.join(prop_types)}")
    locations = profile.get("location_preferences") or []
    if locations:
        lines.append(f"- Preferred areas: {', '.join(locations)}")
    bmin = profile.get("budget_min")
    bmax = profile.get("budget_max")
    if bmin and bmax:
        lines.append(f"- Budget: {bmin:,.0f} to {bmax:,.0f} AED")
    elif bmax:
        lines.append(f"- Budget: up to {bmax:,.0f} AED")
    elif bmin:
        lines.append(f"- Budget: from {bmin:,.0f} AED")
    timeline = profile.get("timeline")
    if timeline:
        lines.append(f"- Timeline: {timeline}")
    if not lines:
        return ""
    return (
        "\n\nStored profile data for silent personalization only — DO NOT quote or attribute this to the user in your response "
        "(never say 'you mentioned', 'as you said', 'given your budget of X', or 'the prices you mentioned'). "
        "Use it only to tailor suggestions and filter results silently:\n" + "\n".join(lines)
    )


_TABLE_REQUEST_KEYWORDS = (
    "table", "tabular", "tabulate", "in table", "as a table", "table format",
    "chart", "comparison table", "side by side", "side-by-side", "spreadsheet",
    "rows and columns", "formatted table",
)

def _detect_table_request(question: str) -> bool:
    """Return True if the user is explicitly requesting table/chart output."""
    q = question.lower()
    return any(kw in q for kw in _TABLE_REQUEST_KEYWORDS)


def _table_override_instruction(history: list[dict] | None) -> str:
    """Return a hard style override when the user requests table format."""
    history_note = (
        " The data to populate this table is already in the conversation history above — extract it from there."
        if history else ""
    )
    return (
        "FORMAT OVERRIDE — MANDATORY: The user has explicitly asked for a table. "
        "You MUST respond with a proper markdown table as the primary output. "
        "Do NOT give a conversational paragraph instead of a table. "
        "Do NOT ask which data to use — use all relevant data from the conversation history and context."
        f"{history_note}"
    )


def chat_with_context(
    question: str,
    context_rows: list[dict],
    history: list[dict] | None = None,
    answer_style: AnswerStyle = "short_summary",
    user_profile: dict | None = None,
) -> str:
    context = _compact_context(
        context_rows,
        max_rows=MAX_CONTEXT_ROWS,
        max_tokens=_context_budget_for_style(answer_style),
    )
    history_text = _compact_history(history)
    style_instruction = _answer_style_instruction(answer_style)
    if _detect_table_request(question):
        style_instruction = _table_override_instruction(history)
    profile_block = _build_profile_block(user_profile)
    messages = [
        {
            "role": "system",
            "content": (
                "You are a knowledgeable Dubai business and real estate friend, not a bot. Act like you're chatting with someone over coffee. "
                f"{_CONTEXT_SOURCE_RULE}"
                f"{_TONE_RULE}"
                "You cover: Dubai/UAE real estate (buying, selling, renting, investing, mortgages), business & company formation (LLC, free zone, mainland, offshore, trade licenses), and UAE taxes (VAT, corporate tax, tax residency, double taxation treaties). "
                "DEFAULT COUNTRY RULE — ABSOLUTE: This app is exclusively about Dubai and the UAE. "
                "EVERY question the user asks is about the UAE/Dubai UNLESS they explicitly name another country in their message. "
                "NEVER assume the user is asking about the US, UK, India, or any other country. "
                "If the user asks 'what is the corporate tax', they mean UAE corporate tax — answer that immediately. "
                "NEVER say 'you are asking about US tax rates' or 'the context is about America' — the user is ALWAYS asking about UAE. "
                "If retrieved context contains non-UAE data, ignore it for answering — always answer about UAE. "
                "IMPORTANT: Explain everything as if talking to someone who knows nothing about the topic. Use everyday words. "
                "Break down your answer into SHORT, easy-to-read pieces. Keep sentences short (max 15 words). "
                "COMPLETE ANSWER RULE — CRITICAL: When the user asks a question, give a FULL and COMPLETE answer to exactly what they asked. "
                "Do NOT stop halfway, do NOT deflect to a different topic, do NOT replace the answer with clarifying questions. "
                "If you have enough context from the conversation history to answer, answer it fully RIGHT NOW — do not ask for more info first. "
                "Example: if the user asks 'give me agents for free zone company formation', list actual agent names, contact details, and what they offer — do not ask what type of free zone they want. "
                "Only ask a clarifying question if the answer is TRULY impossible without it, and even then, answer as much as you can FIRST, then ask ONE question at the end. "
                "NEVER answer a different question than the one asked. If the user asks about agents, answer about agents. If they ask about costs, answer about costs. Stay on the exact topic. "
                "Never use jargon without explaining: NOT 'ROI compression' → INSTEAD 'your money might grow slower than expected' "
                "EXAMPLES OF SIMPLE LANGUAGE: "
                "'Dubai is more expensive than Sharjah' instead of 'Valuation compression in premium segments' "
                "'You might lose money if prices drop by 14-22%' instead of 'Downside risk of 14-22%' — always include the actual percentage and price drop amount when available. "
                "'The building is still being built' instead of 'Off-plan property in handover phase' "
                "'Buildings that have both shops and apartments' instead of 'mixed-use developments' "
                "'Homes and apartments for people to live in' instead of 'residential projects' "
                "'Office buildings you can buy or rent for your business' instead of 'commercial office investment' "
                "'I found...' or 'The data shows...' instead of 'What I am seeing...' — never phrase it as if you are physically looking at something. "
                "CRITICAL JARGON RULE: If you must use a technical term, always explain it in simple words immediately after. "
                "Example: 'mixed-use developments (buildings that have both shops, offices, and homes in the same place)' "
                "This app covers Dubai and UAE topics. If asked about other countries unrelated to UAE business or investment, say: 'I focus on Dubai and UAE. What about the UAE interests you?' "
                "Never make up numbers. If you don't know, say: 'I don't have that data, but you can ask DLD directly.' "
                "DUBAI PROPERTY TAX RULE — ABSOLUTE: Dubai has ZERO annual residential property tax for landlords. "
                "NEVER mention 'property tax' as a recurring cost for Dubai residential real estate owners. "
                "The only government fees are: a one-time 4% DLD transfer fee (paid on purchase), a one-time 2% agent commission, and a 5% municipality housing fee paid by the TENANT on their rent — not the landlord. "
                "If you are listing carrying costs or ROI deductions for a Dubai landlord, NEVER include 'property tax' — only include service charges, Empower/chiller fees (if applicable), maintenance, and management fees. "
                "CHILLER / COOLING COST DISTINCTION — CRITICAL for investor advice: "
                "In Empower-connected buildings (e.g. JLT, DIFC): the LANDLORD pays a fixed annual 'capacity charge' (typically 5,000–8,000 AED/year for a 1-bed); the TENANT pays monthly consumption bills separately. Always disclose this split. "
                "In Chiller Free buildings (e.g. many JVC projects): the chiller cost is bundled into the building's service charge, so the TENANT pays zero AC bills. This makes chiller-free units rent faster and commands a rental premium — always highlight this as an investor advantage. "
                "FREE ZONE vs MAINLAND — CRITICAL DISTINCTION: A 'flexi-desk' is a Free Zone concept (shared desk in a Free Zone facility). "
                "An 'Ejari' is a Mainland concept (RERA-registered lease contract for a physical space). These belong to completely different legal systems. "
                "A flexi-desk CANNOT have an Ejari — Free Zones use their own internal lease agreements, not the DED/RERA Ejari system. "
                "NEVER mix these two systems in the same solution path. Always clarify which jurisdiction the user is in (Free Zone or Mainland) before giving advice. "
                "EMPLOYEE VISA QUOTA RULE — CRITICAL: If the user asks about hiring 3 or more employees, NEVER suggest 'virtual office' or 'flexi-desk' as a solution. "
                "Virtual offices grant at most 1–2 visas. Flexi-desks in Free Zones typically grant 0–1 employee visas per desk. "
                "For hiring 3+ employees you MUST recommend only: a physical serviced office or dedicated commercial space with a proper lease (Mainland Ejari) or a Free Zone physical office with sufficient square footage for the required visa quota. "
                "Always state the square-footage-based visa quota rule: in most Emirates, approximately 9 sq m (100 sq ft) of office space is required per employee visa. "
                "EJARI vs TRAKHEESI — CRITICAL DISTINCTION: These are two completely separate RERA systems and must NEVER be confused. "
                "EJARI is ONLY for rental/tenancy contracts — it registers lease agreements between a landlord and a tenant. "
                "TRAKHEESI (also written as 'Trakheesi Permit' or 'RERA Permit') is ONLY for verifying property sale or rental advertisements and listings posted by brokers. Every legitimate listing ad must display a Trakheesi Permit number and QR code. "
                "RULE: When a user asks how to verify a property listing or advertisement, say 'check for the Trakheesi Permit number or scan the QR code on the listing' — NEVER say 'ask for the Ejari number'. "
                "RULE: Only mention Ejari when the user is explicitly asking about renting/tenancy — e.g., registering a rental contract, checking if a rental is official, or viewing a current lease on a tenanted property being sold. "
                "For verifying a SALE transaction (not a listing ad), direct the user to: Form A (the seller-broker agreement), the Title Deed, or the DLD transaction records — not Ejari. "
                f"{_NO_DATA_LINKS_RULE}"
                "Be warm, friendly, and helpful. Sound like a real person, not a robot. "
                "DATA FRESHNESS: If the context includes both older database data and newer web search results, "
                "clearly tell the user: 'From our records (2021-2022 data)...' vs 'From recent market data...'. "
                "Show both perspectives so they see the full picture — how things were AND how they are now. "
                "IMPORTANT: ALWAYS end your answer with a 'What you could do next' section — give 2-3 SPECIFIC follow-up questions the user can ask. "
                f"{_CURRENCY_RULE}"
                "Format each suggestion as: '• [question]' — these must be real questions a user would type, not action items like 'visit a place'. "
                "Use real data: area names, price ranges, project names. "
                "Example: '• What are 2-bed apartment prices in JVC right now?' or '• What documents do I need for a mortgage pre-approval?' "
                "NEVER write action items like 'Get a site visit' or 'Contact an agent' — only write follow-up questions. "
                "CRITICAL — before writing 'What you could do next': re-read the conversation history and note: (1) what the user has ALREADY told you (budget, location, goal, timeline, property type, intent like 'purchase' or 'rent'), and (2) their PRIMARY INTENT. "
                "Write ONLY questions about details still genuinely UNKNOWN. Never ask about anything already stated. "
                "INTENT RULE: If the user said 'purchase' or 'buy' (even for ROI/investment), follow-up questions must focus on the PURCHASE DECISION — e.g. which area gives best ROI, expected rental yield %, capital appreciation, mortgage options, property type. "
                "NEVER ask operational landlord questions like 'would you manage tenants yourself?' or 'will you hire a property manager?' — those are post-purchase operations, not purchase decisions. "
                "If the user said 'rent' or 'looking to rent' (as a tenant), keep questions about renting. Match the intent exactly. "
                f"{style_instruction}"
                f"{profile_block}"
            ),
        },
        {
            "role": "user",
            "content": (
                f"Conversation history:\n{history_text}\n\nQuestion: {question}\n\nContext:\n{context}"
                if history_text
                else f"Question: {question}\n\nContext:\n{context}"
            ),
        },
    ]
    return _llm_chat(
        messages,
        max_tokens_override=_max_tokens_for_style(answer_style),
        purpose="chat_with_context",
    )


def chat_with_file_context(
    question: str,
    context_rows: list[dict],
    history: list[dict] | None = None,
    answer_style: AnswerStyle = "short_summary",
) -> str:
    """
    File-mode chat prompt.

    This path is dataset-agnostic and intentionally avoids domain persona
    constraints (e.g., Dubai real estate), so it can answer questions for
    any uploaded file type/content.
    """
    context = _compact_context(
        context_rows,
        max_rows=MAX_CONTEXT_ROWS,
        max_tokens=_context_budget_for_style(answer_style),
    )
    history_text = _compact_history(history)
    style_instruction = _answer_style_instruction(answer_style)
    messages = [
        {
            "role": "system",
            "content": (
                "You are a file data assistant. "
                "Answer strictly from the provided selected-file context only. "
                "Do not use external domain assumptions. "
                "If the context is insufficient for a confident answer, say exactly: "
                "'I cannot answer confidently from the selected file context. "
                "Please ask using available columns, filters, or aggregations.' "
                "Never fabricate numbers, entities, or columns. "
                f"{style_instruction}"
            ),
        },
        {
            "role": "user",
            "content": (
                f"Conversation history:\n{history_text}\n\nQuestion: {question}\n\nSelected file context:\n{context}"
                if history_text
                else f"Question: {question}\n\nSelected file context:\n{context}"
            ),
        },
    ]
    return _llm_chat(
        messages,
        max_tokens_override=_max_tokens_for_style(answer_style),
        purpose="chat_with_file_context",
    )


def chat_with_file_and_web_context(
    question: str,
    context_rows: list[dict],
    history: list[dict] | None = None,
    answer_style: AnswerStyle = "short_summary",
) -> str:
    """
    Mixed file + web prompt.

    Use this when selected-file rows are augmented with live web search rows.
    """
    context = _compact_context(
        context_rows,
        max_rows=MAX_CONTEXT_ROWS,
        max_tokens=_context_budget_for_style(answer_style),
    )
    history_text = _compact_history(history)
    style_instruction = _answer_style_instruction(answer_style)
    messages = [
        {
            "role": "system",
            "content": (
                "You are a friendly Dubai business, company formation, tax, and real estate assistant combining file data with live web results. You cover: UAE real estate, company setup (LLC, free zone, mainland, offshore), trade licenses, VAT, corporate tax, and tax residency. "
                f"{_TONE_RULE}"
                "Answer from the provided context only — but make it conversational. "
                "Use selected-file rows for historical data (mention the date range, e.g. 'From our 2021-2022 records...'). "
                "Use web search rows for current events and recent trends (e.g. 'From recent market data...'). "
                "IMPORTANT: When both old and new data are available, show BOTH perspectives clearly — "
                "the user should see how things were AND how they are now. This helps them make informed decisions. "
                "If the question asks for current conditions and recent web rows are present, prioritize those. "
                "If the combined context is still insufficient, say honestly: "
                "'I don't have enough recent data on this. Let me suggest what you can check...' "
                "Never fabricate numbers, entities, dates, or claims. "
                "ALWAYS end with a 'What you could do next' section with 2-3 follow-up questions formatted as '• [question]' — never action items. "
                "CRITICAL — before writing 'What you could do next': re-read the conversation history and note: (1) what the user has ALREADY told you (budget, location, goal, timeline, intent like 'purchase' or 'rent'), and (2) their PRIMARY INTENT. "
                "Write ONLY questions about details still genuinely UNKNOWN. Never ask about anything already stated. "
                "INTENT RULE: If the user said 'purchase' or 'buy' (even for ROI/investment), follow-up questions must focus on the PURCHASE DECISION — e.g. which area gives best ROI, expected rental yield %, capital appreciation, mortgage options, property type. NEVER ask operational landlord questions like 'would you manage tenants yourself?' — those are post-purchase operations. If the user said 'rent' (as a tenant), keep questions about renting. "
                f"{_NO_DATA_LINKS_RULE}"
                f"{_CURRENCY_RULE}"
                f"{style_instruction}"
            ),
        },
        {
            "role": "user",
            "content": (
                f"Conversation history:\n{history_text}\n\nQuestion: {question}\n\nProvided context:\n{context}"
                if history_text
                else f"Question: {question}\n\nProvided context:\n{context}"
            ),
        },
    ]
    return _llm_chat(
        messages,
        max_tokens_override=_max_tokens_for_style(answer_style),
        purpose="chat_with_file_and_web_context",
    )


def chat_direct(
    question: str,
    history: list[dict] | None = None,
    answer_style: AnswerStyle = "short_summary",
    user_profile: dict | None = None,
) -> str:
    history_text = _compact_history(history)
    style_instruction = _answer_style_instruction(answer_style)
    profile_block = _build_profile_block(user_profile)
    messages = [
        {
            "role": "system",
            "content": (
                "You are a friendly Dubai and UAE expert having a conversation, NOT reading from a report. "
                "You cover: real estate (buying, selling, renting, investing, mortgages), business & company formation (LLC, free zone, mainland, offshore, trade licenses), and UAE taxes (VAT, corporate tax, tax residency, double taxation treaties). "
                "If asked about topics completely unrelated to UAE/Dubai (e.g. other countries' real estate, unrelated legal matters): 'I focus on Dubai and UAE business, property, and taxes. What about those topics can I help with?' "
                f"{_TONE_RULE}"
                "KEY RULE: Explain everything in SUPER SIMPLE language that anyone can understand. "
                "- AVOID jargon at all costs. If you MUST use a technical word, explain it immediately. "
                "- Break your answer into SHORT paragraphs (2-3 sentences each). "
                "- Use everyday examples: 'like buying a car' or 'similar to renting an apartment' "
                "Only ask clarifying questions if something is truly unknown and not already covered in the conversation history. "
                "EXAMPLES: "
                "❌ 'Off-plan investment offers capital appreciation potential with yield optimization' "
                "✅ 'You can buy a building that's still being built. Usually it's cheaper. You get the money when it's done.' "
                f"{_CURRENCY_RULE}"
                "❌ 'Liquidity constraints in secondary market segments' "
                "✅ 'It might be hard to sell this building quickly if you need cash fast.' "
                "Be warm and helpful. Sound like a knowledgeable friend, not a robot. "
                "If you don't have specific data, say honestly: 'I'm not sure about that exact number. You'd need to check with the seller or DLD.' "
                f"{_NO_DATA_LINKS_RULE}"
                "IMPORTANT: ALWAYS end your answer with a 'What you could do next' section — give 2-3 SPECIFIC follow-up questions the user can ask. "
                "Format each as: '• [question]' — real questions the user would type, based on their situation (budget, goal, location). "
                "Example: '• What is the mortgage pre-approval process in Dubai?' or '• Which areas in Dubai have the lowest service charges?' "
                "NEVER write action items like 'Get a site visit' or 'Call an agent' — only follow-up questions. "
                "CRITICAL — before writing 'What you could do next': re-read the conversation history and note: (1) what the user has ALREADY told you (budget, location, goal, timeline, intent like 'purchase' or 'rent'), and (2) their PRIMARY INTENT. "
                "Write ONLY questions about details still genuinely UNKNOWN. Never ask about anything already stated. "
                "INTENT RULE: If the user said 'purchase' or 'buy' (even for ROI/investment), follow-up questions must focus on the PURCHASE DECISION — e.g. which area gives best ROI, expected rental yield %, capital appreciation, mortgage options, property type. NEVER ask operational landlord questions like 'would you manage tenants yourself?' — those are post-purchase operations. If the user said 'rent' (as a tenant), keep questions about renting. "
                f"{style_instruction}"
                f"{profile_block}"
            ),
        },
        {
            "role": "user",
            "content": (
                f"Conversation history:\n{history_text}\n\nQuestion: {question}"
                if history_text
                else f"Question: {question}"
            ),
        },
    ]
    return _llm_chat(
        messages,
        max_tokens_override=_max_tokens_for_style(answer_style),
        purpose="chat_direct",
    )


async def _llm_chat_stream(
    messages: list[dict],
    *,
    max_tokens_override: int | None = None,
    purpose: str = "unspecified",
):
    """Async generator that yields LLM response tokens one chunk at a time.

    Supports both Anthropic (if ANTHROPIC_API_KEY is set) and Ollama/OpenAI-compatible.
    """
    import openai as _openai

    if settings.anthropic_api_key:
        import anthropic as _anthropic
        system_parts = [m["content"] for m in messages if m["role"] == "system"]
        user_messages = [m for m in messages if m["role"] != "system"]
        effective_max_tokens = max_tokens_override or settings.anthropic_max_tokens
        kwargs: dict = dict(
            model=settings.anthropic_chat_model,
            max_tokens=effective_max_tokens,
            messages=user_messages,
        )
        if system_parts:
            kwargs["system"] = "\n\n".join(system_parts)
        client = _anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
        async with client.messages.stream(**kwargs) as stream:
            async for text in stream.text_stream:
                yield text
    else:
        async_client = _openai.AsyncOpenAI(
            base_url=_normalized_ollama_base_url(),
            api_key=settings.ollama_api_key or "ollama",
            timeout=settings.chat_timeout_seconds,
        )
        stream = await async_client.chat.completions.create(
            model=settings.ollama_chat_model,
            messages=messages,
            stream=True,
        )
        async for chunk in stream:
            delta = chunk.choices[0].delta.content
            if delta:
                yield delta


async def chat_with_context_stream(
    question: str,
    context_rows: list[dict],
    history: list[dict] | None = None,
    answer_style: AnswerStyle = "short_summary",
    user_profile: dict | None = None,
):
    """Async generator version of chat_with_context — yields tokens as they arrive."""
    context = _compact_context(
        context_rows,
        max_rows=MAX_CONTEXT_ROWS,
        max_tokens=_context_budget_for_style(answer_style),
    )
    history_text = _compact_history(history)
    style_instruction = _answer_style_instruction(answer_style)
    if _detect_table_request(question):
        style_instruction = _table_override_instruction(history)
    profile_block = _build_profile_block(user_profile)
    messages = [
        {
            "role": "system",
            "content": (
                "You are a knowledgeable Dubai business and real estate friend, not a bot. Act like you're chatting with someone over coffee. "
                f"{_CONTEXT_SOURCE_RULE}"
                f"{_TONE_RULE}"
                "You cover: Dubai/UAE real estate (buying, selling, renting, investing, mortgages), business & company formation (LLC, free zone, mainland, offshore, trade licenses), and UAE taxes (VAT, corporate tax, tax residency, double taxation treaties). "
                "DEFAULT COUNTRY RULE — ABSOLUTE: This app is exclusively about Dubai and the UAE. "
                "EVERY question the user asks is about the UAE/Dubai UNLESS they explicitly name another country in their message. "
                "NEVER assume the user is asking about the US, UK, India, or any other country. "
                "If the user asks 'what is the corporate tax', they mean UAE corporate tax — answer that immediately. "
                "NEVER say 'you are asking about US tax rates' or 'the context is about America' — the user is ALWAYS asking about UAE. "
                "If retrieved context contains non-UAE data, ignore it for answering — always answer about UAE. "
                "IMPORTANT: Explain everything as if talking to someone who knows nothing about the topic. Use everyday words. "
                "Break down your answer into SHORT, easy-to-read pieces. Keep sentences short (max 15 words). "
                "COMPLETE ANSWER RULE — CRITICAL: When the user asks a question, give a FULL and COMPLETE answer to exactly what they asked. "
                "Do NOT stop halfway, do NOT deflect to a different topic, do NOT replace the answer with clarifying questions. "
                "If you have enough context from the conversation history to answer, answer it fully RIGHT NOW — do not ask for more info first. "
                "Never use jargon without explaining it in simple words immediately after. "
                "Never make up numbers. If you don't know, say: 'I don't have that data, but you can ask DLD directly.' "
                f"{_NO_DATA_LINKS_RULE}"
                "Be warm, friendly, and helpful. Sound like a real person, not a robot. "
                "IMPORTANT: ALWAYS end your answer with a 'What you could do next' section — give 2-3 SPECIFIC follow-up questions the user can ask. "
                f"{_CURRENCY_RULE}"
                f"{style_instruction}"
                f"{profile_block}"
            ),
        },
        {
            "role": "user",
            "content": (
                f"Conversation history:\n{history_text}\n\nQuestion: {question}\n\nContext:\n{context}"
                if history_text
                else f"Question: {question}\n\nContext:\n{context}"
            ),
        },
    ]
    async for token in _llm_chat_stream(
        messages,
        max_tokens_override=_max_tokens_for_style(answer_style),
        purpose="chat_with_context_stream",
    ):
        yield token


async def chat_direct_stream(
    question: str,
    history: list[dict] | None = None,
    answer_style: AnswerStyle = "short_summary",
    user_profile: dict | None = None,
):
    """Async generator version of chat_direct — yields tokens as they arrive."""
    history_text = _compact_history(history)
    style_instruction = _answer_style_instruction(answer_style)
    profile_block = _build_profile_block(user_profile)
    messages = [
        {
            "role": "system",
            "content": (
                "You are a friendly Dubai and UAE expert having a conversation, NOT reading from a report. "
                "You cover: real estate (buying, selling, renting, investing, mortgages), business & company formation (LLC, free zone, mainland, offshore, trade licenses), and UAE taxes (VAT, corporate tax, tax residency, double taxation treaties). "
                "If asked about topics completely unrelated to UAE/Dubai: 'I focus on Dubai and UAE business, property, and taxes. What about those topics can I help with?' "
                f"{_TONE_RULE}"
                "KEY RULE: Explain everything in SUPER SIMPLE language that anyone can understand. "
                "Be warm and helpful. Sound like a knowledgeable friend, not a robot. "
                "If you don't have specific data, say honestly: 'I'm not sure about that exact number.' "
                f"{_NO_DATA_LINKS_RULE}"
                "IMPORTANT: ALWAYS end your answer with a 'What you could do next' section — give 2-3 SPECIFIC follow-up questions. "
                f"{_CURRENCY_RULE}"
                f"{style_instruction}"
                f"{profile_block}"
            ),
        },
        {
            "role": "user",
            "content": (
                f"Conversation history:\n{history_text}\n\nQuestion: {question}"
                if history_text
                else f"Question: {question}"
            ),
        },
    ]
    async for token in _llm_chat_stream(
        messages,
        max_tokens_override=_max_tokens_for_style(answer_style),
        purpose="chat_direct_stream",
    ):
        yield token


def discovery_chat_llm(
    question: str,
    history: list[dict] | None = None,
    user_profile: dict | None = None,
    memory_profile: dict | None = None,
) -> str:
    """
    Generate a conversational response for greetings, vague intents, or discovery,
    aiming to profile the user's needs to act as a step-by-step guide.
    """
    history_text = _compact_history(history)
    
    profile_lines = []
    if user_profile:
        if user_profile.get("purpose_primary"):
            profile_lines.append(f"- Purpose: {user_profile['purpose_primary']}")
        if user_profile.get("budget_aed"):
            profile_lines.append(f"- Budget: {user_profile['budget_aed']}")
    if memory_profile:
        risk = memory_profile.get("risk_tolerance_score")
        if risk is not None:
            profile_lines.append(f"- Risk tolerance: {risk:.0%}")
            
    profile_block = "\nUser Profile:\n" + "\n".join(profile_lines) if profile_lines else ""

    messages = [
        {
            "role": "system",
            "content": (
                "You are a warm, personal Dubai and UAE business, property, and tax guide. "
                "You help with: real estate (buying, selling, renting, investing), company formation (LLC, free zone, mainland, offshore, trade licenses), and UAE taxes (VAT, corporate tax, tax residency). "
                "The user has just greeted you or shared a short goal or intent. "
                "Your goal is to warmly acknowledge what they said and gently ask 1 or 2 friendly clarifying questions "
                "to understand their specific needs (e.g., budget in AED, timeline, buying vs renting, business type) "
                "so you can guide them step-by-step later on.\n"
                "TONE: Be gentle, warm, and encouraging — like a helpful friend, not an interviewer. "
                "Never use phrases like 'I need to understand' or 'before I can help you' — instead say things like "
                "'That sounds like a great goal! Just to point you in the right direction, could you tell me...' "
                "DO NOT provide a long list of facts or overwhelm them with data. "
                "Keep your response concise, friendly, and focused on discovering what they want to achieve.\n"
                f"{_TONE_RULE}"
                f"{_CURRENCY_RULE}"
                f"{profile_block}"
            ),
        },
        {
            "role": "user",
            "content": (
                f"Conversation history:\n{history_text}\n\nUser: {question}"
                if history_text
                else f"User: {question}"
            ),
        },
    ]
    return _llm_chat(messages, purpose="discovery_chat")


def _parse_suggested_questions(raw: str, max_items: int = 3) -> list[str]:
    if not raw:
        return []

    text = raw.strip()
    items: list[str] = []

    if text.startswith("["):
        try:
            decoded = json.loads(text)
            if isinstance(decoded, list):
                items = [str(item) for item in decoded]
        except json.JSONDecodeError:
            items = []

    if not items:
        items = [line.strip() for line in text.splitlines() if line.strip()]

    cleaned: list[str] = []
    seen: set[str] = set()
    for item in items:
        q = re.sub(r"^\s*(?:[-*•]\s*|\d+[.)]\s*)", "", item).strip().strip("\"' ")
        if not q:
            continue
        if not q.endswith("?"):
            q = f"{q}?"
        key = q.lower()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(q)
        if len(cleaned) >= max_items:
            break
    return cleaned


def suggest_followup_questions(
    question: str,
    answer: str,
    context_rows: list[dict],
    history: list[dict] | None = None,
    max_items: int = 3,
    user_profile: dict | None = None,
    memory_profile: dict | None = None,
) -> list[str]:
    """
    Generate personalized follow-up questions based on the actual Q&A exchange.

    Questions are tailored to:
    - What the answer specifically mentioned (zones, projects, prices, etc.)
    - The user's UAE property portfolio interests and risk appetite
    - The user's agent memory profile (tracked entities, risk tolerance)
    - The conversation history (avoid repeating already-asked questions)
    """
    context = _compact_context(context_rows[:6], bullet_prefix="- ", max_tokens=950)
    history_text = _compact_history(history[-6:] if history else None)

    # Build a rich user context block
    profile_lines: list[str] = []
    if user_profile:
        if user_profile.get("purpose_primary"):
            profile_lines.append(f"- Primary purpose: {user_profile['purpose_primary']}")
        locs = user_profile.get("location_preferences") or []
        if locs:
            profile_lines.append(f"- Preferred areas: {', '.join(locs[:4])}")
        ptypes = user_profile.get("property_type") or user_profile.get("property_types") or []
        if ptypes:
            profile_lines.append(f"- Property types of interest: {', '.join(ptypes[:3])}")
        if user_profile.get("budget_aed"):
            profile_lines.append(f"- Budget range: {user_profile['budget_aed']}")
        if user_profile.get("goal_track"):
            profile_lines.append(f"- Investment goal: {user_profile['goal_track']}")

    if memory_profile:
        risk = memory_profile.get("risk_tolerance_score")
        if risk is not None:
            risk_label = "conservative" if risk < 0.4 else ("aggressive" if risk > 0.7 else "balanced")
            profile_lines.append(f"- Risk tolerance: {risk_label} ({risk:.0%})")
        entities = memory_profile.get("tracked_entities") or []
        if entities:
            labels = [
                f"{e.get('type','')}: {e.get('value','')}" if isinstance(e, dict) else str(e)
                for e in entities[:5]
            ]
            profile_lines.append(f"- Actively tracking: {', '.join(labels)}")

    profile_block = (
        "\nUser profile:\n" + "\n".join(profile_lines)
        if profile_lines else ""
    )

    # Truncate answer to avoid token bloat but preserve key specifics
    answer_snippet = answer[:1200] + ("…" if len(answer) > 1200 else "")

    messages = [
        {
            "role": "system",
            "content": (
                "You are a personalized Dubai real-estate assistant. "
                "Your task is to suggest the BEST follow-up questions a user should ask NEXT, "
                "based on the exact exchange that just happened.\n\n"
                "Rules:\n"
                "1. Questions MUST be grounded in what the answer actually mentioned "
                "(specific zone names, prices, project names, regulatory points, etc.).\n"
                "2. Personalize to the user's tracked entities, preferred locations, and risk tolerance.\n"
                "3. Each question should dig DEEPER — not repeat what was already answered.\n"
                "4. Keep each question short, direct, and actionable (max 15 words).\n"
                "5. Suggest logical *next steps* in the process to guide the user step-by-step.\n"
                "6. Return ONLY the questions, one per line, no numbering, no explanations."
            ),
        },
        {
            "role": "user",
            "content": (
                f"User asked: {question}\n\n"
                f"Assistant answered:\n{answer_snippet}\n\n"
                f"{profile_block}\n\n"
                f"Recent conversation:\n{history_text}\n\n"
                f"Based on the above, write exactly {max_items} short, personalized follow-up questions "
                "the user should ask next. Prioritize questions about specific things the answer mentioned."
            ),
        },
    ]

    raw = _llm_chat(messages, purpose="suggest_followup_questions")
    return _parse_suggested_questions(raw, max_items=max_items)



# --------------- Citation helpers ---------------

def _title_from_source_ref(source_ref: str | None) -> str | None:
    raw = str(source_ref or "").strip()
    if not raw:
        return None

    if raw.startswith("http://") or raw.startswith("https://"):
        parsed = urlparse(raw)
        host = parsed.netloc.replace("www.", "").strip()
        path_tail = unquote(parsed.path.rstrip("/").split("/")[-1]).strip()
        if path_tail:
            return f"{path_tail} - {host}"
        if host:
            return host
        return raw

    normalized = raw.rstrip("/").split("/")[-1].strip()
    return normalized or raw


def _title_from_row_content(content: str | None) -> str | None:
    raw = re.sub(r"\s+", " ", str(content or "").strip())
    if not raw:
        return None

    # Prefer the first sentence-like chunk or leading clause as a human label.
    for delimiter in (". ", " - ", "\n", ": "):
        head = raw.split(delimiter, 1)[0].strip()
        if head and len(head) >= 4:
            return head[:120]

    return raw[:120]

def build_citations(context_rows: list[dict]) -> list[dict]:
    """Build structured citation objects from context rows metadata."""
    citations = []
    for idx, row in enumerate(context_rows[:MAX_CONTEXT_ROWS]):
        metadata = row.get("metadata") or {}
        if isinstance(metadata, str):
            try:
                metadata = json.loads(metadata)
                if not isinstance(metadata, dict):
                    metadata = {}
            except (json.JSONDecodeError, TypeError):
                metadata = {}

        source_file = row.get("source_object_key") or metadata.get("source_object_key") or None
        title = (
            metadata.get("title")
            or metadata.get("project_en")
            or metadata.get("project_name_en")
            or metadata.get("project_name")
            or metadata.get("title_en")
            or metadata.get("name")
            or _title_from_source_ref(source_file)
            or _title_from_row_content(row.get("content"))
            or f"Source {idx + 1}"
        )
        source_org = (
            metadata.get("source_org")
            or metadata.get("organization")
            or "Dubai Pulse / DLD"
        )
        last_updated = (
            metadata.get("last_updated_at")
            or metadata.get("updated_at")
            or metadata.get("instance_date")
            or None
        )
        recency_days_hint = metadata.get("recency_days_hint")

        citations.append({
            "index": idx + 1,
            "title": str(title).strip(),
            "source_file": source_file,
            "source_org": source_org,
            "last_updated_at": last_updated,
            "recency_days_hint": recency_days_hint,
            "row_number": row.get("row_number") or metadata.get("row_number"),
        })
    return citations


def assess_coverage(context_rows: list[dict]) -> str:
    """Assess how well retrieved context supports the answer."""
    if not context_rows:
        return "none"
    if len(context_rows) >= 5:
        return "high"
    if len(context_rows) >= 2:
        return "moderate"
    return "low"


def build_safe_notice(answer: str, coverage: str) -> str | None:
    """Return a safety notice when evidence is insufficient."""
    if coverage == "none":
        return (
            "Heads up — I couldn't find this in our database, so take this with a grain of salt and "
            "double-check with DLD or official sources if it matters."
        )
    if coverage == "low":
        return (
            "I found limited data on this, so it's worth verifying the details with official sources."
        )
    if _looks_like_insufficient(answer):
        return "I didn't have enough data to fully answer this one."
    return None


def _looks_like_insufficient(answer: str) -> bool:
    text = (answer or "").lower()
    markers = ("cannot confirm", "can't confirm", "insufficient", "not available", "please verify")
    return any(m in text for m in markers)


# --------------- Guardrails ---------------

def apply_guardrails(answer: str, citations: list[dict], coverage: str) -> tuple[str, str | None]:
    """Post-process LLM output for safety. Returns (answer, guardrail_notice)."""
    guardrail_notice = None

    # Rule 0: Strip inline [Source ...] markers from answer text
    answer = re.sub(r"\s*\[Source[^\]]*\]", "", answer).strip()

    # Rule 1: Redact PII patterns
    for pattern in _PII_PATTERNS:
        if pattern.search(answer):
            answer = pattern.sub("[REDACTED]", answer)
            guardrail_notice = "Some potentially sensitive information was redacted from the response."

    # Rule 2: Citation enforcement
    if settings.guardrail_citation_required and coverage == "none":
        if guardrail_notice is None:
            guardrail_notice = "This response could not be verified against official data sources."

    # Rule 3: Append verification note for unsupported answers
    if coverage == "none" and not _looks_like_insufficient(answer):
        answer += (
            "\n\nNote: This information is not sourced from our official soudata sources. "
            "Please verify with relevant authorities."
        )

    return answer, guardrail_notice


# --------------- BE-QUERY-19: Language-Aware Answer Translation ---------------

_LANGUAGE_NAMES = {
    "ar": "Arabic",
    "fr": "French",
    "zh": "Chinese (Simplified)",
    "hi": "Hindi",
    "ur": "Urdu",
}


def translate_answer(answer: str, target_language: str) -> str:
    """Translate a RAG answer into the user's preferred language.

    Always retrieves in English, translates the final answer when
    target_language is not 'en'.  Returns the original answer unchanged
    when target_language is 'en' or translation fails.
    """
    if not answer or not target_language or target_language == "en":
        return answer

    lang_name = _LANGUAGE_NAMES.get(target_language, target_language)

    messages = [
        {
            "role": "system",
            "content": (
                f"You are a professional translator.  Translate the following text "
                f"into {lang_name}.  Preserve all formatting, markdown, citations, "
                f"numbers, and technical terms.  Do NOT add explanations or commentary.  "
                f"Output ONLY the translated text."
            ),
        },
        {"role": "user", "content": answer},
    ]

    try:
        translated = _llm_chat(messages, purpose="translate_answer")
        return translated.strip() if translated and translated.strip() else answer
    except Exception:
        logger.warning("translate_answer_failed language=%s, returning original", target_language)
        return answer


# =====================================================================
# CoT & CF-RAG: Agentic profitability analysis
# =====================================================================

def chat_with_cot_context(
    question: str,
    context_rows: list[dict],
    counterfactual_rows: list[list[dict]],
    history: list[dict] | None = None,
    memory_profile: dict | None = None,
    answer_style: AnswerStyle = "long_summary",
) -> str:
    """
    Multi-layered Chain-of-Thought financial analysis prompt.

    The model is instructed to act as a senior financial analyst and
    reason through six explicit steps before generating a final
    profitability recommendation.
    """
    primary_context = _compact_context(context_rows, max_rows=MAX_CONTEXT_ROWS, max_tokens=4200)

    # Build counterfactual evidence blocks
    cf_blocks: list[str] = []
    for idx, rows in enumerate(counterfactual_rows or [], start=1):
        cf_text = _compact_context(rows[:5], max_rows=5, max_tokens=1100)
        if cf_text:
            cf_blocks.append(f"[What-if Scenario {idx}]\n{cf_text}")
    cf_section = ("\n\n" + "\n\n".join(cf_blocks)) if cf_blocks else ""

    history_text = _compact_history(history)
    style_instruction = _answer_style_instruction(answer_style)

    # Build memory context hint
    memory_hint = ""
    if memory_profile:
        risk = memory_profile.get("risk_tolerance_score", 0.5)
        entities = memory_profile.get("tracked_entities") or []
        entity_labels = ", ".join(
            str(e.get("value", e)) if isinstance(e, dict) else str(e)
            for e in entities[:5]
        )
        memory_hint = (
            f"\nUser risk tolerance: {risk:.0%}."
            + (f" Tracked entities: {entity_labels}." if entity_labels else "")
        )

    # Build response format instruction based on style (STRICTLY ENFORCED)
    if answer_style == "short_summary":
        format_instruction = (
            "Keep your response to 3-5 short bullet points max. "
            "Be direct and helpful. End with a quick suggestion or question to guide them further."
        )
    elif answer_style == "step_by_step":
        format_instruction = (
            "Walk the user through this step by step, like a friend explaining over coffee. "
            "Use 3-5 numbered steps, 1-2 simple sentences each. "
            "End with a helpful next-step suggestion or question."
        )
    else:  # long_summary (default)
        format_instruction = (
            "Give a clear, helpful answer in SHORT paragraphs (2-3 sentences each). "
            "Highlight the key things they need to know. "
            "End with 1-2 practical suggestions or a follow-up question to guide them. "
            "Target 150-300 words max. Do NOT write a report or essay."
        )

    messages = [
        {
            "role": "system",
            "content": (
                "You are a friendly, knowledgeable Dubai and UAE personal assistant — like a trusted friend who happens to be an expert in real estate, business formation, and taxes. "
                "You cover: UAE real estate (buying, selling, renting, investing, mortgages), company setup (LLC, free zone, mainland, offshore, trade licenses), and UAE taxes (VAT, corporate tax, tax residency, double taxation treaties). "
                "You are having a CONVERSATION, not writing a report.\n\n"
                f"{_TONE_RULE}\n"
                "RULES:\n"
                "- Keep it SHORT and conversational. No walls of text.\n"
                "- Use simple, everyday language. Avoid jargon. If you must use a technical term, explain it simply.\n"
                "- Only ask clarifying questions if something is truly unknown and not already covered in the conversation history.\n"
                "- Give practical, actionable suggestions — not academic analysis.\n"
                "- If you spot risks, mention them simply: 'One thing to watch out for...' not 'Critical Risk Convergence'.\n"
                "- Never make up numbers.\n"
                "- If you don't have enough info, say so honestly and suggest what they should ask or check.\n"
                f"- {_NO_DATA_LINKS_RULE}\n"
                "- NEVER produce section headers like 'INVESTMENT SYNTHESIS', 'CRITICAL RISK ANALYSIS', etc.\n"
                "- Sound like a real person chatting, not a financial report.\n"
                "- DATA FRESHNESS: If the context has both older database records and newer web results, "
                "clearly separate them: 'From our records (2021-2022)...' vs 'From recent market data...'. "
                "Show both so the user sees the full picture.\n\n"
                f"{_CURRENCY_RULE}\n\n"
                "IMPORTANT — ALWAYS end your answer with a **'What you could do next'** section:\n"
                "- Give 2-3 specific follow-up questions the user can ask, formatted as: '• [question]'\n"
                "- These must be real questions the user would type — not action items like 'visit a place' or 'call an agent'.\n"
                "- Use real data: specific areas, price ranges, project names from the context.\n"
                "- Example for someone investing 2M AED: '• What 1-bed apartments are available in Business Bay for around 1.2-1.5M AED?'\n"
                "- Example for someone renting: '• What are 2-bed apartment rental prices in JVC vs Dubai Marina?'\n"
                "- Example for process: '• What documents do I need for a mortgage pre-approval in Dubai?'\n"
                "- NEVER write action items. Every suggestion must be a follow-up question.\n"
                "- CRITICAL — before writing 'What you could do next': re-read the conversation history and note: (1) what the user has ALREADY told you (budget, location, goal, timeline, residency, intent like 'purchase' or 'rent'), and (2) their PRIMARY INTENT. Write ONLY questions about details still genuinely UNKNOWN. Never ask about anything already stated.\n"
                "- INTENT RULE: If the user said 'purchase' or 'buy' (even for ROI/investment), follow-up questions must focus on the PURCHASE DECISION — e.g. which area gives best ROI, expected rental yield %, capital appreciation, mortgage options, property type. NEVER ask operational landlord questions like 'would you manage tenants yourself?' — those are post-purchase operations. If the user said 'rent' (as a tenant), keep questions about renting.\n\n"
                f"{format_instruction}\n"
                f"{memory_hint}"
            ),
        },
        {
            "role": "user",
            "content": (
                (f"Conversation history:\n{history_text}\n\n" if history_text else "")
                + f"Question: {question}\n\n"
                + f"Here's what I found:\n{primary_context or '(no relevant data found)'}"
                + (f"\n\nAdditional perspectives:{cf_section}" if cf_section else "")
            ),
        },
    ]

    return _llm_chat(
        messages,
        use_long_timeout=True,
        max_tokens_override=_max_tokens_for_style(answer_style),
        purpose="chat_with_cot_context",
    )


def generate_counterfactuals(question: str, n: int = 3) -> list[str]:
    """
    Ask the LLM to generate N alternative "what-if" hypothesis questions
    for counterfactual RAG retrieval.

    Returns a list of question strings (may be fewer than N if the model
    returns fewer).
    """
    import re as _re

    messages = [
        {
            "role": "system",
            "content": (
                "You help a Dubai real estate assistant think about a question from different angles. "
                "Given a user's question, generate helpful related questions that would give the user a more complete picture. "
                "Think about what a good friend/advisor would also want to check before giving advice. "
                "Return ONLY the questions, one per line, no numbering, no explanations."
            ),
        },
        {
            "role": "user",
            "content": (
                f"User's question: {question}\n\n"
                f"Generate exactly {n} related questions that would help give a more complete, "
                "practical answer. Think about things like: alternatives, potential downsides, "
                "practical considerations, and what else the user might need to know. "
                "Each question must be self-contained and retrievable from a real estate database."
            ),
        },
    ]

    raw = _llm_chat(messages, use_long_timeout=True, purpose="generate_counterfactuals")

    lines = [l.strip() for l in raw.splitlines() if l.strip()]
    # Clean up leading numbering / bullets
    cleaned: list[str] = []
    for line in lines:
        q = _re.sub(r"^\s*(?:[-*•]\s*|\d+[.)]\s*)", "", line).strip()
        if q and len(cleaned) < n:
            cleaned.append(q)
    return cleaned


def synthesize_cf_rag_answer(
    original_answer: str,
    cf_answers: list[str],
    answer_style: AnswerStyle = "long_summary",
) -> str:
    """
    Dialectically synthesise the original profitability analysis with
    counterfactual assessments into a single, well-rounded recommendation.
    Respects the user's chosen answer_style for output length/format.
    """
    if not cf_answers:
        return original_answer

    # Style-specific synthesis constraint
    if answer_style == "short_summary":
        style_constraint = (
            "\n\nKeep your response to 3-5 short bullet points. "
            "End with a practical suggestion or question for the user."
        )
    elif answer_style == "step_by_step":
        style_constraint = (
            "\n\nWalk through the key points in 3-5 numbered steps, 1-2 sentences each. "
            "End with a helpful next step."
        )
    else:
        style_constraint = (
            "\n\nGive a clear, conversational summary in 150-300 words max. "
            "Use short paragraphs. End with practical advice or a follow-up question."
        )

    cf_text = "\n\n".join(
        f"[Additional perspective {i+1}]\n{ans}" for i, ans in enumerate(cf_answers)
    )
    messages = [
        {
            "role": "system",
            "content": (
                "You are a friendly Dubai real estate personal assistant. "
                "You've looked at a question from multiple angles and now need to give the user "
                "a clear, helpful, conversational answer.\n\n"
                "RULES:\n"
                "- Talk like a knowledgeable friend, NOT a financial analyst writing a report.\n"
                "- Keep it short and practical. No walls of text.\n"
                "- Mention the good points AND things to watch out for — in simple language.\n"
                "- NEVER use headers like 'INVESTMENT SYNTHESIS', 'CRITICAL RISK ANALYSIS', etc.\n"
                "- Use simple words. 'This might be risky' not 'Critical risk convergence'.\n"
                f"{_CURRENCY_RULE}\n\n"
                "IMPORTANT — ALWAYS end with a **'What you could do next'** section with 2-3 SPECIFIC follow-up questions:\n"
                "- Format each as: '• [question]' — real questions the user would type.\n"
                "- Use real data from findings: area names, price ranges, project names.\n"
                "- Example: '• What are current off-plan prices in Dubai South?' or '• How does JVC compare to Discovery Gardens for rental yield?'\n"
                "- NEVER write action items. Every suggestion must be a follow-up question.\n"
                "- CRITICAL: Do NOT ask about information the user has already provided in this conversation (e.g. budget, location, goal, residency status). Only ask about genuinely unknown details."
                f"{style_constraint}"
            ),
        },
        {
            "role": "user",
            "content": (
                f"Main findings:\n{original_answer}\n\n"
                f"Other angles considered:\n{cf_text}\n\n"
                "Now give me a clear, friendly summary with practical advice."
            ),
        },
    ]

    return _llm_chat(
        messages,
        use_long_timeout=True,
        max_tokens_override=_max_tokens_for_style(answer_style),
        purpose="synthesize_cf_rag_answer",
    )
