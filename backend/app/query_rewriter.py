"""BE-RAG-02: LLM-based query rewriting for improved retrieval.

Rewrites vague or underspecified user questions into more precise
search queries before they enter the hybrid retrieval pipeline.

Toggle via QUERY_REWRITER_ENABLED=true.
"""

from __future__ import annotations

import logging
import time

from app.settings import settings

logger = logging.getLogger("uvicorn.error")

_REWRITE_SYSTEM_PROMPT = (
    "You are a search query optimizer for a Dubai and UAE knowledge base covering real estate, business formation, and taxes. "
    "Your job is to rewrite the user's question into a more precise search query "
    "that will retrieve better results from a vector + keyword hybrid search.\n\n"
    "Rules:\n"
    "- Expand vague terms with Dubai/UAE real estate, business setup, or tax context as appropriate\n"
    "- Add relevant qualifiers (location, property type, company type, tax type, time period) when implied\n"
    "- Keep the rewritten query concise (1-2 sentences max)\n"
    "- Preserve the user's original intent exactly\n"
    "- If the query is already specific enough, return it unchanged\n"
    "- Output ONLY the rewritten query, nothing else\n"
    "- Do NOT add quotes or prefixes like 'Rewritten:'\n"
)


def rewrite_query(
    question: str,
    history: list[dict] | None = None,
) -> tuple[str, dict[str, float]]:
    """Rewrite a user question into an optimized retrieval query.

    Args:
        question: The original user question.
        history: Optional conversation history for context.

    Returns:
        (rewritten_query, timings) where timings includes rewriter_ms.
        Falls back to the original question on any error.
    """
    if not question or not question.strip():
        return question, {"rewriter_ms": 0.0}

    # Import here to avoid circular dependency (ollama -> settings, query_rewriter -> ollama)
    from app.ollama import _llm_chat

    started = time.perf_counter()

    # Build context from recent history if available
    history_context = ""
    if history:
        recent = history[-4:]
        parts = []
        for msg in recent:
            role = msg.get("role", "user")
            content = str(msg.get("content", ""))[:200]
            if content:
                parts.append(f"{role}: {content}")
        if parts:
            history_context = f"\n\nRecent conversation context:\n" + "\n".join(parts)

    messages = [
        {"role": "system", "content": _REWRITE_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": f"Original question: {question}{history_context}",
        },
    ]

    try:
        rewritten = _llm_chat(
            messages,
            max_tokens_override=150,
            purpose="query_rewrite",
        )
        rewritten = rewritten.strip()

        # Sanity checks: if the LLM returned something unreasonable, fall back
        if not rewritten or len(rewritten) > len(question) * 5 or len(rewritten) < 3:
            rewritten = question

        elapsed_ms = (time.perf_counter() - started) * 1000.0
        logger.info(
            "query_rewrite original_len=%d rewritten_len=%d elapsed_ms=%.1f original=%r rewritten=%r",
            len(question),
            len(rewritten),
            elapsed_ms,
            question[:100],
            rewritten[:100],
        )
        return rewritten, {"rewriter_ms": elapsed_ms}

    except Exception as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        logger.warning(
            "query_rewrite_failed elapsed_ms=%.1f error=%s, using original query",
            elapsed_ms,
            exc,
        )
        return question, {"rewriter_ms": elapsed_ms}
