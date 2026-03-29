"""
Unit tests for context row compaction helpers in app/search.py
and compact log rows in app/agent/nodes.py.
"""
from __future__ import annotations

import json


# ---------------------------------------------------------------------------
# _parse_kv_text
# ---------------------------------------------------------------------------

class TestParseKvText:
    def test_parses_comma_separated_kv(self):
        from app.search import _parse_kv_text
        text = "project_id: 482759286, project_name: خليج الجنوب 2, percent_completed: 41"
        result = _parse_kv_text(text)
        assert result["project_id"] == "482759286"
        assert result["project_name"] == "خليج الجنوب 2"
        assert result["percent_completed"] == "41"

    def test_handles_empty(self):
        from app.search import _parse_kv_text
        assert _parse_kv_text("") == {}
        assert _parse_kv_text("no colon here") == {}

    def test_handles_full_db_row(self):
        from app.search import _parse_kv_text
        text = (
            "project_id: 482759286, project_number: 2584, project_name: خليج الجنوب 2, "
            "developer_id: 31550449, developer_number: 1142, developer_name: مؤسسه مدينه دبى للطيران, "
            "project_status: ACTIVE, percent_completed: 41, project_start_date: 30-05-2023"
        )
        result = _parse_kv_text(text)
        assert result["project_name"] == "خليج الجنوب 2"
        assert result["project_status"] == "ACTIVE"
        assert result["percent_completed"] == "41"
        assert result["developer_name"] == "مؤسسه مدينه دبى للطيران"


# ---------------------------------------------------------------------------
# _parse_metadata with kv fallback
# ---------------------------------------------------------------------------

class TestParseMetadataKvFallback:
    def test_json_still_works(self):
        from app.search import _parse_metadata
        raw = json.dumps({"project_name": "Test", "area_name_en": "JBR"})
        result = _parse_metadata(raw)
        assert result["project_name"] == "Test"

    def test_kv_text_fallback(self):
        from app.search import _parse_metadata
        raw = "project_name: Test Project, area_name_en: Business Bay, percent_completed: 55"
        result = _parse_metadata(raw)
        assert result["project_name"] == "Test Project"
        assert result["area_name_en"] == "Business Bay"
        assert result["percent_completed"] == "55"


# ---------------------------------------------------------------------------
# _build_compact_facts with content-as-kv fallback
# ---------------------------------------------------------------------------

class TestBuildCompactFactsFromContent:
    def test_extracts_facts_from_kv_content(self):
        from app.search import _build_compact_facts
        # Simulate actual DB data: metadata is same kv text as content
        kv_text = (
            "project_id: 482759286, project_number: 2584, project_name: خليج الجنوب 2, "
            "developer_id: 31550449, developer_name: مؤسسه مدينه دبى للطيران, "
            "project_status: ACTIVE, percent_completed: 41, "
            "project_start_date: 30-05-2023, project_end_date: 30-05-2026"
        )
        facts = _build_compact_facts(kv_text, kv_text)
        assert isinstance(facts, list)
        assert len(facts) > 0
        # Should contain structured facts, not raw content
        facts_text = " ".join(facts)
        assert "Project: خليج الجنوب 2" in facts_text
        assert "Developer:" in facts_text
        assert "Status: ACTIVE" in facts_text
        # Should NOT contain raw IDs
        assert "developer_id" not in facts_text
        assert "31550449" not in facts_text

    def test_content_fallback_when_metadata_empty(self):
        from app.search import _build_compact_facts
        kv_text = (
            "project_name: My Project, developer_name: Some Dev, "
            "project_status: FINISHED, percent_completed: 100"
        )
        facts = _build_compact_facts("", kv_text)  # empty metadata
        assert len(facts) > 0
        facts_text = " ".join(facts)
        assert "Project: My Project" in facts_text

    def test_transaction_row_extraction(self):
        from app.search import _build_compact_facts
        tx_text = (
            "transaction_id: 2-190-2019-1036, procedure_name_en: Delayed Mortgage, "
            "instance_date: 15-11-2019, property_type_en: Unit, "
            "area_name_en: Al Khairan First, actual_worth: 1500000"
        )
        facts = _build_compact_facts(tx_text, tx_text)
        facts_text = " ".join(facts)
        assert "Transaction:" in facts_text
        assert "Area: Al Khairan First" in facts_text
        assert "Value: 1500000" in facts_text


# ---------------------------------------------------------------------------
# _slim_metadata
# ---------------------------------------------------------------------------

