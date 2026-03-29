# Chat Backend Architecture & Engineering Guide

## 1) System Overview

This service is a local/remote RAG backend with asynchronous CSV ingestion from MinIO and query-time retrieval from PostgreSQL + pgvector.

Core capabilities:
- Ingest CSV files from MinIO
- Convert rows to text chunks
- Generate embeddings via Ollama/OpenAI-compatible API
- Store vectors + searchable text in PostgreSQL
- Run hybrid semantic + keyword retrieval for user queries
- Preserve multi-turn chat context with conversation memory
- Register/login users with hashed passwords and DB-backed sessions
- Provide admin endpoints for backfill, single-file ingest, staged ingest, and status

---

## 2) High-Level Architecture

```text
                    +------------------+
                    |      MinIO       |
                    |   (CSV files)    |
                    +--------+---------+
                             |
                             | webhook or admin trigger
                             v
+---------------------------------------------------------------+
| FastAPI API                                                    |
| - /api/webhooks/minio                                          |
| - /api/admin/ingest-object (full/stage_only/stage_then_embed) |
| - /api/admin/embed-object                                      |
| - /api/admin/object-status                                     |
| - /api/auth/register, /api/auth/login, /api/auth/logout        |
| - /api/auth/me                                                  |
| - /api/auth/forgot-password, /api/auth/reset-password          |
| - /api/history/*, /api/bookmarks*                              |
| - /api/query                                                   |
| - /api/query/metrics/active-projects-total-aed                |
| - /api/query/metrics/top-pending-projects                     |
| - /api/v1/charts/commercial-transactions/recent               |
| - /api/v1/charts/commercial-transactions/price-trend          |
+---------------------------+-----------------------------------+
                            |
                            | enqueue_job(...)
                            v
                      +-----+-----+
                      |   Redis    |
                      |   (ARQ)    |
                      +-----+-----+
                            |
                            | worker pulls jobs
                            v
                 +----------+-----------+
                 | ARQ Worker            |
                 | process_csv_object    |
                 | process_csv_object_   |
                 |   stage_only          |
                 | backfill_embeddings_  |
                 |   for_object          |
                 +----------+-----------+
                            |
               +------------+--------------------+
               |                                 |
               v                                 v
   +--------------------------+         +-------------------------+
   | PostgreSQL + pgvector    |         | Ollama/OpenAI-compatible|
   | rag_documents            |         | embeddings + chat       |
   | rag_documents_raw        |         +-------------------------+
   | ingestion_progress       |
   +--------------------------+
```

---

## 3) Source Map (What each file does)

### Agent specs
- `PASSWORD_RESET_AGENT_SPEC.md`
  - Backend task contract for forgot/reset password APIs
- `FRONTEND_AUTH_AGENT_SPEC.md`
  - Frontend task contract for auth/reset UI and API integration
- `FRONTEND_CHANGES_TODO.md`
  - Latest frontend integration checklist (auth + chat history + bookmarks)
- `FRONTEND_COMMERCIAL_TRANSACTIONS_AGENT_SPEC.md`
  - Frontend contract for commercial valuation cards + monthly trend chart integration

### API and app lifecycle
- `app/main.py`
  - App creation
  - Router registration
  - Startup: ensures DB schema and opens DB/Redis pools
  - Global request lifecycle logging (`api_start` / `api_done`) with `client_ip` and resolved `user_id`

### Configuration
- `app/settings.py`
  - Reads `.env`
  - Exposes runtime settings (DB/Redis/MinIO/Ollama/chunk sizes/retries)

### Authentication
- `app/auth.py`
  - Register endpoint (`/api/auth/register`)
  - Login endpoint (`/api/auth/login`)
  - Logout endpoint (`/api/auth/logout`)
  - Current-user token validation endpoint (`/api/auth/me`)
  - Forgot/reset password endpoints (`/api/auth/forgot-password`, `/api/auth/reset-password`)
  - PBKDF2 password hashing and bearer-token session creation
- `app/email_service.py`
  - SMTP email sender for password reset messages

### DB bootstrap
- `app/db.py`
  - Creates extensions/tables/indexes
  - `rag_documents`, `rag_documents_raw`, `ingestion_progress`, `app_users`, `app_user_sessions`
  - `app_password_reset_tokens`
  - `chat_conversations`, `chat_messages`

