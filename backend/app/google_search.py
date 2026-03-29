from __future__ import annotations

import json
import logging
import re
from urllib.parse import urlparse

from app.settings import settings

logger = logging.getLogger("uvicorn.error")


_RELATIVE_DATE_RE = re.compile(
    r"\b(\d+)\s+(minute|hour|day|week|month|year)s?\s+ago\b",
    re.IGNORECASE,
)


def _extract_json_array(text: str) -> list[dict]:
    raw = (text or "").strip()
    if not raw:
        return []

    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)

    start = raw.find("[")
    end = raw.rfind("]")
    if start < 0 or end < start:
        return []

    try:
        payload = json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return []

    if not isinstance(payload, list):
        return []
    return [item for item in payload if isinstance(item, dict)]

def _build_query_variants(question: str, attempts: int) -> list[str]:
    base = (question or "").strip()
    if not base:
        return []
    candidates = [
        base,
        f"{base} latest",
        f"{base} news",
        f"{base} market impact",
        f"{base} official update",
    ]
    out: list[str] = []
    for candidate in candidates:
        normalized = " ".join(candidate.split())
        if normalized and normalized not in out:
            out.append(normalized)
        if len(out) >= attempts:
            break
    return out


def _extract_published_hint(item: dict, snippet: str) -> str | None:
    for key in ("date", "published_date", "published", "last_updated", "timestamp"):
        raw = str(item.get(key) or "").strip()
        if raw:
            return raw

    snippet_text = (snippet or "").strip()
    lowered = snippet_text.lower()
    if lowered.startswith("yesterday"):
        return "yesterday"
    if lowered.startswith("today"):
        return "today"
    match = _RELATIVE_DATE_RE.search(snippet_text)
    if match:
        return match.group(0)
    return None


def _is_domain_allowed(url: str) -> bool:
    """Check if a URL's domain is in the allowlist. Empty allowlist = all pass."""
    allowed = settings.allowed_domains
    if not allowed or (len(allowed) == 1 and allowed[0] == ""):
        return True
    try:
        domain = urlparse(url).netloc.lower()
        return any(
            domain == d.lower() or domain.endswith("." + d.lower())
            for d in allowed
        )
    except Exception:
        return False


def _search_web_anthropic(
    question: str,
    max_results: int = 3,
    recency_days: int | None = None,
) -> list[dict]:
    api_key = settings.anthropic_api_key.strip()
    if not api_key:
        return []

    try:
        import anthropic as _anthropic
    except Exception:
        logger.exception("anthropic_import_failed_for_web_search")
        return []

    num = max(1, min(max_results, 10))
    recency_hint = (
        f"Prefer sources published within the last {recency_days} days when possible."
        if recency_days is not None and recency_days > 0
        else "Prefer the most recent reputable sources."
    )

    prompt = (
        f"Search the web for information about: {question}\n\n"
        f"{recency_hint}\n"
        "Provide a clear, factual answer based on what you find."
    )

    try:
        client = _anthropic.Anthropic(api_key=api_key)
        response = client.messages.create(
            model=settings.anthropic_chat_model,
            max_tokens=1200,
            tools=[
                {
                    "type": "web_search_20250305",
                    "name": "web_search",
                    "max_uses": 1,
                }
            ],
            messages=[{"role": "user", "content": prompt}],
        )
    except Exception:
        logger.exception(
            "anthropic_web_search_request_failed question_chars=%s",
            len(question or ""),
        )
        return []

    # Extract structured sources from web_search_tool_result blocks
    source_items: list[dict] = []
    text_parts: list[str] = []

    for block in getattr(response, "content", []) or []:
        btype = getattr(block, "type", "")

        if btype == "web_search_tool_result":
            for result_item in (getattr(block, "content", []) or []):
                url = str(getattr(result_item, "url", "") or "").strip()
                if url and not _is_domain_allowed(url):
                    continue
                source_items.append({
                    "title": str(getattr(result_item, "title", "") or "").strip(),
                    "link": url,
                    "published_date": str(getattr(result_item, "page_age", "") or "").strip() or None,
                })

        elif btype == "text":
            text_parts.append(getattr(block, "text", "") or "")

    synthesized_text = " ".join(text_parts).strip()

    out: list[dict] = []
    if source_items:
        # Use real URLs from web_search_tool_result; synthesized text is the shared snippet
        snippet = synthesized_text[:800] if synthesized_text else ""
        for item in source_items[:num]:
            out.append({
                "title": item["title"],
                "snippet": snippet,
                "link": item["link"],
                "published_date": item["published_date"],
                "recency_days_hint": recency_days if recency_days and recency_days > 0 else None,
            })
    elif synthesized_text:
        # No structured sources returned — use synthesized text as a single result
        out.append({
            "title": question,
            "snippet": synthesized_text[:800],
            "link": "",
            "published_date": None,
            "recency_days_hint": recency_days if recency_days and recency_days > 0 else None,
        })

    preview = [
        {
            "title": (item.get("title") or "")[:120],
            "link": (item.get("link") or "")[:240],
            "snippet": (item.get("snippet") or "")[:180],
        }
        for item in out[:3]
    ]
    logger.info(
        "anthropic_web_search_results requested=%s returned=%s question_chars=%s preview=%s",
        num,
        len(out),
        len(question or ""),
        json.dumps(preview, ensure_ascii=True),
    )
    return out


def search_web(
    question: str,
    max_results: int = 3,
    recency_days: int | None = None,
) -> list[dict]:
    return _search_web_anthropic(question, max_results=max_results, recency_days=recency_days)


def search_web_multi(
    question: str,
    max_results: int = 3,
    attempts: int | None = None,
    recency_days: int | None = None,
) -> tuple[list[dict], dict[str, int]]:
    target_attempts = attempts if attempts is not None else settings.web_search_attempts
    try:
        target_attempts = int(target_attempts)
    except (TypeError, ValueError):
        target_attempts = settings.web_search_attempts
    target_attempts = max(1, min(target_attempts, 5))

    query_variants = _build_query_variants(question, target_attempts)
    if not query_variants:
        return [], {"web_attempts": 0, "web_attempt_target": target_attempts}

    merged: list[dict] = []
    seen_keys: set[str] = set()
    executed = 0

    for variant in query_variants:
        executed += 1
        hits = search_web(variant, max_results=max_results, recency_days=recency_days)
        for item in hits:
            key = str(item.get("link") or "").strip() or str(item.get("title") or "").strip().lower()
            if key and key in seen_keys:
                continue
            if key:
                seen_keys.add(key)
            merged.append(item)

    return merged, {"web_attempts": executed, "web_attempt_target": target_attempts}


def search_google_programmable(question: str, max_results: int = 3) -> list[dict]:
    return search_web(question, max_results=max_results)
