from __future__ import annotations

import hashlib
import io
import json
import logging
import time
from datetime import datetime
from typing import Iterable

import asyncpg
import pandas as pd
from openai import BadRequestError

from app.minio_client import create_minio_client
from app.ollama import embed_texts
from app.search import _rag_source_allowed
from app.settings import settings

logger = logging.getLogger(__name__)
EMBED_LOG_EVERY_ROWS = 5000
LARGE_FILE_CHUNK_BYTES = 200 * 1024 * 1024  # 200 MB


INSERT_RAG_DOCUMENT_SQL = """
INSERT INTO rag_documents (
    content,
    metadata,
    source_bucket,
    source_object_key,
    row_hash,
    chunk_index,
    row_number,
    embedding
)
VALUES ($1, $2::jsonb, $3, $4, $5, $6, $7, $8::vector)
ON CONFLICT (source_bucket, source_object_key, row_hash, chunk_index)
WHERE source_bucket IS NOT NULL
  AND source_object_key IS NOT NULL
  AND row_hash IS NOT NULL
  AND chunk_index IS NOT NULL
DO NOTHING;
"""

INSERT_RAG_RAW_SQL = """
INSERT INTO rag_documents_raw (
    content,
    metadata,
    source_bucket,
    source_object_key,
    row_hash,
    chunk_index,
    row_number
)
VALUES ($1, $2::jsonb, $3, $4, $5, $6, $7)
ON CONFLICT DO NOTHING;
"""


def _serialize_row(row: dict, include_columns: tuple[str, ...] | None = None) -> str:
    selected_row = row
    if include_columns:
        filtered = {key: row[key] for key in include_columns if key in row}
        if filtered:
            selected_row = filtered

    parts = []
    for key, value in selected_row.items():
        val = "" if pd.isna(value) else str(value)
        parts.append(f"{key}: {val}")
    return ", ".join(parts)


def _vector_literal(vector: Iterable[float]) -> str:
    return "[" + ",".join(f"{v:.8f}" for v in vector) + "]"


def _json_safe_row(row: dict) -> dict:
    # PostgreSQL jsonb rejects NaN/Infinity; normalize pandas null-like values.
    out: dict = {}
    for key, value in row.items():
        out[key] = None if pd.isna(value) else value
    return out


def _split_text_chunks(
    text: str,
    *,
    chunk_size: int,
    chunk_overlap: int,
    min_chunk_chars: int,
) -> list[str]:
    if not text:
        return [""]

    size = max(1, chunk_size)
    overlap = max(0, min(chunk_overlap, size - 1))
    step = max(1, size - overlap)
    chunks: list[str] = []
    cursor = 0

    while cursor < len(text):
        piece = text[cursor : cursor + size].strip()
        if piece:
            chunks.append(piece)
        cursor += step

    if not chunks:
        return [text]

    if len(chunks) > 1 and len(chunks[-1]) < min_chunk_chars:
        chunks[-2] = f"{chunks[-2]} {chunks[-1]}".strip()
        chunks.pop()
    return chunks


def _is_context_length_error(exc: BadRequestError) -> bool:
    return "context length" in str(exc).lower() or "input length exceeds" in str(exc).lower()


def _average_vectors(vectors: list[list[float]]) -> list[float]:
    if not vectors:
        raise ValueError("No vectors to average")
    if len(vectors) == 1:
        return vectors[0]

    dim = len(vectors[0])
    sums = [0.0] * dim
    for vec in vectors:
        if len(vec) != dim:
            raise ValueError("Cannot average vectors with different dimensions")
        for idx, value in enumerate(vec):
            sums[idx] += float(value)
    inv = 1.0 / len(vectors)
    return [value * inv for value in sums]


def _embed_single_text_with_fallback(text: str) -> list[tuple[str, list[float]]]:
    try:
        embedding = embed_texts([text])[0]
        return [(text, embedding)]
    except BadRequestError as exc:
        min_len = 8
        if not _is_context_length_error(exc) or len(text) <= min_len:
            raise

        midpoint = len(text) // 2
        left = text[:midpoint].strip()
        right = text[midpoint:].strip()
        if not left or not right:
            raise

        return _embed_single_text_with_fallback(left) + _embed_single_text_with_fallback(right)


def _embed_chunks(chunks: list[str]) -> list[tuple[str, list[float]]]:
    if not chunks:
        return []
    try:
        embeddings = embed_texts(chunks)
        return list(zip(chunks, embeddings))
    except BadRequestError as exc:
        if not _is_context_length_error(exc):
            raise

    out: list[tuple[str, list[float]]] = []
    for chunk in chunks:
        out.extend(_embed_single_text_with_fallback(chunk))
    return out


