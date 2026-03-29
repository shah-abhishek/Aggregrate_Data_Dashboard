"""
Unit tests for CoT & CF-RAG helpers in app/ollama.py.
All LLM calls are mocked — no live Ollama instance required.
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch


def _make_mock_completion(content: str):
    """Build a fake openai completions response."""
    choice = MagicMock()
    choice.message.content = content
    resp = MagicMock()
    resp.choices = [choice]
    return resp


# ---------------------------------------------------------------------------
# generate_counterfactuals
# ---------------------------------------------------------------------------

class TestGenerateCounterfactuals:
    def test_returns_list_of_questions(self):
        mock_resp = _make_mock_completion(
            "What if vacancy rates triple?\nWhat if construction costs double?\nWhat if interest rates rise 3%?"
        )
        with patch("app.ollama._client") as mock_client_fn:
            mock_client = MagicMock()
            mock_client.chat.completions.create.return_value = mock_resp
            mock_client_fn.return_value = mock_client

            from app.ollama import generate_counterfactuals
            result = generate_counterfactuals("Is JBR profitable?", n=3)

        assert isinstance(result, list)
        assert len(result) == 3
        assert all(isinstance(q, str) for q in result)

    def test_respects_n_limit(self):
        mock_resp = _make_mock_completion(
            "What if prices drop?\nWhat if rents fall?\nWhat if demand shrinks?\nWhat if taxes rise?"
        )
        with patch("app.ollama._client") as mock_client_fn:
            mock_client = MagicMock()
            mock_client.chat.completions.create.return_value = mock_resp
            mock_client_fn.return_value = mock_client

            from app.ollama import generate_counterfactuals
            result = generate_counterfactuals("Any question?", n=2)

        assert len(result) <= 2

    def test_strips_numbering(self):
        mock_resp = _make_mock_completion("1. First question\n2. Second question\n3. Third question")
        with patch("app.ollama._client") as mock_client_fn:
            mock_client = MagicMock()
            mock_client.chat.completions.create.return_value = mock_resp
            mock_client_fn.return_value = mock_client

            from app.ollama import generate_counterfactuals
            result = generate_counterfactuals("question", n=3)

        for q in result:
            assert not q[0].isdigit(), f"Numbering not stripped from: {q!r}"


# ---------------------------------------------------------------------------
# synthesize_cf_rag_answer
# ---------------------------------------------------------------------------

class TestSynthesizeCfRagAnswer:
    def test_returns_original_when_no_cf_answers(self):
        from app.ollama import synthesize_cf_rag_answer
        result = synthesize_cf_rag_answer("Primary answer.", [])
        assert result == "Primary answer."

    def test_calls_llm_when_cf_answers_present(self):
        mock_resp = _make_mock_completion("Synthesised recommendation: Hold.")
        with patch("app.ollama._client") as mock_client_fn:
            mock_client = MagicMock()
            mock_client.chat.completions.create.return_value = mock_resp
            mock_client_fn.return_value = mock_client

            from app.ollama import synthesize_cf_rag_answer
            result = synthesize_cf_rag_answer("Primary.", ["CF answer 1", "CF answer 2"])

        assert "Hold" in result
        mock_client.chat.completions.create.assert_called_once()


# ---------------------------------------------------------------------------
# chat_with_cot_context
# ---------------------------------------------------------------------------

class TestChatWithCotContext:
    def test_includes_cot_steps_in_system_prompt(self):
        """Verify the system prompt references all 6 CoT steps."""
        captured_messages = []

        def fake_create(**kwargs):
            captured_messages.extend(kwargs.get("messages", []))
            return _make_mock_completion("Step 1 — Balance Sheet Review: ...\nFinal: Buy.")

        with patch("app.ollama._client") as mock_client_fn:
            mock_client = MagicMock()
            mock_client.chat.completions.create.side_effect = fake_create
            mock_client_fn.return_value = mock_client

            from app.ollama import chat_with_cot_context
            result = chat_with_cot_context(
                question="Is this profitable?",
                context_rows=[{"content": "Revenue: 5M AED", "metadata": {}}],
                counterfactual_rows=[],
                history=None,
                memory_profile={"risk_tolerance_score": 0.6, "tracked_entities": []},
                answer_style="long_summary",
            )

        system_msg = next(m["content"] for m in captured_messages if m["role"] == "system")
        for step in ["Step 1", "Step 2", "Step 3", "Step 4", "Step 5", "Step 6"]:
            assert step in system_msg, f"Missing {step} in system prompt"

    def test_memory_profile_included_in_context(self):
        captured = []

        def fake_create(**kwargs):
            captured.extend(kwargs.get("messages", []))
            return _make_mock_completion("Hold.")

        with patch("app.ollama._client") as mock_client_fn:
            mock_client = MagicMock()
            mock_client.chat.completions.create.side_effect = fake_create
            mock_client_fn.return_value = mock_client

            from app.ollama import chat_with_cot_context
            chat_with_cot_context(
                question="Analyse JBR offices.",
                context_rows=[],
                counterfactual_rows=[],
                memory_profile={"risk_tolerance_score": 0.8, "tracked_entities": [{"type": "zone", "value": "JBR"}]},
            )

        system_content = " ".join(m["content"] for m in captured if m["role"] == "system")
        assert "80%" in system_content  # risk tolerance rendered as percentage
        assert "JBR" in system_content