### Ingestion engine
- `app/ingest.py`
  - Stream CSV from MinIO
  - Row serialization + chunking
  - Embedding with context-length fallback splitting
  - Stage-only and full ingest modes
  - Backfill embedding from staged rows
  - Progress tracking updates

### Embedding/chat integration
- `app/ollama.py`
  - Embedding client wrapper with retry/backoff/timeout
  - Chat completion wrapper
  - Coverage assessment (`assess_coverage`): none/low/moderate/high based on context row count
  - Safe notice generation (`build_safe_notice`): mandatory verification warnings for low/no coverage
  - Guardrails (`apply_guardrails`): PII redaction, citation enforcement, unsourced answer notes
  - Language-aware answer translation (`translate_answer`): translates final answer via LLM when user's language is not English; supports ar, fr, zh, hi, ur

### Search and query
- `app/search.py`
  - Hybrid SQL retrieval (semantic + keyword via RRF)
- `app/query.py`
  - Query endpoint orchestration with conversation memory persistence
  - Formal response schema: `QueryResponse` Pydantic model (26 fields) enforcing `answer`, `citations[]`, `coverage`, `safe_notice`, `action_cards[]` as required fields (BE-QUERY-18)
  - Next-best-action engine (`build_action_cards`): rule-based recommendation cards for visa, property, mortgage, rent, flight, location, off-plan intents; profile-aware fallback; low-coverage verification card (BE-QUERY-17)
  - Language-aware translation step: calls `translate_answer()` when user language is not English (BE-QUERY-19)
  - Project metrics endpoints:
    - `GET /api/query/metrics/active-projects-total-aed`
    - `GET /api/query/metrics/top-pending-projects`
    - alias: `GET /api/query/metrics/top-pending-commercial-projects`
  - DB phase logging (`db_start` / `db_done`) with timestamps, duration, `client_ip`, and `user_id`
- `app/charts.py`
  - Chart/data endpoints for transaction analytics
  - `GET /api/v1/charts/commercial-transactions/recent`
  - `GET /api/v1/charts/commercial-transactions/price-trend`
- `app/history.py`
  - Conversation list/messages APIs for authenticated users
- `app/bookmarks.py`
  - Save/list/delete user bookmarks

### Admin and webhook APIs
- `app/webhooks.py`
  - MinIO webhook endpoint to enqueue ingest
- `app/admin.py`
  - Backfill
  - Single object ingest (`full`, `stage_only`, `stage_then_embed`)
  - Embedding from staged rows
  - Stats and object-level status

### Privacy

- `app/privacy.py`
  - `DELETE /api/account`: Permanently delete user account and all associated data
  - 12-step cascading deletion in a single transaction: feedback, memory, memory profiles, onboarding answers, profiles, bookmarks, shared conversations, agent state checkpoints, chat messages, conversations, sessions, password reset tokens, and finally the user record

### Queue and worker
- `app/queue.py`
  - Redis settings and pool creation
- `worker.py`
  - ARQ function registry and worker runtime limits
  - `schedule_prefix_stage_then_embed`: daily cron scan of MinIO prefix; skips unchanged completed objects
  - `sync_dld_data`: daily cron fetching all 9 DLD endpoints (yesterday → today); enqueues `backfill_embeddings_for_object` per endpoint with new records
  - `purge_expired_memory`: daily at 02:00 UTC, physically removes expired `user_memory` entries (BE-WORK-05)
  - `export_training_dataset`: optional weekly cron for consent-filtered training export

Cron schedule summary:

| Job | Default time | Controlled by |
|-----|-------------|---------------|
| `schedule_prefix_stage_then_embed` | `CRON_INGEST_HOUR:CRON_INGEST_MINUTE` | `CRON_INGEST_ENABLED` |
| `sync_dld_data` | `DLD_CRON_HOUR:DLD_CRON_MINUTE` (22:30) | `DLD_CRON_ENABLED` |
| `purge_expired_memory` | 02:00 UTC | always on |
| `export_training_dataset` | `TRAINING_CRON_HOUR` on `TRAINING_CRON_DAY_OF_WEEK` | `TRAINING_CRON_ENABLED` |

