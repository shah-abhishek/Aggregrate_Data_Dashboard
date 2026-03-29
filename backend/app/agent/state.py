"""AgentState TypedDict — the shared state object flowing through the LangGraph graph."""
from __future__ import annotations

from typing import Any
from typing_extensions import TypedDict


class AgentState(TypedDict, total=False):
    # ---- Input fields ----
    question: str
    conversation_id: str
    user_id: str | None
    user_profile: dict | None          # from user_profiles / onboarding
    memory_profile: dict | None        # from user_memory_profiles (persistent long-term context)
    history: list[dict]                # recent chat messages [{role, content}]
    answer_style: str                  # "short_summary" | "long_summary" | "step_by_step"
    top_k: int
    web_search_mode: str               # "off" | "auto" | "on"

    # ---- Intermediate reasoning fields ----
    intent: str                        # "trend_analysis" | "comparison_analysis" | "aggregation_query" |
                                       # "lookup_query" | "document_qa" | "financial_verdict" |
                                       # "general_rag" | "calculator" | "discovery"
    context_rows: list[dict]           # primary retrieval results
    counterfactual_questions: list[str]               # CF-RAG: generated what-if questions
    counterfactual_contexts: list[list[dict]]          # CF-RAG: evidence for each hypothesis

    # ---- Transparency / audit fields ----
    reasoning_trace: list[str]         # CoT steps that the agent recorded

    # ---- Output fields ----
    answer: str
    citations: list[dict]
    coverage: str
    safe_notice: str | None
    guardrail_notice: str | None
    analytics_payload: dict | None

    # ---- Infra / bookkeeping ----
    thread_id: str
    timings_ms: dict[str, float]
    db_pool: Any                       # asyncpg pool — injected at invocation time, not persisted
