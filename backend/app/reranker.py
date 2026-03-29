"""BE-RAG-01: Cross-encoder reranker for improving retrieval precision.

After hybrid search returns candidate documents via RRF, the reranker
evaluates each (query, document) pair with a cross-encoder model to
produce a fine-grained relevance score.  The top-k documents by this
score are returned to the rest of the pipeline.

Toggle via RERANKER_ENABLED=true.  Model is configurable via
RERANKER_MODEL (default: cross-encoder/ms-marco-MiniLM-L-6-v2).
"""

from __future__ import annotations

import logging
import time
from functools import lru_cache

from sentence_transformers import CrossEncoder

from app.settings import settings

logger = logging.getLogger("uvicorn.error")


@lru_cache(maxsize=1)
def _cross_encoder() -> CrossEncoder:
    """Lazily load and cache the cross-encoder model."""
    logger.info("reranker_load model=%s", settings.reranker_model)
    started = time.perf_counter()
    model = CrossEncoder(settings.reranker_model)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    logger.info("reranker_loaded model=%s elapsed_ms=%.1f", settings.reranker_model, elapsed_ms)
    return model


def warmup_reranker() -> None:
    """Pre-load the cross-encoder model at startup (non-blocking if disabled)."""
    if settings.reranker_enabled:
        _cross_encoder()


def rerank(
    query: str,
    rows: list[dict],
    top_k: int | None = None,
) -> tuple[list[dict], dict[str, float]]:
    """Rerank retrieved rows using the cross-encoder model.

    Args:
        query: The user question.
        rows: Retrieved candidate documents (each must have a ``content`` key).
        top_k: Number of top results to return (default: settings.reranker_top_k).

    Returns:
        (reranked_rows, timings) where timings includes reranker_ms.
    """
    if not rows:
        return rows, {"reranker_ms": 0.0}

    if top_k is None:
        top_k = settings.reranker_top_k

    started = time.perf_counter()
    model = _cross_encoder()

    # Build (query, document_text) pairs for the cross-encoder
    pairs: list[list[str]] = []
    for row in rows:
        doc_text = str(row.get("content") or "")
        # Append compact_facts if available for richer signal
        facts = row.get("compact_facts")
        if isinstance(facts, (list, tuple)) and facts:
            doc_text = f"{doc_text} | {', '.join(str(f) for f in facts)}"
        pairs.append([query, doc_text])

    scores = model.predict(pairs)

    # Attach scores and sort descending
    scored_rows: list[tuple[float, int, dict]] = []
    for idx, (score, row) in enumerate(zip(scores, rows)):
        row_copy = dict(row)
        row_copy["_reranker_score"] = float(score)
        scored_rows.append((float(score), idx, row_copy))

    scored_rows.sort(key=lambda x: x[0], reverse=True)

    result = [item[2] for item in scored_rows[:top_k]]

    # Clean up internal field
    for r in result:
        r.pop("_reranker_score", None)

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    logger.info(
        "reranker_done candidates=%d top_k=%d elapsed_ms=%.1f",
        len(rows),
        top_k,
        elapsed_ms,
    )

    return result, {"reranker_ms": elapsed_ms}