### DLD open-data sync
- `app/dld_ingest.py`
  - `DLDEndpoint` dataclass registry — each endpoint declares its URL setting, `source_object_key`, payload builder, and dedup `id_keys`
  - `_fetch_and_stage()` — generic fetch → parse → upsert engine shared by all endpoints
  - `sync_all_dld_endpoints()` — iterates `DLD_ENDPOINTS`, calls `_fetch_and_stage` per endpoint, returns per-endpoint `fetched/staged/skipped` stats
  - Records are upserted into `rag_documents_raw` with `source_bucket="dld-api"` and a per-endpoint `source_object_key`; dedup is by `row_hash` derived from the record's unique ID field
  - Date window: **yesterday → today** on cron runs; overridable for manual backfills

Registered endpoints (9):

| Name | Date filter | Dedup key |
|------|-------------|-----------|
| `transactions` | yes | `TRANSACTION_NUMBER` |
| `rents` | yes | `CONTRACT_ID` |
| `projects` | yes | `PROJECT_NUMBER` |
| `valuations` | yes | `VALUATION_NUMBER` |
| `buildings` | yes | `BUILDING_ID` |
| `developers` | yes | `DEVELOPER_NUMBER` |
| `units` | static | `UNIT_ID` |
| `brokers` | static | `BROKER_ID` |
| `lands` | static | `LAND_ID` |

### Dubai Pulse source sync + downloader
- `app/jobs.py`
  - `POST /dubaipulse/sources/add`: add CSV links directly to DB
  - `POST /dubaipulse/sources/sync-links`: import links from `DOWNLOAD_DATA.md`
  - `POST /dubaipulse/sources/run-now`: run source sync immediately
  - Daily source sync cron (`DUBAIPULSE_SYNC_*`) reads active rows from PostgreSQL table `dubaipulse_download_sources` and downloads changed files to MinIO
- PostgreSQL table
  - `dubaipulse_download_sources` is the source-of-truth link registry and sync state table

### SQL helper script
- `scripts/init_db.sql`
  - Manual schema bootstrap equivalent for DB setup

### Tests
- `tests/test_ingest_unit.py`
  - chunking + fallback embedding behavior
- `tests/test_ollama_retry.py`
  - embedding retry behavior

---

## 4) Data Model

## `rag_documents` (final retrieval table)
Purpose: stores embedded chunks used by `/api/query`.

Important columns:
- `content TEXT`
- `metadata JSONB`
- `source_bucket TEXT`
- `source_object_key TEXT`
- `row_hash TEXT`
- `chunk_index INT`
- `embedding VECTOR(VECTOR_DIM)`
- `search_vector TSVECTOR` (generated)

Dedupe identity:
- `(source_bucket, source_object_key, row_hash, chunk_index)` unique index

## `rag_documents_raw` (staging table)
Purpose: fast ingest without embedding calls.

Important columns:
- `content TEXT`
- `metadata JSONB`
- `source_bucket TEXT`
- `source_object_key TEXT`
- `row_hash TEXT`
- `chunk_index INT`

Dedupe identity:
- `(source_bucket, source_object_key, row_hash, chunk_index)` unique index

## `ingestion_progress`
Purpose: tracks state per source object.

Important columns:
- `source_bucket`, `source_object_key` (PK)
- `status`
- `source_etag`
- `source_last_modified`
- `last_processed_row`
- `rows_total_estimate`
- `error`
- `started_at`, `updated_at`

Typical statuses:
- `in_progress`
- `stage_in_progress`
- `staged`
- `embedding_in_progress`
- `completed`
- `failed`

## `dubaipulse_download_sources` (PostgreSQL)
Purpose: source-of-truth link registry + sync status for Dubai Pulse source cron.

Important columns:
- `source_url` (unique)
- `is_active`
- `minio_object_key`
- `last_signature`
- `last_status`
- `last_checked_at`
- `last_downloaded_at`

## `app_users`
Purpose: auth identity table.

Important columns:
- `id` (UUID PK)
- `email` (unique, case-insensitive)
- `full_name`
- `password_hash` (PBKDF2-SHA256)
- `is_active`
- `created_at`, `updated_at`

## `app_user_sessions`
Purpose: stores issued bearer token fingerprints.

