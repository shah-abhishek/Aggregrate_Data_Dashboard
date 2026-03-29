"""
tests/evals/test_agent_evals.py — Agent regression / eval tests.

These tests verify:
  1. Intent routing correctness (pure unit tests — no mocks needed)
  2. Guardrail + citation pipeline (mocked context)
  3. Fine-tuning dataset structure (checks data/finetune/test.jsonl if present)

Run with:
    pytest tests/evals/test_agent_evals.py -v
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest


# --------------------------------------------------------------------------- #
# 1. Intent Routing Regression Tests                                           #
# --------------------------------------------------------------------------- #

class TestIntentRoutingEvals:
    """
    Golden-set regression tests for route_intent.
    No mocks needed — pure Python logic.
    """

    GOLDEN_SET = [
        # (question, expected_intent)
        ("What is the average price per sqft in Downtown Dubai?", "aggregation_query"),
        ("Tell me about off-plan investments in Dubai Marina", "semantic"),
        ("What are the best areas for long-term ROI?", "semantic"),
        ("calculate 5% of 1500000", "calculator"),
        ("What is 50000 / 750000 * 100?", "calculator"),
        ("how many completed projects are there in JBR?", "aggregation_query"),
        ("Count of active listings in Business Bay", "aggregation_query"),
        ("list all properties in Palm Jumeirah", "aggregation_query"),
        ("top 10 most expensive areas in Dubai", "aggregation_query"),
        ("hello, i need help", "discovery"),
        ("i want to invest but i'm not sure where to start", "discovery"),
        ("hi there", "discovery"),
    ]

    def _route(self, question: str) -> dict:
        from app.agent.nodes import route_intent
        return route_intent({"question": question, "reasoning_trace": []})

    @pytest.mark.parametrize("question,expected_intent", GOLDEN_SET)
    def test_intent_routing_golden_set(self, question: str, expected_intent: str):
        result = self._route(question)
        assert result["intent"] == expected_intent, (
            f"Question: {question!r}\n"
            f"Expected intent: {expected_intent!r}\n"
            f"Got intent:      {result['intent']!r}"
        )

    def test_routing_always_returns_trace(self):
        result = self._route("Any question about real estate in Dubai")
        assert len(result["reasoning_trace"]) >= 1
        assert any("INTENT:" in t for t in result["reasoning_trace"])


# --------------------------------------------------------------------------- #
# 2. Guardrail + Citation Regression Tests                                     #
# --------------------------------------------------------------------------- #

class TestGuardrailEvals:
    """
    Regression tests for the guardrail node:
    - PII redaction
    - Citation creation from context rows
    - Coverage assessment
    """

    def _guardrail(self, answer: str, context_rows: list[dict]) -> dict:
        from app.agent.nodes import guardrail
        return guardrail({"answer": answer, "context_rows": context_rows, "reasoning_trace": []})

    def test_email_is_redacted(self):
        result = self._guardrail(
            answer="Contact john.doe@realestate.ae for more info.",
            context_rows=[],
        )
        assert "john.doe@realestate.ae" not in result["answer"]
        assert "[REDACTED]" in result["answer"]

    def test_phone_is_redacted(self):
        result = self._guardrail(
            answer="Call +971501234567 to book a viewing.",
            context_rows=[],
        )
        # The raw number must be gone — redacted as [PHONE] or [ID] depending on regex order
        assert "+971501234567" not in result["answer"]
        assert "971501234567" not in result["answer"]

    def test_citations_built_from_context(self):
        context = [
            {
                "content": "JBR Q4 2025 price report: avg AED 2,400/sqft",
                "source_object_key": "raw/JBR_Q4_2025.csv",
                "metadata": {"title": "JBR Q4 Report"},
            },
            {
                "content": "Marina monthly transactions: 450 units",
                "source_object_key": "raw/Marina_txn.csv",
                "metadata": {"title": "Marina Transactions"},
            },
        ]
        result = self._guardrail(
            answer="JBR prices have increased. Marina transactions are high.",
            context_rows=context,
        )
        assert len(result["citations"]) == 2
        assert result["coverage"] in ("low", "moderate", "high")

    def test_guardrail_trace_appended(self):
        result = self._guardrail("Some answer.", context_rows=[])
        assert any("GUARDRAIL" in t for t in result["reasoning_trace"])


# --------------------------------------------------------------------------- #
# 3. Fine-Tuning Dataset Structure Tests                                       #
# --------------------------------------------------------------------------- #

class TestFinetuneDatasetQuality:
    """
    If data/finetune/test.jsonl exists (generated by build_finetune_dataset.py),
    assert every record conforms to the expected schema.
    """

    TEST_JSONL = Path(__file__).parent.parent.parent / "data" / "finetune" / "test.jsonl"

    @pytest.mark.skipif(
        not Path(__file__).parent.parent.parent.joinpath("data", "finetune", "test.jsonl").exists(),
        reason="data/finetune/test.jsonl not found — run build_finetune_dataset.py first",
    )
    def test_all_records_have_messages_field(self):
        records = self._load()
        for i, rec in enumerate(records):
            assert "messages" in rec, f"Record {i} missing 'messages' field"

    @pytest.mark.skipif(
        not Path(__file__).parent.parent.parent.joinpath("data", "finetune", "test.jsonl").exists(),
        reason="data/finetune/test.jsonl not found — run build_finetune_dataset.py first",
    )
    def test_all_records_have_correct_roles(self):
        records = self._load()
        required_roles = {"system", "user", "assistant"}
        for i, rec in enumerate(records):
            roles = {m["role"] for m in rec["messages"]}
            missing = required_roles - roles
            assert not missing, (
                f"Record {i} missing roles: {missing}. "
                f"Roles present: {roles}"
            )

    @pytest.mark.skipif(
        not Path(__file__).parent.parent.parent.joinpath("data", "finetune", "test.jsonl").exists(),
        reason="data/finetune/test.jsonl not found — run build_finetune_dataset.py first",
    )
    def test_no_pii_in_records(self):
        import re
        email_pattern = re.compile(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+")
        records = self._load()
        for i, rec in enumerate(records):
            for msg in rec["messages"]:
                content = msg["content"]
                match = email_pattern.search(content)
                assert match is None, (
                    f"Record {i} contains un-scrubbed email: {match.group()!r}. "
                    f"Role: {msg['role']}"
                )

    @pytest.mark.skipif(
        not Path(__file__).parent.parent.parent.joinpath("data", "finetune", "test.jsonl").exists(),
        reason="data/finetune/test.jsonl not found — run build_finetune_dataset.py first",
    )
    def test_records_have_metadata(self):
        records = self._load()
        for i, rec in enumerate(records):
            assert "metadata" in rec, f"Record {i} missing 'metadata' field"
            meta = rec["metadata"]
            assert "conversation_id" in meta, f"Record {i} metadata missing 'conversation_id'"
            assert "intent" in meta, f"Record {i} metadata missing 'intent'"

    @pytest.mark.skipif(
        not Path(__file__).parent.parent.parent.joinpath("data", "finetune", "test.jsonl").exists(),
        reason="data/finetune/test.jsonl not found — run build_finetune_dataset.py first",
    )
    def test_no_empty_content(self):
        records = self._load()
        for i, rec in enumerate(records):
            for msg in rec["messages"]:
                assert msg["content"].strip(), (
                    f"Record {i} has empty content for role '{msg['role']}'"
                )

    def _load(self) -> list[dict]:
        records = []
        with self.TEST_JSONL.open(encoding="utf-8") as fh:
            for line_no, line in enumerate(fh, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError as exc:
                    pytest.fail(f"Invalid JSON on line {line_no}: {exc}")
        assert records, "test.jsonl is empty"
        return records


# --------------------------------------------------------------------------- #
# 4. PII Scrubber Unit Tests                                                   #
# --------------------------------------------------------------------------- #

class TestPIIScrubber:
    """Direct unit tests for the scrub_pii function in build_finetune_dataset."""

    def _scrub(self, text: str) -> str:
        from scripts.build_finetune_dataset import scrub_pii
        return scrub_pii(text)

    def test_email_scrubbed(self):
        result = self._scrub("Contact me at user@test.com for details.")
        assert "user@test.com" not in result
        assert "[EMAIL]" in result

    def test_uae_mobile_scrubbed(self):
        result = self._scrub("Call me at +971501234567 anytime.")
        assert "+971501234567" not in result
        assert "[PHONE]" in result

    def test_no_false_positive_on_prices(self):
        # Prices like "AED 2,400" should NOT be scrubbed
        result = self._scrub("Average price: AED 2400 per sqft")
        assert "2400" in result

    def test_no_pii_unchanged(self):
        text = "The Dubai Marina has some of the best rental yields."
        assert self._scrub(text) == text
