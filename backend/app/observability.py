"""BE-OBS-01: AI observability metrics for retrieval quality monitoring.

Collects per-query metrics (latencies, coverage, citation counts, etc.)
in an in-memory ring buffer.  Exposes aggregation helpers for the admin
endpoint.

Toggle via OBSERVABILITY_ENABLED=true (default).
Buffer size controlled by OBSERVABILITY_MAX_EVENTS (default 10000).
"""

from __future__ import annotations

import statistics
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from app.settings import settings


@dataclass
class QueryEvent:
    """A single observed query event."""

    timestamp: float
    question_len: int = 0
    retrieval_ms: float = 0.0
    reranker_ms: float = 0.0
    rewriter_ms: float = 0.0
    llm_ms: float = 0.0
    total_ms: float = 0.0
    coverage: str = "none"
    citation_count: int = 0
    safe_notice_shown: bool = False
    action_card_count: int = 0
    retrieval_count: int = 0
    web_hits: int = 0
    user_language: str = "en"
    answer_style: str = "short_summary"
    reranker_used: bool = False
    rewriter_used: bool = False


@dataclass
class MetricsStore:
    """Thread-safe in-memory ring buffer for query events."""

    _events: deque = field(default_factory=lambda: deque(maxlen=settings.observability_max_events))
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def record(self, event: QueryEvent) -> None:
        if not settings.observability_enabled:
            return
        with self._lock:
            self._events.append(event)

    def snapshot(self, last_n: int | None = None) -> list[QueryEvent]:
        with self._lock:
            events = list(self._events)
        if last_n is not None:
            events = events[-last_n:]
        return events

    def clear(self) -> None:
        with self._lock:
            self._events.clear()

    def aggregate(self, last_n: int | None = None) -> dict[str, Any]:
        """Compute aggregate metrics over recent events."""
        events = self.snapshot(last_n)
        if not events:
            return {
                "total_queries": 0,
                "window_seconds": 0,
                "message": "No events recorded yet.",
            }

        now = time.time()
        oldest = min(e.timestamp for e in events)

        # Latency stats
        retrieval_ms = [e.retrieval_ms for e in events]
        llm_ms = [e.llm_ms for e in events]
        total_ms = [e.total_ms for e in events]
        reranker_ms = [e.reranker_ms for e in events if e.reranker_used]
        rewriter_ms = [e.rewriter_ms for e in events if e.rewriter_used]

        # Coverage distribution
        coverage_dist: dict[str, int] = {"none": 0, "low": 0, "moderate": 0, "high": 0}
        for e in events:
            if e.coverage in coverage_dist:
                coverage_dist[e.coverage] += 1

        # Safe notice frequency
        safe_notice_count = sum(1 for e in events if e.safe_notice_shown)

        # Language distribution
        lang_dist: dict[str, int] = {}
        for e in events:
            lang_dist[e.user_language] = lang_dist.get(e.user_language, 0) + 1

        # Feature usage
        reranker_usage = sum(1 for e in events if e.reranker_used)
        rewriter_usage = sum(1 for e in events if e.rewriter_used)

        return {
            "total_queries": len(events),
            "window_seconds": round(now - oldest, 1),
            "latency": {
                "retrieval_ms": _percentile_stats(retrieval_ms),
                "llm_ms": _percentile_stats(llm_ms),
                "total_ms": _percentile_stats(total_ms),
                "reranker_ms": _percentile_stats(reranker_ms) if reranker_ms else None,
                "rewriter_ms": _percentile_stats(rewriter_ms) if rewriter_ms else None,
            },
            "coverage_distribution": coverage_dist,
            "safe_notice_frequency": round(safe_notice_count / len(events), 3),
            "avg_citation_count": round(statistics.mean(e.citation_count for e in events), 2),
            "avg_retrieval_count": round(statistics.mean(e.retrieval_count for e in events), 2),
            "avg_action_card_count": round(statistics.mean(e.action_card_count for e in events), 2),
            "language_distribution": lang_dist,
            "feature_usage": {
                "reranker_queries": reranker_usage,
                "rewriter_queries": rewriter_usage,
            },
        }


def _percentile_stats(values: list[float]) -> dict[str, float]:
    """Compute p50, p90, p99, mean for a list of values."""
    if not values:
        return {"p50": 0, "p90": 0, "p99": 0, "mean": 0, "count": 0}
    sorted_vals = sorted(values)
    n = len(sorted_vals)
    return {
        "p50": round(sorted_vals[int(n * 0.5)], 2),
        "p90": round(sorted_vals[min(int(n * 0.9), n - 1)], 2),
        "p99": round(sorted_vals[min(int(n * 0.99), n - 1)], 2),
        "mean": round(statistics.mean(sorted_vals), 2),
        "count": n,
    }


# Singleton store — importable from anywhere
metrics = MetricsStore()