Important columns:
- `id` (BIGSERIAL PK)
- `user_id` (FK -> `app_users.id`)
- `token_hash` (SHA-256 of token, unique)
- `expires_at`
- `revoked_at`
- `created_at`

## `app_password_reset_tokens`
Purpose: one-time password reset tokens (hashed in DB).

Important columns:
- `id` (BIGSERIAL PK)
- `user_id` (FK -> `app_users.id`)
- `token_hash` (SHA-256 of reset token, unique)
- `expires_at`
- `used_at`
- `created_at`

## `chat_conversations`
Purpose: tracks conversation sessions for multi-turn chat.

Important columns:
- `id` (UUID PK)
- `user_id` (nullable FK -> `app_users.id`)
- `created_at`, `updated_at`

## `chat_messages`
Purpose: stores ordered messages per conversation.

Important columns:
- `id` (BIGSERIAL PK)
- `conversation_id` (FK -> `chat_conversations.id`)
- `role` (`user` or `assistant`)
- `content`
- `created_at`

## `app_bookmarks`
Purpose: saves user-selected question/answer snapshots.

Important columns:
- `id` (UUID PK)
- `user_id` (FK -> `app_users.id`)
- `title`
- `question`, `answer`
- `conversation_id`, `message_id`
- `metadata`
- `created_at`

---

## 5) API Contracts

All admin routes require header:
- `X-Admin-Token: <ADMIN_API_TOKEN>`

## Webhook
- `POST /api/webhooks/minio`
- Input: MinIO event payload
- Action: enqueues `process_csv_object`

## Admin backfill
- `POST /api/admin/backfill`
- Input: bucket/prefix/suffix/recursive/dry_run/max_files
- Action: enqueue many objects

## Admin single object ingest
- `POST /api/admin/ingest-object`
- Input:
```json
{
  "bucket": "real-estate",
  "object_key": "path/to/file.csv",
  "mode": "full",
  "dry_run": false
}
```
- `mode` values:
  - `full`: ingest + embed into `rag_documents`
  - `stage_only`: ingest to `rag_documents_raw`
  - `stage_then_embed`: stage first, enqueue embed next

## Admin embed staged object
- `POST /api/admin/embed-object`
- Input: bucket/object_key/dry_run
- Action: enqueue `backfill_embeddings_for_object`

## Admin object status
- `GET /api/admin/object-status?bucket=...&object_key=...`
- Returns:
  - staged row count
  - embedded row count
  - progress status + last row + error + timestamps

## Query
- `POST /api/query`
- Input:
```json
{
  "question": "...",
  "top_k": 8,
  "conversation_id": "optional-uuid",
  "history_turns": 4
}
```
- Output (`QueryResponse` Pydantic model, BE-QUERY-18):
  - `conversation_id`, `assistant_message_id`
  - `answer`, `answer_style`
  - `citations[]` (each with `title`, `url`, `source_org`, `last_updated_at`)
  - `coverage` (`none`/`low`/`moderate`/`high`)
  - `safe_notice` (mandatory when coverage < threshold)
  - `action_cards[]` (each with `label`, `prompt`, optional `icon`)
  - `suggested_questions[]`
  - `matches[]` (retrieved rows)
  - `widgets[]`, `retrieval_mode`, `web_hits`, `web_search_mode`
  - `agent_thread_id`, `agent_intent`
  - Optional: `reasoning_trace`, `analytics_payload`, `trend_payload`

## DLD sync (manual trigger)
- `POST /api/admin/dld/sync`
- Input (all optional):
```json
{
  "from_date": "2026-03-01",
  "to_date": "2026-03-17",
  "endpoints": ["transactions", "rents"]
}
```
- Omit `from_date`/`to_date` to default to yesterday → today
- Omit `endpoints` to sync all 9 registered endpoints
- Runs synchronously; returns per-endpoint `fetched/staged/skipped`
- Enqueues `backfill_embeddings_for_object` for each endpoint with `staged > 0`

## Cancel all embedding jobs
- `POST /api/admin/cancel-embeddings?dry_run=false`
- Scans ARQ queue and in-progress keys in Redis
- Decodes each job (pickle) and aborts any `backfill_embeddings_for_object` jobs
- `dry_run=true` returns what would be cancelled without aborting
- Response includes per-job `bucket`, `object_key`, `state` (queued/in_progress), `cancelled`

