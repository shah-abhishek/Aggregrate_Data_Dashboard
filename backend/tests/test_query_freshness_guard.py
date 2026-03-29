from __future__ import annotations


def test_freshness_guard_blocks_verdict_without_recent_web_source():
    from app.query import _enforce_freshness_verdict_guard

    answer, notice = _enforce_freshness_verdict_guard(
        question="is there any impact of current iran war on property",
        answer="FINAL VERDICT: AVOID",
        citations=[
            {
                "source_org": "Web Search",
                "source_file": "https://example.com/report",
                "last_updated_at": "2021-06-29",
            }
        ],
    )

    assert notice is not None
    assert "blocked" in notice.lower()
    assert "cannot provide a final investment verdict" in answer.lower()


def test_freshness_guard_allows_verdict_with_recent_web_source():
    from app.query import _enforce_freshness_verdict_guard

    answer, notice = _enforce_freshness_verdict_guard(
        question="is there any impact of current iran war on property",
        answer="FINAL VERDICT: HOLD",
        citations=[
            {
                "source_org": "Web Search",
                "source_file": "https://example.com/news",
                "last_updated_at": "2 days ago",
            }
        ],
    )

    assert notice is None
    assert answer == "FINAL VERDICT: HOLD"


def test_freshness_guard_skips_non_current_question():
    from app.query import _enforce_freshness_verdict_guard

    answer, notice = _enforce_freshness_verdict_guard(
        question="average rent for 2 bedroom units in business bay",
        answer="FINAL VERDICT: HOLD",
        citations=[],
    )

    assert notice is None
    assert answer == "FINAL VERDICT: HOLD"


def test_rows_include_web_context_detects_web_rows():
    from app.query import _rows_include_web_context

    rows = [
        {
            "content": "Historical row",
            "source_object_key": "raw/downtown_2021.csv",
            "metadata": {"title": "Historical File", "source_org": "Uploaded CSV"},
        },
        {
            "content": "Live article",
            "source_object_key": "https://example.com/report",
            "metadata": {"title": "Live Report", "source_org": "Web Search"},
        },
    ]

    assert _rows_include_web_context(rows) is True


def test_rows_include_web_context_ignores_file_only_rows():
    from app.query import _rows_include_web_context

    rows = [
        {
            "content": "Historical row",
            "source_object_key": "raw/downtown_2021.csv",
            "metadata": {"title": "Historical File", "source_org": "Uploaded CSV"},
        }
    ]

    assert _rows_include_web_context(rows) is False
