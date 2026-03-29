"""
Unit tests for agent nodes (app/agent/nodes.py).
All DB and LLM calls are mocked — no live services required.
"""
from __future__ import annotations

import pytest


# ---------------------------------------------------------------------------
# Tests for route_intent node
# ---------------------------------------------------------------------------

class TestRouteIntent:
    def _call(self, question: str) -> dict:
        from app.agent.nodes import route_intent
        state = {
            "question": question,
            "reasoning_trace": [],
        }
        return route_intent(state)

    def test_semantic_intent_default(self):
        result = self._call("Tell me about the Downtown Dubai project pipeline")
        assert result["intent"] == "semantic"
        assert any("INTENT:" in t for t in result["reasoning_trace"])

    def test_calculator_intent_detected(self):
        result = self._call("calculate the ROI: 50000 / 750000 * 100")
        assert result["intent"] == "calculator"
        assert any("INTENT: calculator" in t for t in result["reasoning_trace"])

    def test_sql_intent_detected(self):
        result = self._call("how many active projects are there in total?")
        assert result["intent"] == "aggregation_query"
        assert any("aggregation_query" in t for t in result["reasoning_trace"])

    def test_trend_analysis_intent_detected(self):
        result = self._call("Show me the transaction trend for Business Bay over the last 12 months")
        assert result["intent"] == "trend_analysis"
        assert any("trend_analysis" in t for t in result["reasoning_trace"])

    def test_trace_appended(self):
        result = self._call("tell me about Dubai real estate")
        assert len(result["reasoning_trace"]) >= 1


# ---------------------------------------------------------------------------
# Tests for calculator_tool
# ---------------------------------------------------------------------------

class TestCalculatorTool:
    def _call(self, expr: str) -> dict:
        from app.agent.tools import calculator_tool
        return calculator_tool(expr)

    def test_simple_addition(self):
        r = self._call("2 + 2")
        assert r["result"] == 4.0

    def test_percentage_calculation(self):
        r = self._call("50000 / 1000000 * 100")
        assert abs(r["result"] - 5.0) < 1e-9

    def test_power(self):
        r = self._call("2 ** 10")
        assert r["result"] == 1024.0

    def test_invalid_expression_returns_error(self):
        r = self._call("import os")
        assert "error" in r

    def test_division_by_zero(self):
        r = self._call("1 / 0")
        assert "error" in r

    def test_unsafe_function_call_blocked(self):
        r = self._call("abs(-5)")
        assert "error" in r


# ---------------------------------------------------------------------------
# Tests for retrieve node (mocked DB)
# ---------------------------------------------------------------------------