## Account Deletion

- `DELETE /api/account`
- Auth required via bearer token
- Action: 12-step cascading deletion of all user data in a single transaction (BE-AUTH-07)
- Output: `{"status": "account_deleted"}`

## Project metrics
- `GET /api/query/metrics/active-projects-total-aed`
- Query params:
  - `source_object_key` (optional exact object-key filter)
  - `file_name_prefix` (optional prefix match, default `Projects`)
- Behavior:
  - Computes total AED value for rows where status is active.
  - Uses multiple candidate value fields and falls back to `actual_worth` when needed.

- `GET /api/query/metrics/top-pending-projects`
- Query params:
  - `limit` (optional, default `10`, max `100`)
  - `source_object_key` (optional exact object-key filter)
  - `file_name_prefix` (optional prefix match, default `Projects`)
- Behavior:
  - Returns top pending projects by value.
  - Prioritizes English project names.
  - If pending rows have no direct project value in `Projects*`, values are backfilled by `project_number` match from `Transactions*` (`actual_worth`).

- Backward-compatible alias:
  - `GET /api/query/metrics/top-pending-commercial-projects`

## Commercial transaction chart endpoints
- `GET /api/v1/charts/commercial-transactions/recent`
- Query params:
  - `property_type` (optional)
  - `option_name` (optional)
  - `place` (optional)
  - `location` (optional)
  - `limit` (optional, default `20`, max `100`)
  - `source_object_key` (optional exact source key)
  - `file_name_prefix` (optional prefix, default `Transactions`)
- Returns:
  - `transactions[]` rows with:
    - `transaction_id`, `property_type`, `transaction_date`
    - `option_name`, `place`, `location`
    - `meter_sale_price_aed`, `actual_worth_aed`

- `GET /api/v1/charts/commercial-transactions/price-trend`
- Query params:
  - `property_type` (optional)
  - `option_name` (optional)
  - `place` (optional)
  - `location` (optional)
  - `months` (optional, default `12`, min `1`, max `60`)
  - `source_object_key` (optional exact source key)
  - `file_name_prefix` (optional prefix, default `Transactions`)
- Returns:
  - `points[]` with:
    - `month` (`YYYY-MM`)
    - `avg_meter_sale_price_aed`
    - `transactions_count`

## History
- `GET /api/history/conversations`
- `GET /api/history/conversations/{conversation_id}/messages`
- Auth required via bearer token

## Bookmarks
- `POST /api/bookmarks`
- `GET /api/bookmarks`
- `DELETE /api/bookmarks/{bookmark_id}`
- Auth required via bearer token

## Auth register
- `POST /api/auth/register`
- Input: `email`, `password`, optional `full_name`
- Action: create user with hashed password

## Auth login
- `POST /api/auth/login`
- Input: `email`, `password`
- Action: verify password and create session token
- Output: `access_token`, `token_type`, `expires_at`, user info

## Auth logout
- `POST /api/auth/logout`
- Header: `Authorization: Bearer <access_token>`
- Action: revoke the matching active token in `app_user_sessions`

## Auth me
- `GET /api/auth/me`
- Header: `Authorization: Bearer <access_token>`
- Action: validate token/session and return current user
- On invalid/expired token: `401` (client should redirect to login)

## Auth forgot password
- `POST /api/auth/forgot-password`
- Input: `email`
- Action: creates short-lived reset token for active user
- If `EMAIL_ENABLED=true`, sends reset email with `FRONTEND_RESET_PASSWORD_URL?token=...`
- If `AUTH_RETURN_RESET_TOKEN=true`, response includes `reset_token` and `reset_link`

## Auth reset password
- `POST /api/auth/reset-password`
- Input: `token`, `new_password`
- Action: validates token, updates password hash, revokes active sessions

---

## 6) Runtime Flows (Step by Step)

## A) Full ingest (`mode=full`)
1. API validates token + MinIO object exists.
2. Enqueue `process_csv_object`.
3. Worker streams CSV chunks from MinIO.
4. For each CSV row:
   - serialize row -> text
   - split text into chunks
   - embed chunk(s), fallback split if context too long
   - insert into `rag_documents` with dedupe keys
