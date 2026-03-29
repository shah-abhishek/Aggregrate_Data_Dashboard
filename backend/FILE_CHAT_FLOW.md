# File Chat Flow (Code-Accurate)

This document describes how **file chat** currently works in this backend so you can cross-check behavior.

## 1. Router Registration

File chat routes are active only because `file_chat_router` is included in the API app:

- `app/main.py`
  - `from app.file_chat import router as file_chat_router`
  - `app.include_router(file_chat_router)`

If this include is removed, `/api/files/*` returns `404`.

## 2. Supported Upload Type

Current implementation supports **CSV only**:

- `app/file_chat.py` checks:
  - filename must exist
  - filename must end with `.csv`

Non-CSV upload returns:

- `400 {"detail":"Only CSV files are supported"}`

## 3. Endpoints Used by File Chat

Base prefix: `/api/files`

1. `POST /api/files/upload`
2. `GET /api/files/status?source_object_key=...`
3. `GET /api/files/list`

Query endpoint used after upload:

4. `POST /api/query` with `source_object_key` in request body

## 4. Upload Flow (`POST /api/files/upload`)

File upload flow in `app/file_chat.py`:

1. Validate DB pool + ARQ Redis pool exist.
2. Validate filename and `.csv` extension.
3. Optionally resolve user from `Authorization` header.
4. Build object key:
   - authenticated: `user-uploads/{user_id}/{filename}`
   - anonymous: `user-uploads/{random_uuid}/{filename}`
5. Upload bytes to MinIO bucket: `user-uploads`.
6. Enqueue ARQ job:
   - function: `process_csv_object`
   - args: `(bucket="user-uploads", object_key)`
7. Return response with `source_object_key`.

Response includes:

- `status`
- `bucket`
- `source_object_key`
- `enqueued`
- `message` (tells client to call `/api/files/status`)

## 5. Ingestion Worker Dependency

`process_csv_object` is executed by ARQ worker (`worker.py`):

- `WorkerSettings.functions` includes:
  - `process_csv_object`
  - `process_csv_object_stage_only`
  - `backfill_embeddings_for_object`

If API is up but worker is not running, upload can succeed but data may never become queryable.

## 6. Status Flow (`GET /api/files/status`)

`/api/files/status` checks:

1. `rag_documents` count for (`source_bucket='user-uploads'`, `source_object_key`).
2. `ingestion_progress` row for same key.

Returns:

- `ready_to_chat = embedded_rows > 0`
- `embedded_rows`
- `progress` details (`status`, `last_processed_row`, `rows_total_estimate`, `error`, `updated_at`)

## 7. Query Request Contract for File Chat

`/api/query` body must include:

- `question` (or `query`)
- `source_object_key` (for file mode)

`QueryRequest` model includes:

- `source_object_key: str | None`
- `enable_agent` (should be `false` for current file mode path)
- `top_k` is used only for preview/list/text retrieval in file mode (not SQL aggregates)
- `web_search_mode: off|auto|on` (optional; default behavior unchanged)

## 8. File-Mode Router Behavior (Current)

When `source_object_key` is present and `enable_agent=false`, `/api/query` uses a **file-only router**:

1. Analytics/math/list questions route to SQL (`_run_file_sql_analytics`) over full file rows.
2. Explanatory/textual questions use file-only retrieval (`file_scoped_keyword_search`).
3. Web search behavior in file mode is controlled by `web_search_mode`:
   - default (unset): disabled in file mode
   - `off`: disabled
   - `auto`: enabled only for freshness/geopolitical/news-like questions
   - `on`: always enabled (for non-SQL file retrieval path)

Additional enforcement:

- If `source_object_key` is present, agentic path is bypassed even if `enable_agent=true`.
- For SQL-forced intents, backend does not fall back to RAG when SQL finds zero matches; it returns an explicit SQL zero-match response.

Router forcing rule uses keyword intent (`should_force_sql`), including:

- count/how many/number of/total rows/total records/dataset size
- average/avg/mean/median
- sum/total/total price/total worth
- min/max/highest/lowest
- group by/breakdown/distribution/compare/by area/by type/by bedrooms
- percentage/ratio/share/proportion

Property-type filters in SQL path are synonym-aware. Example:

- `house` matches `house`, `villa`, and `townhouse`
- property-type extraction also uses case-insensitive key normalization (handles variants like `Property Type`)
- if property-type fields are absent in selected CSV, count-intent fallback can use full selected-file row count when filename strongly indicates requested type (e.g., `house-price.csv`)

### SQL analytics path (file-only)

The SQL path runs on one of:

1. `rag_documents` (`chunk_index = 0`) when embedded rows exist.
2. `rag_documents_raw` (`chunk_index = 0`) as fallback.

Supported template-style analytics patterns include:

1. Price stats (count/avg/min/max), with optional property-type filter (e.g., apartment/villa).
2. List transactions (bounded preview).
3. Average meter sale price per sqm grouped by property type.
4. Group/distribution summaries by area/type/usage/bedrooms.

For SQL aggregate queries, `top_k` does not limit dataset scope.

### Retrieval path (file-only, non-hybrid)

If SQL router does not apply, `file_scoped_keyword_search` runs:

1. Keyword search in `rag_documents` for exact `source_object_key`
2. If empty, fallback to sampled rows from `rag_documents` (same file)
3. If still empty, fallback to sampled rows from `rag_documents_raw` (same file)

Also in `app/query.py`:

- if `source_object_key` present:
  - SQL route keeps `web_hits=0` and does not merge web
  - non-SQL route can merge web rows based on `web_search_mode`
- retrieval mode is set to SQL route label (for SQL), `file_keyword_only`, or `file_plus_web` (for retrieval)

## 9. No-Data File Mode Response

If file mode still returns zero rows, API returns:

- `"I could not find indexed content for this uploaded file yet..."`

For this specific branch:

- citations are forced to `[]`
- suggestions are skipped
- extra guardrail notice is suppressed

This keeps the response clean while ingestion is missing/incomplete.

## 10. Minimal Working Example

```json
{
  "question": "What is the average price of apartments?",
  "top_k": 8,
  "history_turns": 4,
  "answer_style": "short_summary",
  "language": "en",
  "enable_agent": false,
  "include_reasoning_trace": false,
  "source_object_key": "user-uploads/<user-id-or-uuid>/your_file.csv"
}
```

## 11. Quick Cross-Check Commands

Use these to verify data existence for one uploaded file:

```sql
-- Embedded/processed chunks
SELECT count(*)
FROM rag_documents
WHERE source_bucket = 'user-uploads'
  AND source_object_key = '<source_object_key>';

-- Raw staged rows
SELECT count(*)
FROM rag_documents_raw
WHERE source_bucket = 'user-uploads'
  AND source_object_key = '<source_object_key>';

-- Ingestion state
SELECT status, last_processed_row, rows_total_estimate, error, updated_at
FROM ingestion_progress
WHERE source_bucket = 'user-uploads'
  AND source_object_key = '<source_object_key>';
```

## 12. Common Failure Modes

1. `/api/files/*` is `404`
   - file chat router not included in `app/main.py`.
2. `source_object_key` missing in `/api/query` payload
   - request falls back to non-file query behavior.
3. Upload succeeds, but no file answers
   - worker not running or ingestion failed.
4. Wrong `source_object_key`
   - key must exactly match object stored in MinIO and ingestion tables.
5. Anonymous upload + authenticated query mismatch in frontend state
   - UI may reference a different key than latest uploaded file.