class TestRetrieveNode:
    @pytest.mark.asyncio
    async def test_retrieve_semantic_calls_hybrid_search(self, monkeypatch):
        """retrieve() should call personalized_hybrid_search for semantic intent."""
        calls = []

        async def fake_hybrid_search(conn, query, top_k, profile=None):
            calls.append({"query": query, "top_k": top_k})
            return [{"content": "Fake result", "metadata": {}}], {}

        monkeypatch.setattr(
            "app.agent.tools.personalized_hybrid_search",
            fake_hybrid_search,
        )

        # Create a minimal mock pool
        import asyncio
        from unittest.mock import AsyncMock, MagicMock

        mock_conn = MagicMock()
        mock_pool = MagicMock()
        mock_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

        from app.agent.nodes import retrieve
        state = {
            "question": "What is the best area to invest in?",
            "intent": "semantic",
            "top_k": 5,
            "user_profile": None,
            "db_pool": mock_pool,
            "reasoning_trace": [],
            "timings_ms": {},
        }
        result = await retrieve(state)
        assert len(calls) == 1
        assert calls[0]["top_k"] == 5
        assert len(result["context_rows"]) == 1

    @pytest.mark.asyncio
    async def test_retrieve_semantic_augments_with_web_for_current_event_query(self, monkeypatch):
        async def fake_hybrid_search(conn, query, top_k, profile=None):
            return [{"content": "DB row", "metadata": {"title": "DB Source"}}], {}

        monkeypatch.setattr(
            "app.agent.tools.personalized_hybrid_search",
            fake_hybrid_search,
        )

        web_calls = []

        def fake_search_web(question, max_results=3):
            web_calls.append({"question": question, "max_results": max_results})
            return [
                {
                    "title": "Iran conflict latest update",
                    "snippet": "Regional tensions affect investor sentiment.",
                    "link": "https://example.com/news",
                }
            ]

        monkeypatch.setattr("app.agent.nodes.search_web", fake_search_web)

        from unittest.mock import AsyncMock, MagicMock

        mock_conn = MagicMock()
        mock_pool = MagicMock()
        mock_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

        from app.agent.nodes import retrieve

        state = {
            "question": "is there any impact of current iran war on property?",
            "intent": "semantic",
            "top_k": 8,
            "user_profile": None,
            "db_pool": mock_pool,
            "reasoning_trace": [],
            "timings_ms": {},
        }

        result = await retrieve(state)
        assert len(web_calls) == 1
        assert len(result["context_rows"]) >= 2
        assert any("semantic+web" in t for t in result["reasoning_trace"])

    @pytest.mark.asyncio
    async def test_retrieve_semantic_does_not_call_web_for_non_current_query(self, monkeypatch):
        async def fake_hybrid_search(conn, query, top_k, profile=None):
            return [{"content": "DB row", "metadata": {"title": "DB Source"}}], {}

        monkeypatch.setattr(
            "app.agent.tools.personalized_hybrid_search",
            fake_hybrid_search,
        )

        web_calls = []

        def fake_search_web(question, max_results=3):
            web_calls.append({"question": question, "max_results": max_results})
            return []

        monkeypatch.setattr("app.agent.nodes.search_web", fake_search_web)

        from unittest.mock import AsyncMock, MagicMock

        mock_conn = MagicMock()
        mock_pool = MagicMock()
        mock_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

        from app.agent.nodes import retrieve

        state = {
            "question": "average price of 2 bedroom apartments in dubai marina",
            "intent": "semantic",
            "top_k": 8,
            "user_profile": None,
            "db_pool": mock_pool,
            "reasoning_trace": [],
            "timings_ms": {},
        }

        result = await retrieve(state)
        assert web_calls == []
        assert len(result["context_rows"]) == 1

    @pytest.mark.asyncio
    async def test_retrieve_semantic_prefers_web_rows_for_current_query(self, monkeypatch):
        async def fake_hybrid_search(conn, query, top_k, profile=None):
            return [
                {"content": "Historical DB row", "source_object_key": "raw/historical.csv", "metadata": {"title": "DB Source"}}
            ], {}

        monkeypatch.setattr(
            "app.agent.tools.personalized_hybrid_search",
            fake_hybrid_search,
        )

        def fake_search_web_multi(question, max_results=3, attempts=None):
            return (
                [
                    {
                        "title": "Current market update",
                        "snippet": "Dubai Marina and Downtown Dubai saw recent momentum.",
                        "link": "https://example.com/current-market",
                    }
                ],
                {"web_attempts": 1},
            )

        monkeypatch.setattr("app.agent.nodes.search_web_multi", fake_search_web_multi)

        from unittest.mock import AsyncMock, MagicMock

        mock_conn = MagicMock()
        mock_pool = MagicMock()
        mock_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

        from app.agent.nodes import retrieve

        state = {
            "question": "what are the current real estate market trends in downtown dubai and dubai marina?",
            "intent": "semantic",
            "top_k": 6,
            "user_profile": None,
            "db_pool": mock_pool,
            "reasoning_trace": [],
            "timings_ms": {},
            "web_search_mode": "auto",
        }

        result = await retrieve(state)
        assert result["context_rows"][0]["source_object_key"] == "https://example.com/current-market"
        assert len(result["context_rows"]) == 1

    @pytest.mark.asyncio
    async def test_retrieve_semantic_web_mode_on_forces_web(self, monkeypatch):
        async def fake_hybrid_search(conn, query, top_k, profile=None):
            return [{"content": "DB row", "metadata": {"title": "DB Source"}}], {}

        monkeypatch.setattr(
            "app.agent.tools.personalized_hybrid_search",
            fake_hybrid_search,
        )

        web_calls = []

        def fake_search_web(question, max_results=3):
            web_calls.append({"question": question, "max_results": max_results})
            return [{"title": "Market update", "snippet": "fresh", "link": "https://example.com"}]

        monkeypatch.setattr("app.agent.nodes.search_web", fake_search_web)

        from unittest.mock import AsyncMock, MagicMock

        mock_conn = MagicMock()
        mock_pool = MagicMock()
        mock_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

        from app.agent.nodes import retrieve

        state = {
            "question": "average price of 2 bedroom apartments in dubai marina",
            "intent": "semantic",
            "top_k": 8,
            "web_search_mode": "on",
            "user_profile": None,
            "db_pool": mock_pool,
            "reasoning_trace": [],
            "timings_ms": {},
        }

        result = await retrieve(state)
        assert len(web_calls) == 1
        assert len(result["context_rows"]) >= 2

    @pytest.mark.asyncio
    async def test_retrieve_semantic_web_mode_off_disables_web(self, monkeypatch):
        async def fake_hybrid_search(conn, query, top_k, profile=None):
            return [{"content": "DB row", "metadata": {"title": "DB Source"}}], {}

        monkeypatch.setattr(
            "app.agent.tools.personalized_hybrid_search",
            fake_hybrid_search,
        )

        web_calls = []

        def fake_search_web(question, max_results=3):
            web_calls.append({"question": question, "max_results": max_results})
            return [{"title": "Should not be called", "snippet": "", "link": ""}]

        monkeypatch.setattr("app.agent.nodes.search_web", fake_search_web)

        from unittest.mock import AsyncMock, MagicMock

        mock_conn = MagicMock()
        mock_pool = MagicMock()
        mock_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

        from app.agent.nodes import retrieve

        state = {
            "question": "is there any impact of current iran war on property?",
            "intent": "semantic",
            "top_k": 8,
            "web_search_mode": "off",
            "user_profile": None,
            "db_pool": mock_pool,
            "reasoning_trace": [],
            "timings_ms": {},
        }

        result = await retrieve(state)
        assert web_calls == []
        assert len(result["context_rows"]) == 1

    @pytest.mark.asyncio
    async def test_retrieve_calculator_returns_synthetic_row(self):
        from app.agent.nodes import retrieve
        state = {
            "question": "calculate 5% of 1000000",
            "intent": "calculator",
            "top_k": 5,
            "user_profile": None,
            "db_pool": None,
            "reasoning_trace": [],
            "timings_ms": {},
        }
        result = await retrieve(state)
        assert len(result["context_rows"]) == 1
        content = result["context_rows"][0]["content"]
        # 5% of 1,000,000 = 50000.0
        assert "50000" in content or "result" in content.lower()


    @pytest.mark.asyncio
    async def test_retrieve_handles_missing_pool_gracefully(self):
        from app.agent.nodes import retrieve
        state = {
            "question": "any question",
            "intent": "semantic",
            "top_k": 5,
            "user_profile": None,
            "db_pool": None,   # No pool
            "reasoning_trace": [],
            "timings_ms": {},
        }
        result = await retrieve(state)
        # Should not raise; context_rows will be empty
        assert result["context_rows"] == []
        assert any("failed" in t.lower() for t in result["reasoning_trace"])