5. Update `ingestion_progress`.
6. Mark `completed`.

## B) Stage only (`mode=stage_only`)
1. Enqueue `process_csv_object_stage_only`.
2. Worker streams CSV and stores chunk text/metadata in `rag_documents_raw`.
3. No embedding calls.
4. Progress becomes `staged`.

## C) Stage then embed (`mode=stage_then_embed`)
1. Enqueue stage job.
2. Enqueue embed job.
3. Stage job fills `rag_documents_raw`.
4. Embed job reads missing staged rows and writes vectors to `rag_documents`.
5. Progress becomes `completed`.

## D) Query path
1. Resolve/create `conversation_id`.
2. Load recent conversation messages.
3. Build retrieval query from prior user turns + current question.
4. Embed retrieval query.
5. Run hybrid retrieval SQL:
   - semantic: vector distance order
   - keyword: `tsvector` rank
   - combine via Reciprocal Rank Fusion
6. Build prompt context from top rows + recent chat history.
7. Call chat model and return final answer.
8. Assess coverage level (`none`/`low`/`moderate`/`high`) and generate safe notice if insufficient.
9. Apply guardrails (PII redaction, citation enforcement).
10. If user language is not English, translate the answer via `translate_answer()`.
11. Build next-best-action cards via `build_action_cards()` (intent + profile + coverage aware).
12. Generate dynamic follow-up `suggested_questions` for the current exchange.
13. Persist user question + assistant answer into `chat_messages`.
14. Return formal `QueryResponse` with all fields populated.

## E) Daily cron stage+embed
1. Worker cron runs at configured time (`CRON_INGEST_HOUR`/`CRON_INGEST_MINUTE`).
2. Scan MinIO objects under configured bucket/prefix.
3. For each match:
   - if prior `ingestion_progress.status='completed'` and object `last_modified` (or `etag`) is unchanged, skip.
   - else enqueue `process_csv_object_stage_only` then `backfill_embeddings_for_object`.
4. Idempotent insert keys prevent duplicate chunk rows.

## F) DLD daily sync cron
1. Worker cron fires at `DLD_CRON_HOUR:DLD_CRON_MINUTE` (default 22:30).
2. `sync_dld_data` calls `sync_all_dld_endpoints(from_date=yesterday, to_date=today)`.
3. For each of the 9 registered endpoints:
   - POST to DLD API with date window (static endpoints ignore dates).
   - Parse JSON response, extract records list.
   - Serialize each record as human-readable text.
   - Upsert into `rag_documents_raw` with `source_bucket="dld-api"`, `source_object_key="{name}/live"`, `row_hash` derived from unique ID field.
   - `ON CONFLICT DO NOTHING` ensures idempotency.
4. For each endpoint where `staged > 0`, enqueue `backfill_embeddings_for_object` with deterministic job ID.
5. Embedding backfill reads new staged rows and writes vectors into `rag_documents`.

## G) Daily memory purge cron (BE-WORK-05)
1. Worker cron runs daily at 02:00 UTC.
2. Deletes all `user_memory` rows where `expires_at < now()`.
3. Expired entries are already filtered at read-time; this job physically reclaims storage and honours data-retention promises.

## G) Embedding backfill path

1. Worker picks staged rows from `rag_documents_raw` in ascending `id`.
2. Cursor-based scan avoids repeated expensive sorts on large staged datasets.
3. Missing embeddings are inserted into `rag_documents`.
4. Timeout budget is controlled by `WORKER_JOB_TIMEOUT_SECONDS`.

---

## 7) Configuration Reference (important)