class TestSlimMetadata:
    def test_keeps_citation_keys(self):
        from app.search import _slim_metadata
        full = {
            "title": "Test Project",
            "project_name": "Proj A",
            "source_org": "DLD",
            "area_name_en": "Business Bay",
            "property_type_en": "Villa",
            # Keys that should be stripped:
            "developer_id": 12345,
            "project_description_en": "A very long description...",
            "zoning_authority_id": 5,
            "no_of_lands": 72,
            "escrow_agent_id": 1.0,
            "percent_completed": 41,
            "project_start_date": "30-05-2023",
        }
        slim = _slim_metadata(full)

        # Citation and boost keys must be kept
        assert slim["title"] == "Test Project"
        assert slim["project_name"] == "Proj A"
        assert slim["source_org"] == "DLD"
        assert slim["area_name_en"] == "Business Bay"
        assert slim["property_type_en"] == "Villa"

        # Non-citation keys must be stripped
        assert "developer_id" not in slim
        assert "project_description_en" not in slim
        assert "zoning_authority_id" not in slim
        assert "no_of_lands" not in slim
        assert "escrow_agent_id" not in slim
        assert "percent_completed" not in slim
        assert "project_start_date" not in slim

    def test_handles_json_string_metadata(self):
        from app.search import _slim_metadata
        raw = json.dumps({"title": "Tower X", "developer_id": 999, "area_name_en": "JBR"})
        slim = _slim_metadata(raw)
        assert slim["title"] == "Tower X"
        assert slim["area_name_en"] == "JBR"
        assert "developer_id" not in slim

    def test_handles_empty(self):
        from app.search import _slim_metadata
        assert _slim_metadata(None) == {}
        assert _slim_metadata("") == {}
        assert _slim_metadata({}) == {}


# ---------------------------------------------------------------------------
# _clean_context_row
# ---------------------------------------------------------------------------

class TestCleanContextRow:
    def test_metadata_is_slimmed(self):
        from app.search import _clean_context_row
        row = {
            "id": "abc",
            "content": "project_id: 123, project_name: Test, developer_id: 456",
            "metadata": json.dumps({
                "project_name": "Test",
                "developer_id": 456,
                "zoning_authority_id": 5,
                "source_org": "DLD",
                "no_of_lands": 10,
                "project_description_en": "long text" * 50,
            }),
            "rrf_score": 0.015,
        }
        cleaned = _clean_context_row(row)

        # Metadata should be a dict (not a JSON string) with only citation keys
        assert isinstance(cleaned["metadata"], dict)
        assert "project_name" in cleaned["metadata"]
        assert "source_org" in cleaned["metadata"]
        assert "developer_id" not in cleaned["metadata"]
        assert "zoning_authority_id" not in cleaned["metadata"]
        assert "project_description_en" not in cleaned["metadata"]

    def test_compact_facts_still_generated(self):
        from app.search import _clean_context_row
        row = {
            "id": "abc",
            "content": "project_id: 123",
            "metadata": json.dumps({
                "project_name": "My Project",
                "area_name_en": "Downtown",
                "project_status": "ACTIVE",
            }),
        }
        cleaned = _clean_context_row(row)
        assert isinstance(cleaned["compact_facts"], list)
        assert len(cleaned["compact_facts"]) > 0
        # project_name from metadata should appear in compact facts
        facts_text = " ".join(cleaned["compact_facts"])
        assert "My Project" in facts_text

    def test_content_truncated_when_facts_exist(self):
        from app.search import _clean_context_row, _SLIM_CONTENT_MAX
        long_content = "x" * 1000
        row = {
            "id": "abc",
            "content": long_content,
            "metadata": {"project_name": "Test"},
        }
        cleaned = _clean_context_row(row)
        # Content should be truncated to _SLIM_CONTENT_MAX since compact_facts exist
        assert len(cleaned["content"]) <= _SLIM_CONTENT_MAX

    def test_content_uses_full_budget_without_facts(self):
        from app.search import _clean_context_row, _MAX_CONTENT_CHARS
        long_content = "x" * 1000
        row = {
            "id": "abc",
            "content": long_content,
            "metadata": {},  # empty metadata => no compact_facts
        }
        cleaned = _clean_context_row(row)
        # Content should use the full budget since no facts were extracted
        assert len(cleaned["content"]) <= _MAX_CONTENT_CHARS


# ---------------------------------------------------------------------------
# _compact_log_rows (from agent/nodes.py)
# ---------------------------------------------------------------------------

class TestCompactLogRows:
    def test_produces_compact_output(self):
        from app.agent.nodes import _compact_log_rows
        rows = [
            {
                "id": "row1",
                "content": "project_id: 123, project_name: Test" + " extra" * 100,
                "metadata": {"project_name": "Test", "developer_id": 12345},
                "rrf_score": 0.016,
                "compact_facts": ["Project: Test", "ID: 123", "Status: ACTIVE"],
            },
        ]
        result = _compact_log_rows(rows)
        parsed = json.loads(result)
        assert len(parsed) == 1
        assert parsed[0]["id"] == "row1"
        assert parsed[0]["rrf_score"] == 0.016
        assert "facts" in parsed[0]
        # The full metadata and content should NOT be in the output
        assert "metadata" not in parsed[0]
        assert "content" not in parsed[0]

    def test_empty_rows(self):
        from app.agent.nodes import _compact_log_rows
        assert _compact_log_rows([]) == "[]"
        assert _compact_log_rows(None) == "[]"

    def test_falls_back_to_content_when_no_facts(self):
        from app.agent.nodes import _compact_log_rows
        rows = [{"id": "r1", "content": "some content text", "metadata": {}}]
        result = _compact_log_rows(rows)
        parsed = json.loads(result)
        assert "facts" in parsed[0]
        assert "some content" in parsed[0]["facts"]