# ---------------------------------------------------------------------------
# Tests for guardrail node
# ---------------------------------------------------------------------------

class TestGuardrailNode:
    def test_guardrail_builds_citations(self):
        from app.agent.nodes import guardrail
        state = {
            "answer": "JBR prices have increased by 15%.",
            "context_rows": [
                {"content": "JBR Q4 2025 report", "source_object_key": "raw/report.csv", "metadata": {"title": "JBR Report"}},
            ],
            "reasoning_trace": [],
        }
        result = guardrail(state)
        assert len(result["citations"]) == 1
        assert result["coverage"] in ("low", "moderate", "high")
        assert "GUARDRAIL" in result["reasoning_trace"][-1]

    def test_guardrail_redacts_email(self):
        from app.agent.nodes import guardrail
        state = {
            "answer": "Contact user@example.com for more info.",
            "context_rows": [],
            "reasoning_trace": [],
        }
        result = guardrail(state)
        assert "user@example.com" not in result["answer"]
        assert "[REDACTED]" in result["answer"]


class TestCotGenerateFallbacks:
    def test_cot_generate_uses_direct_context_when_web_off_and_sparse(self, monkeypatch):
        from app.agent.nodes import cot_generate

        def fail_cot(*args, **kwargs):
            raise AssertionError("chat_with_cot_context should not be called")

        def fake_chat_with_context(question, context_rows, history, answer_style="short_summary"):
            return "direct fallback answer"

        monkeypatch.setattr("app.agent.nodes.chat_with_cot_context", fail_cot)
        monkeypatch.setattr("app.agent.nodes.chat_with_context", fake_chat_with_context)

        result = cot_generate(
            {
                "question": "Compare warehouse sales in DIP vs Al Quoz over the last 36 months",
                "context_rows": [{"content": "row 1"}],
                "counterfactual_contexts": [],
                "counterfactual_questions": [],
                "history": [],
                "answer_style": "long_summary",
                "web_search_mode": "off",
                "reasoning_trace": [],
                "timings_ms": {},
            }
        )

        assert result["answer"] == "direct fallback answer"
        assert any("web search disabled" in step.lower() for step in result["reasoning_trace"])

    def test_cot_generate_falls_back_to_direct_context_after_exception(self, monkeypatch):
        from app.agent.nodes import cot_generate

        def fail_cot(*args, **kwargs):
            raise RuntimeError("synthetic cot failure")

        def fake_chat_with_context(question, context_rows, history, answer_style="short_summary"):
            return "recovered answer"

        monkeypatch.setattr("app.agent.nodes.chat_with_cot_context", fail_cot)
        monkeypatch.setattr("app.agent.nodes.chat_with_context", fake_chat_with_context)

        result = cot_generate(
            {
                "question": "Tell me about Dubai Marina",
                "context_rows": [{"content": "row 1"} for _ in range(12)],
                "counterfactual_contexts": [[]],
                "counterfactual_questions": ["cf"],
                "history": [],
                "answer_style": "short_summary",
                "web_search_mode": "on",
                "reasoning_trace": [],
                "timings_ms": {},
            }
        )

        assert result["answer"] == "recovered answer"
        assert any("fallback" in step.lower() for step in result["reasoning_trace"])

    def test_cot_generate_returns_quota_message(self, monkeypatch):
        from app.agent.nodes import cot_generate

        quota_error = RuntimeError(
            "Error code: 400 - You have reached your specified API usage limits. "
            "You will regain access on 2026-04-01 at 00:00 UTC."
        )

        def fail_cot(*args, **kwargs):
            raise quota_error

        monkeypatch.setattr("app.agent.nodes.chat_with_cot_context", fail_cot)

        result = cot_generate(
            {
                "question": "Tell me about Dubai Marina",
                "context_rows": [{"content": "row 1"} for _ in range(12)],
                "counterfactual_contexts": [[]],
                "counterfactual_questions": ["cf"],
                "history": [],
                "answer_style": "short_summary",
                "web_search_mode": "on",
                "reasoning_trace": [],
                "timings_ms": {},
            }
        )

        assert "quota has been exceeded" in result["answer"].lower()
        assert "2026-04-01" in result["answer"]