def _embed_chunk_text_preserve_count(text: str) -> list[float]:
    try:
        return embed_texts([text])[0]
    except BadRequestError as exc:
        if not _is_context_length_error(exc):
            raise
        split_embeds = [emb for _, emb in _embed_single_text_with_fallback(text)]
        return _average_vectors(split_embeds)


def _embed_texts_preserve_count(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    try:
        return embed_texts(texts)
    except BadRequestError as exc:
        if not _is_context_length_error(exc):
            raise
        return [_embed_chunk_text_preserve_count(text) for text in texts]


async def _read_progress(
    conn: asyncpg.Connection,
    bucket: str,
    object_key: str,
) -> int:
    row = await conn.fetchrow(
        """
        SELECT last_processed_row
        FROM ingestion_progress
        WHERE source_bucket = $1 AND source_object_key = $2
        """,
        bucket,
        object_key,
    )
    if row is None:
        return 0
    return int(row["last_processed_row"] or 0)


async def _read_progress_row(
    conn: asyncpg.Connection,
    bucket: str,
    object_key: str,
) -> asyncpg.Record | None:
    return await conn.fetchrow(
        """
        SELECT
            status,
            source_etag,
            source_last_modified
        FROM ingestion_progress
        WHERE source_bucket = $1 AND source_object_key = $2
        """,
        bucket,
        object_key,
    )


def _normalize_etag(value: str | None) -> str | None:
    if not value:
        return None
    return str(value).strip().strip('"').strip("'")


def _same_source_version(
    progress_row: asyncpg.Record | None,
    source_etag: str | None,
    source_last_modified: datetime | None,
) -> bool:
    if progress_row is None:
        return False
    saved_etag = _normalize_etag(progress_row["source_etag"])
    incoming_etag = _normalize_etag(source_etag)
    if incoming_etag and saved_etag and incoming_etag == saved_etag:
        return True
    saved_last_modified = progress_row["source_last_modified"]
    if source_last_modified is not None and saved_last_modified is not None:
        return source_last_modified == saved_last_modified
    return False


async def _should_skip_object_processing(
    conn: asyncpg.Connection,
    *,
    bucket: str,
    object_key: str,
    source_etag: str | None,
    source_last_modified: datetime | None,
    mode: str,
) -> bool:
    progress_row = await _read_progress_row(conn, bucket, object_key)
    if not _same_source_version(progress_row, source_etag, source_last_modified):
        return False

    status = str(progress_row["status"] or "").lower()
    if mode == "full":
        return status == "completed"
    return status in {"staged", "completed"}


async def _upsert_progress(
    conn: asyncpg.Connection,
    *,
    bucket: str,
    object_key: str,
    status: str,
    source_etag: str | None = None,
    source_last_modified: datetime | None = None,
    last_processed_row: int,
    rows_total_estimate: int | None = None,
    error: str | None = None,
) -> None:
    await conn.execute(
        """
        INSERT INTO ingestion_progress (
            source_bucket,
            source_object_key,
            status,
            source_etag,
            source_last_modified,
            last_processed_row,
            rows_total_estimate,
            error,
            started_at,
            updated_at
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, now(), now())
        ON CONFLICT (source_bucket, source_object_key) DO UPDATE
        SET
            status = EXCLUDED.status,
            source_etag = COALESCE(EXCLUDED.source_etag, ingestion_progress.source_etag),
            source_last_modified = COALESCE(
                EXCLUDED.source_last_modified,
                ingestion_progress.source_last_modified
            ),
            last_processed_row = GREATEST(
                ingestion_progress.last_processed_row,
                EXCLUDED.last_processed_row
            ),
            rows_total_estimate = COALESCE(
                EXCLUDED.rows_total_estimate,
                ingestion_progress.rows_total_estimate
            ),
            error = EXCLUDED.error,
            updated_at = now()
        """,
        bucket,
        object_key,
        status,
        source_etag,
        source_last_modified,
        int(last_processed_row),
        rows_total_estimate,
        error,
    )


def _coerce_numbered_rows(rows: list[dict] | list[tuple[int, dict]]) -> list[tuple[int, dict]]:
    out: list[tuple[int, dict]] = []
    for idx, row in enumerate(rows, start=1):
        if (
            isinstance(row, tuple)
            and len(row) == 2
            and isinstance(row[0], int)
            and isinstance(row[1], dict)
        ):
            out.append((row[0], row[1]))
        elif isinstance(row, dict):
            out.append((idx, row))
        else:
            raise TypeError("rows must be dict items or (row_number, row_dict) tuples")
    return out


def _build_stage_records_for_rows(
    rows: list[dict] | list[tuple[int, dict]], bucket: str, object_key: str
) -> list[tuple]:
    records: list[tuple] = []
    include_columns = settings.embed_include_columns
    for row_number, row in _coerce_numbered_rows(rows):
        serialized = _serialize_row(row, include_columns)
        row_hash = hashlib.sha256(
            serialized.encode("utf-8", errors="ignore")
        ).hexdigest()
        row_json = json.dumps(_json_safe_row(row), default=str, allow_nan=False)
        # Keep stage/raw rows as a single full-text record to preserve all CSV columns in one row.
        records.append(
            (
                serialized,
                row_json,
                bucket,
                object_key,
                row_hash,
                0,
                row_number,
            )
        )
    return records


def _build_records_for_rows(
    rows: list[dict] | list[tuple[int, dict]], bucket: str, object_key: str
) -> list[tuple]:
    pending_rows: list[tuple[int, dict, str, list[tuple[str, list[float]]]]] = []
    include_columns = settings.embed_include_columns
    for row_number, row in _coerce_numbered_rows(rows):
        serialized = _serialize_row(row, include_columns)
        row_hash = hashlib.sha256(
            serialized.encode("utf-8", errors="ignore")
        ).hexdigest()
        text_chunks = _split_text_chunks(
            serialized,
            chunk_size=settings.row_chunk_size_chars,
            chunk_overlap=settings.row_chunk_overlap_chars,
            min_chunk_chars=settings.row_chunk_min_chars,
        )
        embedded_chunks: list[tuple[str, list[float]]] = []
        batch_size = max(1, settings.embed_batch_size)
        for start in range(0, len(text_chunks), batch_size):
            embedded_chunks.extend(_embed_chunks(text_chunks[start : start + batch_size]))
        pending_rows.append((row_number, row, row_hash, embedded_chunks))

    records: list[tuple] = []
    for row_number, row, row_hash, embedded_chunks in pending_rows:
        row_json = json.dumps(_json_safe_row(row), default=str, allow_nan=False)
        for chunk_index, (chunk_text, emb) in enumerate(embedded_chunks):
            records.append(
                (
                    chunk_text,
                    row_json,
                    bucket,
                    object_key,
                    row_hash,
                    chunk_index,
                    row_number,
                    _vector_literal(emb),
                )
            )
    return records


async def _process_csv_stream(
    conn: asyncpg.Connection,
    response,
    bucket: str,
    object_key: str,
    *,
    mode: str,
    source_etag: str | None = None,
    source_last_modified: datetime | None = None,
    row_offset: int = 0,
    mark_complete: bool = True,
) -> int:
    """
    Stream-process a CSV file-like object (MinIO response or BytesIO).

    row_offset: number of data rows from earlier chunks (for large-file chunked ingestion).
    mark_complete: when False, flush progress but leave status as in_progress so the caller
                   can continue with the next chunk before marking the object as done.
    """
    resume_from = await _read_progress(conn, bucket, object_key)
    committed_rows = int(resume_from)
    flush_every = max(1, settings.ingest_progress_flush_every_rows)
    last_flush = committed_rows
    in_progress_status = "in_progress" if mode == "full" else "stage_in_progress"

    await _upsert_progress(
        conn,
        bucket=bucket,
        object_key=object_key,
        status=in_progress_status,
        source_etag=source_etag,
        source_last_modified=source_last_modified,
        last_processed_row=committed_rows,
        error=None,
    )

    chunk_rows = max(1, settings.csv_read_chunk_rows)
    seen_rows = 0
    for chunk in pd.read_csv(
        response,
        chunksize=chunk_rows,
        iterator=True,
        encoding=settings.csv_encoding,
        encoding_errors=settings.csv_encoding_errors,
    ):
        rows = chunk.to_dict(orient="records")
        if not rows:
            continue

        chunk_start_row = seen_rows + 1
        seen_rows += len(rows)

        # Adjust for row_offset so that global row numbers are consistent across chunks.
        global_seen = row_offset + seen_rows
        global_chunk_start = row_offset + chunk_start_row

        if global_seen <= resume_from:
            continue

        skip_n = 0
        if global_chunk_start <= resume_from:
            skip_n = resume_from - global_chunk_start + 1
            rows = rows[skip_n:]
            if not rows:
                continue
        global_chunk_start += skip_n
        numbered_rows = [(global_chunk_start + idx, row) for idx, row in enumerate(rows)]

        if mode == "full":
            records = _build_records_for_rows(numbered_rows, bucket, object_key)
            insert_sql = INSERT_RAG_DOCUMENT_SQL
        else:
            records = _build_stage_records_for_rows(numbered_rows, bucket, object_key)
            insert_sql = INSERT_RAG_RAW_SQL

        insert_batch_size = 200
        for start in range(0, len(records), insert_batch_size):
            await conn.executemany(insert_sql, records[start : start + insert_batch_size])

        committed_rows += len(rows)
        if committed_rows - last_flush >= flush_every:
            await _upsert_progress(
                conn,
                bucket=bucket,
                object_key=object_key,
                status=in_progress_status,
                source_etag=source_etag,
                source_last_modified=source_last_modified,
                last_processed_row=committed_rows,
                error=None,
            )
            last_flush = committed_rows

    if mark_complete:
        await _upsert_progress(
            conn,
            bucket=bucket,
            object_key=object_key,
            status="completed" if mode == "full" else "staged",
            source_etag=source_etag,
            source_last_modified=source_last_modified,
            last_processed_row=committed_rows,
            rows_total_estimate=committed_rows,
            error=None,
        )
    else:
        # Flush progress without finalizing — more chunks remain.
        await _upsert_progress(
            conn,
            bucket=bucket,
            object_key=object_key,
            status=in_progress_status,
            source_etag=source_etag,
            source_last_modified=source_last_modified,
            last_processed_row=committed_rows,
            error=None,
        )
    return committed_rows


def _read_csv_header_bytes(client, bucket: str, object_key: str) -> tuple[bytes, int]:
    """Read the CSV header line from MinIO without downloading the full file.

    Returns (header_line_bytes_including_newline, byte_length_of_header).
    """
    peek_size = 65536  # 64 KB is enough for any realistic CSV header.
    resp = client.get_object(bucket, object_key, offset=0, length=peek_size)
    try:
        data = resp.read()
    finally:
        resp.close()
        resp.release_conn()
    newline_pos = data.find(b"\n")
    if newline_pos == -1:
        return data, len(data)
    return data[: newline_pos + 1], newline_pos + 1


async def _process_large_csv_in_chunks(
    conn: asyncpg.Connection,
    client,
    bucket: str,
    object_key: str,
    *,
    mode: str,
    source_etag: str | None,
    source_last_modified: datetime | None,
    file_size: int,
) -> int:
    """Download and ingest a large CSV file in LARGE_FILE_CHUNK_BYTES-sized byte chunks.

    Each chunk is downloaded independently from MinIO, trimmed to a complete row
    boundary, prepended with the CSV header, and passed to _process_csv_stream.
    This avoids holding the entire file in memory and makes large-file ingestion
    resumable at chunk granularity.
    """
    chunk_size = LARGE_FILE_CHUNK_BYTES
    header_bytes, header_length = _read_csv_header_bytes(client, bucket, object_key)
    data_start = header_length

    num_chunks = max(1, (file_size - data_start + chunk_size - 1) // chunk_size)
    logger.info(
        "large_file_chunked_ingest bucket=%s object_key=%s file_size_bytes=%s "
        "chunk_size_bytes=%s num_chunks=%s",
        bucket,
        object_key,
        file_size,
        chunk_size,
        num_chunks,
    )

    start = data_start
    row_offset = 0
    chunk_num = 0

    while start < file_size:
        end = min(start + chunk_size, file_size)
        is_last = end >= file_size
        chunk_num += 1
        length = end - start

        logger.info(
            "large_file_chunk bucket=%s object_key=%s chunk=%s/%s byte_start=%s byte_end=%s",
            bucket,
            object_key,
            chunk_num,
            num_chunks,
            start,
            end,
        )

        resp = client.get_object(bucket, object_key, offset=start, length=length)
        try:
            chunk_data = resp.read()
        finally:
            resp.close()
            resp.release_conn()

        # Trim to the last complete row so we never split a CSV row across chunks.
        next_start = end
        if not is_last:
            last_nl = chunk_data.rfind(b"\n")
            if last_nl != -1:
                chunk_data = chunk_data[: last_nl + 1]
                next_start = start + last_nl + 1

        # Count data rows in this chunk to advance row_offset for the next chunk.
        # Newline count approximates row count (accurate unless fields embed newlines).
        chunk_row_count = chunk_data.count(b"\n")

        chunk_io = io.BytesIO(header_bytes + chunk_data)
        await _process_csv_stream(
            conn,
            chunk_io,
            bucket,
            object_key,
            mode=mode,
            source_etag=source_etag,
            source_last_modified=source_last_modified,
            row_offset=row_offset,
            mark_complete=is_last,
        )

        row_offset += chunk_row_count
        start = next_start

    return int(await _read_progress(conn, bucket, object_key))


def _is_excel_file(object_key: str) -> bool:
    return object_key.lower().endswith((".xlsx", ".xls"))


def _iter_excel_rows(data: bytes, object_key: str):
    """
    Yield rows as dicts from an XLSX/XLS file without holding all cells in memory.

    XLSX: uses openpyxl read_only mode — iterative XML parsing, low memory.
    XLS:  uses xlrd (no streaming support), but yields row-by-row so batch
          processing downstream still works.
    """
    if object_key.lower().endswith(".xls"):
        import xlrd  # type: ignore[import]
        book = xlrd.open_workbook(file_contents=data)
        for sheet_idx in range(book.nsheets):
            sheet = book.sheet_by_index(sheet_idx)
            if sheet.nrows < 2:
                continue
            headers = [str(sheet.cell_value(0, col)) for col in range(sheet.ncols)]
            for row_idx in range(1, sheet.nrows):
                yield {headers[col]: sheet.cell_value(row_idx, col) for col in range(sheet.ncols)}
    else:
        import openpyxl  # type: ignore[import]
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        try:
            for ws in wb.worksheets:
                headers: list[str] | None = None
                for excel_row in ws.iter_rows(values_only=True):
                    if headers is None:
                        headers = [
                            str(h) if h is not None else f"col_{i}"
                            for i, h in enumerate(excel_row)
                        ]
                        continue
                    yield dict(zip(headers, excel_row))
        finally:
            wb.close()


async def _process_excel_bytes(
    conn: asyncpg.Connection,
    data: bytes,
    filename: str,
    bucket: str,
    object_key: str,
    *,
    mode: str,
    source_etag: str | None,
    source_last_modified: datetime | None,
) -> int:
    """
    Core XLSX/XLS ingestion from raw bytes in streaming batches.

    `filename` is used only to pick the right engine (openpyxl vs xlrd).
    `object_key` is the key written to rag_documents and ingestion_progress
    (may be a virtual key when called from the ZIP handler).
    """
    in_progress_status = "in_progress" if mode == "full" else "stage_in_progress"
    flush_every = max(1, settings.ingest_progress_flush_every_rows)
    chunk_rows = max(1, settings.csv_read_chunk_rows)
    insert_batch_size = 200
    insert_sql = INSERT_RAG_DOCUMENT_SQL if mode == "full" else INSERT_RAG_RAW_SQL

    await _upsert_progress(
        conn,
        bucket=bucket,
        object_key=object_key,
        status=in_progress_status,
        source_etag=source_etag,
        source_last_modified=source_last_modified,
        last_processed_row=0,
        error=None,
    )

    logger.info(
        "excel_ingest_start bucket=%s object_key=%s mode=%s size_bytes=%s",
        bucket, object_key, mode, len(data),
    )

    committed_rows = 0
    last_flush = 0
    batch: list[tuple[int, dict]] = []

    async def _flush_batch(batch: list[tuple[int, dict]], final: bool) -> None:
        nonlocal committed_rows, last_flush
        if not batch:
            return
        if mode == "full":
            records = _build_records_for_rows(batch, bucket, object_key)
        else:
            records = _build_stage_records_for_rows(batch, bucket, object_key)
        for start in range(0, len(records), insert_batch_size):
            await conn.executemany(insert_sql, records[start : start + insert_batch_size])
        committed_rows += len(batch)
        if final or (committed_rows - last_flush >= flush_every):
            await _upsert_progress(
                conn,
                bucket=bucket,
                object_key=object_key,
                status=("completed" if mode == "full" else "staged") if final else in_progress_status,
                source_etag=source_etag,
                source_last_modified=source_last_modified,
                last_processed_row=committed_rows,
                rows_total_estimate=committed_rows if final else None,
                error=None,
            )
            last_flush = committed_rows
            logger.info(
                "excel_ingest_progress bucket=%s object_key=%s committed_rows=%s",
                bucket, object_key, committed_rows,
            )

    row_number = 0
    for row in _iter_excel_rows(data, filename):
        row_number += 1
        batch.append((row_number, row))
        if len(batch) >= chunk_rows:
            await _flush_batch(batch, final=False)
            batch = []

    await _flush_batch(batch, final=True)

    if committed_rows == 0:
        await _upsert_progress(
            conn,
            bucket=bucket,
            object_key=object_key,
            status="completed" if mode == "full" else "staged",
            source_etag=source_etag,
            source_last_modified=source_last_modified,
            last_processed_row=0,
            rows_total_estimate=0,
            error=None,
        )

    logger.info(
        "excel_ingest_complete bucket=%s object_key=%s total_rows=%s",
        bucket, object_key, committed_rows,
    )
    return committed_rows


async def _process_excel_object(
    conn: asyncpg.Connection,
    client,
    bucket: str,
    object_key: str,
    *,
    mode: str,
    source_etag: str | None,
    source_last_modified: datetime | None,
) -> int:
    """Download an XLSX/XLS file from MinIO and ingest via _process_excel_bytes."""
    resp = client.get_object(bucket, object_key)
    try:
        data = resp.read()
    finally:
        resp.close()
        resp.release_conn()

    return await _process_excel_bytes(
        conn, data, object_key, bucket, object_key,
        mode=mode,
        source_etag=source_etag,
        source_last_modified=source_last_modified,
    )


# ---------------------------------------------------------------------------
# ZIP support (including nested ZIPs)
# ---------------------------------------------------------------------------

def _is_zip_file(object_key: str) -> bool:
    return object_key.lower().endswith(".zip")


def _iter_zip_contents(data: bytes, prefix: str = "", depth: int = 0):
    """
    Recursively yield (virtual_path, file_bytes) for every CSV/XLSX/XLS file
    found inside a ZIP archive, including nested ZIPs at any depth.

    virtual_path is the full inner path relative to the outermost ZIP, used
    as a stable key for deduplication and progress tracking.
    """
    import zipfile

    if depth > 10:
        logger.warning("zip_max_depth_exceeded prefix=%s", prefix)
        return

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                name = info.filename
                virtual_path = f"{prefix}/{name}" if prefix else name
                lower = name.lower()
                try:
                    inner_data = zf.read(name)
                except Exception as exc:
                    logger.warning(
                        "zip_read_member_failed virtual_path=%s error=%s", virtual_path, exc
                    )
                    continue
                if lower.endswith(".zip"):
                    yield from _iter_zip_contents(inner_data, virtual_path, depth + 1)
                elif lower.endswith((".csv", ".xlsx", ".xls")):
                    yield virtual_path, inner_data
    except zipfile.BadZipFile as exc:
        logger.warning("zip_bad_archive prefix=%s error=%s", prefix, exc)


async def _process_zip_object(
    conn: asyncpg.Connection,
    client,
    bucket: str,
    object_key: str,
    *,
    mode: str,
    source_etag: str | None,
    source_last_modified: datetime | None,
) -> int:
    """
    Download a ZIP from MinIO and ingest all CSV/XLSX/XLS files inside it,
    including files in nested ZIPs at any depth.

    Each inner file is stored under a virtual object_key:
        {zip_object_key}#{inner/path/file.csv}
    so every file gets its own progress row and deduplication key.
    The ZIP itself also gets a progress row marking overall completion.
    """
    in_progress_status = "in_progress" if mode == "full" else "stage_in_progress"

    await _upsert_progress(
        conn,
        bucket=bucket,
        object_key=object_key,
        status=in_progress_status,
        source_etag=source_etag,
        source_last_modified=source_last_modified,
        last_processed_row=0,
        error=None,
    )

    resp = client.get_object(bucket, object_key)
    try:
        data = resp.read()
    finally:
        resp.close()
        resp.release_conn()

    logger.info(
        "zip_ingest_start bucket=%s object_key=%s mode=%s size_bytes=%s",
        bucket, object_key, mode, len(data),
    )

    total_rows = 0
    files_processed = 0

    for inner_path, inner_data in _iter_zip_contents(data):
        virtual_key = f"{object_key}#{inner_path}"
        logger.info(
            "zip_inner_file bucket=%s zip=%s inner=%s size_bytes=%s",
            bucket, object_key, inner_path, len(inner_data),
        )
        try:
            if inner_path.lower().endswith(".csv"):
                rows_added = await _process_csv_stream(
                    conn,
                    io.BytesIO(inner_data),
                    bucket,
                    virtual_key,
                    mode=mode,
                    source_etag=source_etag,
                    source_last_modified=source_last_modified,
                )
            else:
                rows_added = await _process_excel_bytes(
                    conn,
                    inner_data,
                    inner_path,
                    bucket,
                    virtual_key,
                    mode=mode,
                    source_etag=source_etag,
                    source_last_modified=source_last_modified,
                )
        except Exception as exc:
            logger.exception(
                "zip_inner_file_failed bucket=%s zip=%s inner=%s error=%s",
                bucket, object_key, inner_path, exc,
            )
            continue

        total_rows += rows_added
        files_processed += 1

    # Mark the ZIP itself complete.
    await _upsert_progress(
        conn,
        bucket=bucket,
        object_key=object_key,
        status="completed" if mode == "full" else "staged",
        source_etag=source_etag,
        source_last_modified=source_last_modified,
        last_processed_row=total_rows,
        rows_total_estimate=total_rows,
        error=None,
    )

    logger.info(
        "zip_ingest_complete bucket=%s object_key=%s files_processed=%s total_rows=%s",
        bucket, object_key, files_processed, total_rows,
    )
    return total_rows


async def process_csv_object_stage_only(ctx: dict, bucket: str, object_key: str) -> int:
    _ = ctx
    if not _rag_source_allowed(bucket, object_key):
        logger.warning(
            "Rejected staging from non-allowed source: %s:%s", bucket, object_key,
        )
        return 0
    conn = await asyncpg.connect(settings.postgres_dsn)
    response = None
    try:
        before_count = await conn.fetchval(
            """
            SELECT count(*)
            FROM rag_documents_raw
            WHERE source_bucket = $1 AND source_object_key = $2
            """,
            bucket,
            object_key,
        )

        client = create_minio_client()
        source_obj = client.stat_object(bucket, object_key)
        should_skip = await _should_skip_object_processing(
            conn,
            bucket=bucket,
            object_key=object_key,
            source_etag=source_obj.etag,
            source_last_modified=source_obj.last_modified,
            mode="stage",
        )
        if should_skip:
            return 0
        file_size = source_obj.size or 0
        if _is_zip_file(object_key):
            await _process_zip_object(
                conn,
                client,
                bucket,
                object_key,
                mode="stage",
                source_etag=source_obj.etag,
                source_last_modified=source_obj.last_modified,
            )
        elif _is_excel_file(object_key):
            await _process_excel_object(
                conn,
                client,
                bucket,
                object_key,
                mode="stage",
                source_etag=source_obj.etag,
                source_last_modified=source_obj.last_modified,
            )
        elif file_size > LARGE_FILE_CHUNK_BYTES:
            await _process_large_csv_in_chunks(
                conn,
                client,
                bucket,
                object_key,
                mode="stage",
                source_etag=source_obj.etag,
                source_last_modified=source_obj.last_modified,
                file_size=file_size,
            )
        else:
            response = client.get_object(bucket, object_key)
            await _process_csv_stream(
                conn,
                response,
                bucket,
                object_key,
                mode="stage",
                source_etag=source_obj.etag,
                source_last_modified=source_obj.last_modified,
            )

        after_count = await conn.fetchval(
            """
            SELECT count(*)
            FROM rag_documents_raw
            WHERE source_bucket = $1 AND source_object_key = $2
            """,
            bucket,
            object_key,
        )
    except Exception as exc:
        try:
            await _upsert_progress(
                conn,
                bucket=bucket,
                object_key=object_key,
                status="failed",
                last_processed_row=locals().get("committed_rows", 0),
                error=str(exc)[:2000],
            )
        finally:
            pass
        raise
    finally:
        if response is not None:
            response.close()
            response.release_conn()
        await conn.close()

    return int(after_count) - int(before_count)


async def backfill_embeddings_for_object(ctx: dict, bucket: str, object_key: str) -> int:
    _ = ctx
    conn = await asyncpg.connect(settings.postgres_dsn)
    job_started_at = time.perf_counter()
    try:
        before_count = await conn.fetchval(
            """
            SELECT count(*)
            FROM rag_documents
            WHERE source_bucket = $1 AND source_object_key = $2
            """,
            bucket,
            object_key,
        )

        processed = 0
        last_seen_raw_id = 0
        batch_size = max(1, settings.embed_batch_size)
        next_log_at = EMBED_LOG_EVERY_ROWS
        logger.info(
            "embedding_backfill_start bucket=%s object_key=%s batch_size=%s already_embedded_rows=%s",
            bucket,
            object_key,
            batch_size,
            int(before_count or 0),
        )
        await _upsert_progress(
            conn,
            bucket=bucket,
            object_key=object_key,
            status="embedding_in_progress",
            last_processed_row=0,
            error=None,
        )

        while True:
            rows = await conn.fetch(
                """
                SELECT
                    rr.id,
                    rr.content,
                    rr.metadata,
                    rr.source_bucket,
                    rr.source_object_key,
                    rr.row_hash,
                    rr.chunk_index,
                    rr.row_number
                FROM rag_documents_raw rr
                LEFT JOIN rag_documents rd
                  ON rd.source_bucket = rr.source_bucket
                 AND rd.source_object_key = rr.source_object_key
                 AND rd.row_hash = rr.row_hash
                 AND rd.chunk_index = rr.chunk_index
                WHERE rr.source_bucket = $1
                  AND rr.source_object_key = $2
                  AND rr.id > $3
                  AND rd.id IS NULL
                ORDER BY rr.id
                LIMIT $4
                """,
                bucket,
                object_key,
                last_seen_raw_id,
                batch_size,
            )
            if not rows:
                break

            vectors = _embed_texts_preserve_count([row["content"] for row in rows])
            records: list[tuple] = []
            for row, vec in zip(rows, vectors):
                records.append(
                    (
                        row["content"],
                        json.dumps(row["metadata"], default=str, allow_nan=False),
                        row["source_bucket"],
                        row["source_object_key"],
                        row["row_hash"],
                        int(row["chunk_index"]),
                        int(row["row_number"]) if row["row_number"] is not None else None,
                        _vector_literal(vec),
                    )
                )

            await conn.executemany(INSERT_RAG_DOCUMENT_SQL, records)
            processed += len(records)
            last_seen_raw_id = int(rows[-1]["id"])
            elapsed = max(0.001, time.perf_counter() - job_started_at)
            while processed >= next_log_at:
                logger.info(
                    "embedding_backfill_progress bucket=%s object_key=%s processed_rows=%s last_seen_raw_id=%s elapsed_seconds=%.2f rows_per_second=%.2f",
                    bucket,
                    object_key,
                    processed,
                    last_seen_raw_id,
                    elapsed,
                    processed / elapsed,
                )
                next_log_at += EMBED_LOG_EVERY_ROWS
            await _upsert_progress(
                conn,
                bucket=bucket,
                object_key=object_key,
                status="embedding_in_progress",
                last_processed_row=processed,
                error=None,
            )

        await _upsert_progress(
            conn,
            bucket=bucket,
            object_key=object_key,
            status="completed",
            last_processed_row=processed,
            error=None,
        )

        after_count = await conn.fetchval(
            """
            SELECT count(*)
            FROM rag_documents
            WHERE source_bucket = $1 AND source_object_key = $2
            """,
            bucket,
            object_key,
        )
        elapsed = max(0.001, time.perf_counter() - job_started_at)
        delta_inserted = int(after_count or 0) - int(before_count or 0)
        logger.info(
            "embedding_backfill_complete bucket=%s object_key=%s processed_rows=%s inserted_rows=%s elapsed_seconds=%.2f avg_rows_per_second=%.2f",
            bucket,
            object_key,
            processed,
            delta_inserted,
            elapsed,
            processed / elapsed,
        )
    except Exception as exc:
        elapsed = max(0.001, time.perf_counter() - job_started_at)
        logger.exception(
            "embedding_backfill_failed bucket=%s object_key=%s processed_rows=%s elapsed_seconds=%.2f error=%s",
            bucket,
            object_key,
            locals().get("processed", 0),
            elapsed,
            exc,
        )
        try:
            await _upsert_progress(
                conn,
                bucket=bucket,
                object_key=object_key,
                status="failed",
                last_processed_row=locals().get("processed", 0),
                error=str(exc)[:2000],
            )
        finally:
            pass
        raise
    finally:
        await conn.close()

    return int(after_count) - int(before_count)


async def process_csv_object(ctx: dict, bucket: str, object_key: str) -> int:
    _ = ctx
    if not _rag_source_allowed(bucket, object_key):
        logger.warning(
            "Rejected ingestion from non-allowed source: %s:%s", bucket, object_key,
        )
        return 0
    conn = await asyncpg.connect(settings.postgres_dsn)
    response = None
    try:
        before_count = await conn.fetchval(
            """
            SELECT count(*)
            FROM rag_documents
            WHERE source_bucket = $1 AND source_object_key = $2
            """,
            bucket,
            object_key,
        )

        client = create_minio_client()
        source_obj = client.stat_object(bucket, object_key)
        should_skip = await _should_skip_object_processing(
            conn,
            bucket=bucket,
            object_key=object_key,
            source_etag=source_obj.etag,
            source_last_modified=source_obj.last_modified,
            mode="full",
        )
        if should_skip:
            return 0
        file_size = source_obj.size or 0
        if _is_zip_file(object_key):
            await _process_zip_object(
                conn,
                client,
                bucket,
                object_key,
                mode="full",
                source_etag=source_obj.etag,
                source_last_modified=source_obj.last_modified,
            )
        elif _is_excel_file(object_key):
            await _process_excel_object(
                conn,
                client,
                bucket,
                object_key,
                mode="full",
                source_etag=source_obj.etag,
                source_last_modified=source_obj.last_modified,
            )
        elif file_size > LARGE_FILE_CHUNK_BYTES:
            await _process_large_csv_in_chunks(
                conn,
                client,
                bucket,
                object_key,
                mode="full",
                source_etag=source_obj.etag,
                source_last_modified=source_obj.last_modified,
                file_size=file_size,
            )
        else:
            response = client.get_object(bucket, object_key)
            await _process_csv_stream(
                conn,
                response,
                bucket,
                object_key,
                mode="full",
                source_etag=source_obj.etag,
                source_last_modified=source_obj.last_modified,
            )

        after_count = await conn.fetchval(
            """
            SELECT count(*)
            FROM rag_documents
            WHERE source_bucket = $1 AND source_object_key = $2
            """,
            bucket,
            object_key,
        )
    except Exception as exc:
        try:
            await _upsert_progress(
                conn,
                bucket=bucket,
                object_key=object_key,
                status="failed",
                last_processed_row=locals().get("committed_rows", 0),
                error=str(exc)[:2000],
            )
        finally:
            pass
        raise
    finally:
        if response is not None:
            response.close()
            response.release_conn()
        await conn.close()

    return int(after_count) - int(before_count)