From `.env`:
- `POSTGRES_DSN`
- `REDIS_URL`
- `MINIO_ENDPOINT`, `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY`, `MINIO_SECURE`
- `OLLAMA_BASE_URL`, `OLLAMA_API_KEY`, `OLLAMA_EMBED_MODEL`, `OLLAMA_CHAT_MODEL`
- `VECTOR_DIM`
- `QUERY_HISTORY_TURNS`
- `WORKER_JOB_TIMEOUT_SECONDS`
- `CSV_READ_CHUNK_ROWS`
- `EMBED_BATCH_SIZE`
- `ROW_CHUNK_SIZE_CHARS`, `ROW_CHUNK_OVERLAP_CHARS`, `ROW_CHUNK_MIN_CHARS`
- `EMBED_TIMEOUT_SECONDS`, `EMBED_MAX_RETRIES`
- `INGEST_PROGRESS_FLUSH_EVERY_ROWS`
- `ADMIN_API_TOKEN`
- `AUTH_ACCESS_TOKEN_TTL_HOURS`
- `AUTH_PASSWORD_PBKDF2_ITERATIONS`
- `AUTH_PASSWORD_RESET_TOKEN_TTL_MINUTES`
- `AUTH_RETURN_RESET_TOKEN`
- `FRONTEND_RESET_PASSWORD_URL`
- `EMAIL_ENABLED`, `EMAIL_FROM`
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_USE_TLS`
- `CRON_INGEST_ENABLED`
- `CRON_INGEST_HOUR`, `CRON_INGEST_MINUTE`
- `CRON_INGEST_BUCKET`, `CRON_INGEST_PREFIX`
- `CRON_INGEST_RECURSIVE`, `CRON_INGEST_SUFFIX`

DLD open-data sync:
- `DLD_CRON_ENABLED` (default `false`)
- `DLD_CRON_HOUR`, `DLD_CRON_MINUTE` (default `22`, `30`)
- `DLD_REQUEST_TIMEOUT_SECONDS` (default `120`)
- `DLD_TRANSACTIONS_URL`, `DLD_RENTS_URL`, `DLD_PROJECTS_URL`, `DLD_VALUATIONS_URL`
- `DLD_BUILDINGS_URL`, `DLD_UNITS_URL`, `DLD_BROKERS_URL`, `DLD_DEVELOPERS_URL`, `DLD_LANDS_URL`

Critical invariant:
- `VECTOR_DIM` must match actual embed model output size.
  - Example: `nomic-embed-text` with `VECTOR_DIM=768`

---

## 8) Troubleshooting Runbook

## Symptom: `matches: []` from `/api/query`
Checks:
```sql
SELECT count(*) FROM rag_documents;
SELECT count(*) FROM rag_documents_raw;
```
Likely cause:
- data only staged, not embedded.
Fix:
- call `/api/admin/embed-object` or use `mode=stage_then_embed`.

## Symptom: `different vector dimensions 768 and 384`
Cause:
- model output dim and DB vector dim mismatch.
Fix:
- align `OLLAMA_EMBED_MODEL` and `VECTOR_DIM`, then re-ingest.

## Symptom: `input length exceeds context length`
Cause:
- chunk too long for embedding model.
Mitigation:
- fallback split logic exists; additionally reduce `ROW_CHUNK_SIZE_CHARS`.

## Symptom: `there is no unique or exclusion constraint matching ON CONFLICT`
Cause:
- missing matching unique index for conflict target.
Fix:
- create required unique index from `scripts/init_db.sql` / `app/db.py` schema.

## Symptom: admin token errors
Checks:
- header must be exactly `X-Admin-Token`
- value must equal `ADMIN_API_TOKEN`
- restart API after `.env` change

## Symptom: ingestion appears accepted but nothing inserts
Checks:
- worker is running
- same Redis for API and worker
- inspect worker traceback
- inspect `ingestion_progress.error`

---

## 9) Operational Commands

Start API:
```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

Start worker:
```bash
arq worker.WorkerSettings
```

Run tests for this project only:
```bash
PYTHONPATH=. .venv/bin/pytest -q tests
```

---

## 10) Suggested Usage Pattern for Large Files

Recommended for large CSVs:
1. `mode=stage_then_embed`
2. monitor `GET /api/admin/object-status`
3. verify `embedded_rows > 0`
4. then query `/api/query`

If embedding throughput is low:
- lower `EMBED_BATCH_SIZE`
- lower `ROW_CHUNK_SIZE_CHARS`
- lower `CSV_READ_CHUNK_ROWS`
- increase timeout/retries

---

## 11) Glossary

- Stage: storing chunked text+metadata without vectors.
- Embed: converting chunk text to vectors and writing to `rag_documents`.
- Full mode: stage+embed in one worker job path.
- Hybrid retrieval: combining semantic vector search and keyword search.
