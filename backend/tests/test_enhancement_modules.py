"""Tests for the enhancement roadmap modules: reranker, query_rewriter, observability."""

import time

from app.observability import MetricsStore, QueryEvent, _percentile_stats


# ── Observability tests ──────────────────────────────────────────────


def test_metrics_store_record_and_snapshot():
    store = MetricsStore()
    event = QueryEvent(
        timestamp=time.time(),
        question_len=20,
        retrieval_ms=50.0,
        llm_ms=200.0,
        total_ms=300.0,
        coverage="high",
        citation_count=5,
    )
    store.record(event)
    snapshot = store.snapshot()
    assert len(snapshot) == 1
    assert snapshot[0].coverage == "high"


def test_metrics_store_aggregate_empty():
    store = MetricsStore()
    agg = store.aggregate()
    assert agg["total_queries"] == 0


def test_metrics_store_aggregate_with_events():
    store = MetricsStore()
    for i in range(10):
        store.record(QueryEvent(
            timestamp=time.time(),
            question_len=10 + i,
            retrieval_ms=50.0 + i,
            llm_ms=200.0 + i,
            total_ms=300.0 + i,
            coverage="high" if i > 5 else "moderate",
            citation_count=i,
            safe_notice_shown=i < 3,
        ))
    agg = store.aggregate()
    assert agg["total_queries"] == 10
    assert agg["coverage_distribution"]["high"] == 4
    assert agg["coverage_distribution"]["moderate"] == 6
    assert agg["safe_notice_frequency"] == 0.3


def test_metrics_store_clear():
    store = MetricsStore()
    store.record(QueryEvent(timestamp=time.time()))
    store.clear()
    assert store.snapshot() == []


def test_metrics_store_last_n():
    store = MetricsStore()
    for i in range(5):
        store.record(QueryEvent(timestamp=time.time(), question_len=i))
    snapshot = store.snapshot(last_n=2)
    assert len(snapshot) == 2
    assert snapshot[0].question_len == 3
    assert snapshot[1].question_len == 4


def test_percentile_stats_empty():
    result = _percentile_stats([])
    assert result["count"] == 0


def test_percentile_stats_values():
    values = [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0, 100.0]
    result = _percentile_stats(values)
    assert result["count"] == 10
    assert result["p50"] == 60.0
    assert result["mean"] == 55.0


# ── Reranker tests (unit, no model loading) ──────────────────────────


def test_rerank_empty_rows():
    from app.reranker import rerank
    result, timings = rerank("test query", [])
    assert result == []
    assert timings["reranker_ms"] == 0.0


# ── Query rewriter tests (unit, no LLM call) ─────────────────────────


def test_rewrite_query_empty():
    from app.query_rewriter import rewrite_query
    result, timings = rewrite_query("")
    assert result == ""
    assert timings["rewriter_ms"] == 0.0


def test_rewrite_query_none():
    from app.query_rewriter import rewrite_query
    result, timings = rewrite_query(None)
    assert result is None
    assert timings["rewriter_ms"] == 0.0
