import asyncio
import hashlib
import logging
import os

import httpx
import pytest
from openai import BadRequestError

from app import ingest
from app.settings import settings


def _set_setting(name: str, value):
    original = getattr(settings, name)
    object.__setattr__(settings, name, value)
    return original


def test_split_text_chunks_merges_tiny_tail():
    text = "abcdefghijklmnopqrstuvwxyz"
    chunks = ingest._split_text_chunks(
        text,
        chunk_size=10,
        chunk_overlap=2,
        min_chunk_chars=6,
    )

    assert len(chunks) == 3
    assert chunks[0] == "abcdefghij"
    assert chunks[1].startswith("ijklmnopqr")
    assert chunks[2].endswith("yz")


def test_build_records_for_rows_uses_chunk_index_and_stable_row_hash(monkeypatch):
    old_size = _set_setting("row_chunk_size_chars", 12)
    old_overlap = _set_setting("row_chunk_overlap_chars", 2)
    old_min = _set_setting("row_chunk_min_chars", 4)
    old_batch = _set_setting("embed_batch_size", 4)

    try:
        monkeypatch.setattr(
            ingest,
            "embed_texts",
            lambda texts: [[float(i)] for i, _ in enumerate(texts)],
        )

        row = {"name": "Alice", "bio": "x" * 40}
        serialized = ingest._serialize_row(row)
        expected_hash = hashlib.sha256(
            serialized.encode("utf-8", errors="ignore")
        ).hexdigest()

        records = ingest._build_records_for_rows([row], "bucket-a", "file.csv")

        assert len(records) >= 2
        assert all(rec[2] == "bucket-a" for rec in records)
        assert all(rec[3] == "file.csv" for rec in records)
        assert all(rec[4] == expected_hash for rec in records)
        assert [rec[5] for rec in records] == list(range(len(records)))
    finally:
        object.__setattr__(settings, "row_chunk_size_chars", old_size)
        object.__setattr__(settings, "row_chunk_overlap_chars", old_overlap)
        object.__setattr__(settings, "row_chunk_min_chars", old_min)
        object.__setattr__(settings, "embed_batch_size", old_batch)


def test_embed_single_text_with_fallback_splits_on_context_error(monkeypatch):
    def _fake_embed_texts(texts: list[str]):
        text = texts[0]
        if len(text) > 10:
            req = httpx.Request("POST", os.environ.get("OLLAMA_BASE_URL", "") + "/embeddings")
            res = httpx.Response(400, request=req)
            raise BadRequestError(
                message="the input length exceeds the context length",
                response=res,
                body={},
            )
        return [[float(len(text))]]

    monkeypatch.setattr(ingest, "embed_texts", _fake_embed_texts)

    original = settings.row_chunk_min_chars
    object.__setattr__(settings, "row_chunk_min_chars", 4)
    try:
        long_text = "abcdefghijklmnopqrstuvwxyz" * 4
        out = ingest._embed_single_text_with_fallback(long_text)
    finally:
        object.__setattr__(settings, "row_chunk_min_chars", original)

    assert len(out) > 1
    assert sum(len(t[0]) for t in out) >= len(long_text)
    assert all(isinstance(t[1], list) for t in out)


class _FakeConn:
    def __init__(self, rows: list[dict]):
        self._rows = rows
        self._inserted = 0

    async def fetchval(self, query: str, *args):
        _ = args
        if "FROM rag_documents" in query:
            return self._inserted
        return 0

    async def fetch(
        self,
        query: str,
        bucket: str,
        object_key: str,
        last_seen_raw_id: int,
        limit: int,
    ):
        _ = query, bucket, object_key
        out = [row for row in self._rows if int(row["id"]) > int(last_seen_raw_id)]
        return out[: int(limit)]

    async def executemany(self, query: str, records: list[tuple]):
        _ = query
        self._inserted += len(records)

    async def close(self):
        return None


def _build_rows(count: int) -> list[dict]:
    rows: list[dict] = []
    for idx in range(1, count + 1):
        rows.append(
            {
                "id": idx,
                "content": f"row-{idx}",
                "metadata": {"idx": idx},
                "source_bucket": "detail-project",
                "source_object_key": "sample.csv",
                "row_hash": f"h-{idx}",
                "chunk_index": 0,
                "row_number": idx,
            }
        )
    return rows


def test_backfill_embeddings_logs_start_progress_and_complete(monkeypatch, caplog):
    fake_conn = _FakeConn(_build_rows(12))
    progress_calls: list[str] = []

    async def _fake_upsert(*args, **kwargs):
        _ = args
        progress_calls.append(kwargs["status"])

    def _fake_embed(texts: list[str]) -> list[list[float]]:
        return [[float(i)] for i, _ in enumerate(texts)]

    async def _fake_connect(_dsn: str):
        return fake_conn

    ticks = iter([1.0, 2.0, 3.0, 4.0, 5.0])
    monkeypatch.setattr(ingest.asyncpg, "connect", _fake_connect)
    monkeypatch.setattr(ingest, "_upsert_progress", _fake_upsert)
    monkeypatch.setattr(ingest, "_embed_texts_preserve_count", _fake_embed)
    monkeypatch.setattr(ingest.time, "perf_counter", lambda: next(ticks))
    monkeypatch.setattr(ingest, "EMBED_LOG_EVERY_ROWS", 5)

    old_batch = _set_setting("embed_batch_size", 4)
    try:
        with caplog.at_level(logging.INFO, logger="app.ingest"):
            inserted = asyncio.run(
                ingest.backfill_embeddings_for_object({}, "detail-project", "sample.csv")
            )
    finally:
        object.__setattr__(settings, "embed_batch_size", old_batch)

    assert inserted == 12
    assert "embedding_backfill_start" in caplog.text
    assert "embedding_backfill_progress" in caplog.text
    assert "embedding_backfill_complete" in caplog.text
    assert progress_calls.count("embedding_in_progress") >= 2
    assert "completed" in progress_calls


def test_backfill_embeddings_logs_failure(monkeypatch, caplog):
    fake_conn = _FakeConn(_build_rows(3))

    async def _fake_upsert(*args, **kwargs):
        _ = args, kwargs
        return None

    def _fail_embed(texts: list[str]) -> list[list[float]]:
        _ = texts
        raise RuntimeError("embed boom")

    async def _fake_connect(_dsn: str):
        return fake_conn

    ticks = iter([10.0, 10.5, 11.0])
    monkeypatch.setattr(ingest.asyncpg, "connect", _fake_connect)
    monkeypatch.setattr(ingest, "_upsert_progress", _fake_upsert)
    monkeypatch.setattr(ingest, "_embed_texts_preserve_count", _fail_embed)
    monkeypatch.setattr(ingest.time, "perf_counter", lambda: next(ticks))

    with pytest.raises(RuntimeError):
        with caplog.at_level(logging.INFO, logger="app.ingest"):
            asyncio.run(ingest.backfill_embeddings_for_object({}, "detail-project", "sample.csv"))

    assert "embedding_backfill_failed" in caplog.text
