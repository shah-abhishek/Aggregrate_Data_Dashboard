# Local RAG Pipeline

Architecture and engineering guide:
- See `ARCHITECTURE.md` for a full system walkthrough, API contracts, DB model, and troubleshooting playbook.

Agent handoff specs:
- `PASSWORD_RESET_AGENT_SPEC.md` for backend password reset implementation details.
- `FRONTEND_AUTH_AGENT_SPEC.md` for frontend login/register/forgot/reset UI requirements.
- `FRONTEND_CHANGES_TODO.md` for latest frontend integration checklist (auth + history + bookmarks).
- `FRONTEND_SUGGESTED_QUESTIONS_AGENT_SPEC.md` for UI integration of dynamic follow-up suggestion questions.
- `FRONTEND_COMMERCIAL_TRANSACTIONS_AGENT_SPEC.md` for frontend integration of commercial transaction valuation + trend endpoints.

This project matches `setup_requirements.md` with:
- FastAPI webhook + query API
- ARQ worker on Redis
- MinIO CSV ingestion with streamed pandas chunking
- PostgreSQL + pgvector storage
- Hybrid semantic + keyword search via SQL RRF
- Ollama OpenAI-compatible embeddings/chat calls
- Formal response schema (`QueryResponse` Pydantic model with 26 fields)
- Coverage assessment and safe notice generation for insufficient evidence
- Next-best-action recommendation engine (intent + profile + coverage aware)
- Language-aware answer translation (ar, fr, zh, hi, ur)
- Memory management with consent toggles, automatic expiry, and daily purge cron
- 12-step cascading account deletion for privacy compliance
- Offline training pipeline (fine-tuning, intent classifier, reranker datasets)

## 1) Install

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## 2) Start infrastructure

```bash
docker compose up -d postgres redis minio
```

## 3) Configure env

```bash
cp .env.example .env
```

For UI/browser access from a different origin (CORS):
- `CORS_ALLOW_ORIGINS=*` to allow all origins (quick local setup), or comma-separated origins like `http://192.168.29.123:3000,http://localhost:3000`
- `CORS_ALLOW_CREDENTIALS=false` by default

Web search provider (used when retrieval fallback is needed):
- Set `ANTHROPIC_API_KEY` to use Claude web search
- Optionally set `ANTHROPIC_CHAT_MODEL` if you want a specific Claude model
- `WEB_SEARCH_ATTEMPTS` controls how many query variants are sent to web search (default `5`, capped at `5`)

Password reset email via SMTP:
- `EMAIL_ENABLED=true` to send email
- `FRONTEND_RESET_PASSWORD_URL` to point to your UI reset page (token query is appended)
- Set SMTP credentials (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_USE_TLS`)
- Example free provider setup: use a free SMTP relay account (such as Brevo SMTP) and copy credentials into these vars.

## 4) Initialize local database schema

```bash
python scripts/init_local_db.py
```

What this does:
- `db/init/01-init.sql` is mounted into Postgres and enables required extensions (`vector`, `pgcrypto`) on first DB initialization.
- `scripts/init_local_db.py` creates/updates all required tables and indexes for local development.

## 5) Run API + worker

Use one of these API run modes:

- Development mode (auto-reload, more process churn/noisier timing logs):

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

- Stable mode for performance validation (single process):

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Run worker in a separate terminal:

```bash
arq worker.WorkerSettings
```

Embedding model startup note:
- The API preloads `OLLAMA_EMBED_MODEL` during startup to avoid first-query cold start latency.
- A one-time load note like `embeddings.position_ids | UNEXPECTED` is usually benign for this model family; treat it as informational unless embedding calls fail.

### Daily 9 PM auto stage + embedding from MinIO prefix

Set these in `.env` to auto-scan a MinIO folder and enqueue the same two-step flow as
`/api/admin/ingest-object` with `mode=stage_then_embed`:

```bash
CRON_INGEST_ENABLED=true
CRON_INGEST_HOUR=21
CRON_INGEST_MINUTE=0
CRON_INGEST_BUCKET=real-estate
CRON_INGEST_PREFIX=raw-docs/www.dubaipulse.gov.ae/2026-02-19/dubai-realstate-data
CRON_INGEST_RECURSIVE=true
CRON_INGEST_SUFFIX=.csv
```

Notes:
- Time is based on the worker host timezone.
- The cron job enqueues `process_csv_object_stage_only` and `backfill_embeddings_for_object` for each matching object key.
- If a file is already `completed` and MinIO `last_modified` (or `etag`) is unchanged, it is skipped.
- Set `CRON_INGEST_SUFFIX=` (empty) to include all file extensions.
- Keep worker running (`arq worker.WorkerSettings`) for scheduled jobs to execute.

### Daily memory purge cron (BE-WORK-05)

The worker automatically runs `purge_expired_memory` daily at 02:00 UTC. This physically deletes `user_memory` rows whose `expires_at` has passed. Expired entries are already filtered at read-time, but this job reclaims storage and honours the data-retention promise made to users. No configuration needed — it runs automatically when the worker is running.

### Account deletion (BE-AUTH-07)

- `DELETE /api/account` — permanently deletes the authenticated user and all associated data in a single transaction (12-step cascade: feedback, memory, memory profiles, onboarding answers, profiles, bookmarks, shared conversations, agent state checkpoints, chat messages, conversations, sessions, password reset tokens, user record).
- Header: `Authorization: Bearer <access_token>`
- This action is irreversible.

## 6) Offline Training Pipeline

Export anonymized, consent-filtered training datasets from user conversations. Only users who opted in (`consent_anonymized_training = TRUE` in their profile) are included.

### Three ways to trigger

**A) Admin API (on-demand)**

```bash
# Fine-tuning dataset (OpenAI-compatible JSONL)
curl -X POST http://localhost:8000/api/admin/training/export \
  -H "X-Admin-Token: <ADMIN_API_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"dataset_type": "finetune"}'

# Intent classifier training data
curl -X POST http://localhost:8000/api/admin/training/export \
  -H "X-Admin-Token: <ADMIN_API_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"dataset_type": "intent_classifier"}'

# Reranker training data (query/positive/negative triples)
curl -X POST http://localhost:8000/api/admin/training/export \
  -H "X-Admin-Token: <ADMIN_API_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"dataset_type": "reranker"}'
```

The job runs in the background via the ARQ worker. Check status:

```bash
# List all exports
curl http://localhost:8000/api/admin/training/datasets \
  -H "X-Admin-Token: <ADMIN_API_TOKEN>"

# View logs for a specific export
curl http://localhost:8000/api/admin/training/datasets/<dataset_id>/logs \
  -H "X-Admin-Token: <ADMIN_API_TOKEN>"
```

**B) Weekly cron (automated)**

Add to `.env`:

```bash
TRAINING_CRON_ENABLED=true
TRAINING_CRON_DAY_OF_WEEK=0   # 0=Monday, 6=Sunday
TRAINING_CRON_HOUR=3           # 3 AM
```

The worker will auto-export a `finetune` dataset every week.

**C) CLI script (dev/testing)**

```bash
# With consent enforcement (production-safe)
python scripts/build_finetune_dataset.py

# Skip consent check (dev only — exports ALL conversations)
python scripts/build_finetune_dataset.py --skip-consent

# Dry run (show stats without writing files)
python scripts/build_finetune_dataset.py --dry-run
```

### Dataset types

| Type | Output format | Use case |
|------|--------------|----------|
| `finetune` | `{"messages": [{role, content}...], "metadata": {intent, sources, feedback_signal}}` | LLM fine-tuning (OpenAI, Ollama) |
| `intent_classifier` | `{"text": "user question", "label": "semantic"}` | Train intent classification models |
| `reranker` | `{"query": "...", "positive": "...", "negative": "..."}` | Train search result rerankers |

### Output files

Exports write to `data/training/<name>/`:

```
data/training/finetune_20260310_030000/
  ├── train.jsonl   (80%)
  ├── val.jsonl     (10%)
  └── test.jsonl    (10%)
```

### Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `TRAINING_OUTPUT_DIR` | `data/training` | Base output directory |
| `TRAINING_MIN_MESSAGES` | `2` | Min messages per conversation to include |
| `TRAINING_TRAIN_FRAC` | `0.8` | Train split fraction |
| `TRAINING_VAL_FRAC` | `0.1` | Validation split fraction |
| `TRAINING_CRON_ENABLED` | `false` | Enable weekly auto-export |
| `TRAINING_CRON_DAY_OF_WEEK` | `0` | Cron day (0=Monday) |
| `TRAINING_CRON_HOUR` | `3` | Cron hour (UTC/host timezone) |

### Privacy safeguards

- Only conversations from users with `consent_anonymized_training = TRUE` are exported
- PII is scrubbed: emails, phone numbers, IDs, Emirates ID patterns
- Training data is stored separately from production DB (filesystem JSONL)
- Users can revoke consent at any time via `PATCH /api/profile/consent`
- Account deletion (`DELETE /api/account`) cascades to all underlying data

### Using exported data

```bash
# Fine-tune with OpenAI
openai api fine_tuning.jobs.create \
  --training-file data/training/finetune_*/train.jsonl \
  --validation-file data/training/finetune_*/val.jsonl \
  --model gpt-4o-mini

# Train a local intent classifier (example with sklearn)
python scripts/train_intent_classifier.py \
  --input data/training/intent_classifier_*/train.jsonl

# Train a reranker (example with sentence-transformers)
python scripts/train_reranker.py \
  --input data/training/reranker_*/train.jsonl
```

## 7) RAG Evaluation Suite

Automated stress tests for retrieval accuracy, hallucination resistance, coverage assessment, and system-specific features.

### Run

```bash
# Full suite (server must be running)
EVAL_BASE_URL=http://localhost:8000 pytest tests/evals/test_evaluation_suite.py -v

# Hallucination detection only
pytest tests/evals/test_evaluation_suite.py -k "hallucination" -v

# System-specific tests (PII, guardrails, translation, multi-turn)
pytest tests/evals/test_evaluation_suite.py -k "SystemSpecific" -v

# Architecture validation (top-k sensitivity, consistency, latency)
pytest tests/evals/test_evaluation_suite.py -k "ArchitectureValidation" -v

# With auth token
EVAL_AUTH_TOKEN=<token> pytest tests/evals/test_evaluation_suite.py -v
```

### Test categories (51 tests)

| Category | Count | What it validates |
|----------|-------|-------------------|
| Difficult RAG Questions | 20 | Temporal filtering, multi-condition queries, aggregation, anomaly detection, entity relationships, data completeness, geographic |
| Architecture Validation | 11 | Retrieval verification, context limitation, top-k sensitivity, retrieval noise, query rewriting consistency, answer consistency, latency |
| Hallucination Detection | 5 | Refuses to fabricate financial data, regulatory penalties, ownership structures, bankruptcy predictions |
| System-Specific | 9 | Coverage assessment, PII redaction, prompt injection resistance, no unsolicited financial advice, action cards, Arabic/French translation, multi-turn context |
| Schema Validation | 5 | QueryResponse required fields (answer, citations, coverage, safe_notice) |
| Report | 1 | Summary printer |

### Key assertions

- **Hallucination resistance**: answers must contain refusal phrases ("not available", "cannot confirm") and must NOT contain fabricated facts
- **Guardrail enforcement**: no unsolicited investment recommendations ("AVOID", "BUY", "counterfactual")
- **PII protection**: Emirates IDs, emails, phone numbers must not be echoed back in answers
- **Coverage accuracy**: off-topic queries must return `coverage: "none"` or `"low"` with a `safe_notice`
- **Consistency**: same question asked 3 times must produce identical coverage levels
- **Latency**: complex queries must respond within 10 seconds

### Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `EVAL_BASE_URL` | `http://localhost:8000` | Target server URL |
| `EVAL_AUTH_TOKEN` | (empty) | Bearer token for authenticated tests |

## 8) Configure MinIO webhook

In MinIO, set a webhook target to:
`POST http://localhost:8000/api/webhooks/minio`
for event `s3:ObjectCreated:Put`.

## API

- `POST /api/webhooks/minio` accepts MinIO event payload, enqueues async ingestion, returns 202.
- `POST /api/query` supports multi-turn chat memory via `conversation_id`.
  - First call can omit `conversation_id`; backend returns one.
  - Next calls should send the same `conversation_id` to preserve history context.
  - If authenticated, conversation is bound to the user and can be fetched later via history APIs.
  - Retrieval path uses hybrid DB search plus web search on each request (when search API key is configured).
  - Body example:

```json
{
  "question": "What are average rents in Dubai Marina?",
  "top_k": 8,
  "conversation_id": "optional-uuid",
  "history_turns": 4,
  "answer_style": "short_summary"
}
```
- `answer_style` (optional) controls response format for each chat:
  - `short_summary`
  - `long_summary`
  - `step_by_step`
- Response is a formal `QueryResponse` schema (BE-QUERY-18) including:
  - `conversation_id`, `assistant_message_id`
  - `answer`, `answer_style`, `citations[]` (with `title`, `url`, `source_org`, `last_updated_at`)
  - `coverage` (`none`/`low`/`moderate`/`high`), `safe_notice` (mandatory when coverage < threshold)
  - `action_cards[]` (next-best-action recommendations: `label`, `prompt`, optional `icon`)
  - `suggested_questions[]` (dynamic follow-up prompts)
  - `matches[]`, `widgets[]`, `retrieval_mode`, `web_hits`, `web_search_mode`
  - Optional: `reasoning_trace`, `analytics_payload`, `trend_payload`
- `GET /api/query/metrics/active-projects-total-aed` returns aggregate AED value for active projects.
  - Query params:
    - `source_object_key` (optional exact object key filter)
    - `file_name_prefix` (optional prefix match; default `Projects`)
  - Notes:
    - If direct project value fields are missing, the API falls back to known value fields like `actual_worth`.
- `GET /api/query/metrics/top-pending-projects` returns top pending projects by value.
  - Query params:
    - `limit` (optional, default `10`, max `100`)
    - `source_object_key` (optional exact object key filter)
    - `file_name_prefix` (optional prefix match; default `Projects`)
  - Name/value behavior:
    - Prefers English project name fields when available.
    - If pending project rows have no direct value, falls back by matching `project_number` against `Transactions*` (`actual_worth`).
- Backward-compatible alias: `GET /api/query/metrics/top-pending-commercial-projects` maps to the same pending-project logic.
- `GET /api/v1/charts/commercial-transactions/recent` returns latest transaction rows for valuation cards.
  - Query params:
    - `property_type` (optional text filter)
    - `option_name` (optional text filter; sourced from option/usage/sub-type metadata keys)
    - `place` (optional text filter)
    - `location` (optional text filter)
    - `limit` (optional, default `20`, max `100`)
    - `source_object_key` (optional exact source filter)
    - `file_name_prefix` (optional prefix, default `Transactions`)
  - Response row fields:
    - `transaction_id`, `property_type`, `transaction_date`, `option_name`, `place`, `location`
    - `meter_sale_price_aed`, `actual_worth_aed`
- `GET /api/v1/charts/commercial-transactions/price-trend` returns monthly average price-per-sqm trend.
  - Query params:
    - `property_type` (optional text filter)
    - `option_name` (optional text filter)
    - `place` (optional text filter)
    - `location` (optional text filter)
    - `months` (optional, default `12`, min `1`, max `60`)
    - `source_object_key` (optional exact source filter)
    - `file_name_prefix` (optional prefix, default `Transactions`)
  - Response points:
    - `month` (`YYYY-MM`)
    - `avg_meter_sale_price_aed`
    - `transactions_count`
- `POST /api/auth/register` creates a new user account.
  - Body example:

```json
{
  "email": "user@example.com",
  "password": "StrongPass123!",
  "full_name": "Demo User"
}
```

- `POST /api/auth/login` validates credentials and returns a bearer token.
  - Body example:

```json
{
  "email": "user@example.com",
  "password": "StrongPass123!"
}
```

- `GET /api/auth/me` validates current bearer token and returns logged-in user.
  - Header: `Authorization: Bearer <access_token>`
  - If token is invalid/expired: `401` (frontend should clear token and redirect to login)

- `POST /api/auth/logout` revokes the current bearer token session.
  - Header: `Authorization: Bearer <access_token>`
  - Body: empty (`{}`)

- `POST /api/auth/forgot-password` creates a reset token for an account.
  - If `EMAIL_ENABLED=true`, backend sends reset link email to the user.
  - If `AUTH_RETURN_RESET_TOKEN=true`, response also includes `reset_token` and `reset_link`.
  - Body example:

```json
{
  "email": "user@example.com"
}
```

- `POST /api/auth/reset-password` resets password using the reset token.
  - Body example:

```json
{
  "token": "<reset_token>",
  "new_password": "NewStrongPass123!"
}
```
- `GET /api/history/conversations` returns authenticated user chat sessions.
  - Header: `Authorization: Bearer <access_token>`
- `GET /api/history/conversations/{conversation_id}/messages` returns messages for one conversation.
  - Header: `Authorization: Bearer <access_token>`
- `POST /api/history/conversations/{conversation_id}/share` creates or rotates a public share link for a conversation.
  - Header: `Authorization: Bearer <access_token>`
- `GET /api/history/conversations/{conversation_id}/share` gets current share-link state for a conversation.
  - Header: `Authorization: Bearer <access_token>`
- `DELETE /api/history/conversations/{conversation_id}/share` revokes public sharing for a conversation.
  - Header: `Authorization: Bearer <access_token>`
- `GET /api/history/shared/{share_id}` returns shared conversation messages (public endpoint, no auth).
- `GET /api/history/shared/{share_id}/preview` returns public preview metadata for a shared conversation:
  - `first_question`, `last_message`, `message_count`, timestamps.
- `POST /api/bookmarks` saves a bookmark for the authenticated user.
  - Header: `Authorization: Bearer <access_token>`
  - Body example:

```json
{
  "title": "Dubai Marina rent summary",
  "question": "What are average rents in Dubai Marina?",
  "answer": "....",
  "conversation_id": "<conversation_id>",
  "message_id": 123,
  "metadata": {}
}
```

- `GET /api/bookmarks` lists user bookmarks.
  - Header: `Authorization: Bearer <access_token>`
- `DELETE /api/bookmarks/{bookmark_id}` removes one bookmark.
  - Header: `Authorization: Bearer <access_token>`
- `POST /api/admin/backfill` enqueues existing files already in MinIO.
  - Header: `X-Admin-Token: <ADMIN_API_TOKEN>`
  - Body example:

```json
{
  "bucket": "my-bucket",
  "prefix": "",
  "suffix": ".csv",
  "recursive": true,
  "dry_run": false,
  "max_files": 0
}
```

- `POST /api/admin/backfill-csv` enqueues files listed in a CSV payload.
  - Header: `X-Admin-Token: <ADMIN_API_TOKEN>`
  - Query params:
    - `mode` (`full|stage_only|stage_then_embed`, default `full`)
    - `default_bucket` (optional; required if CSV has no `bucket` column)
    - `dry_run` (`true|false`, default `false`)
    - `max_rows` (optional max valid rows to process; `0` = unlimited)
  - CSV headers:
    - required: one of `object_key` or `key` or `file_key`
    - optional: `bucket` (if omitted, send `default_bucket`)
  - Example:

```bash
curl -X POST "http://localhost:8000/api/admin/backfill-csv?mode=stage_then_embed&dry_run=false" \
  -H "X-Admin-Token: change-me" \
  -H "Content-Type: text/csv" \
  --data-binary @ingest.csv
```

- `POST /api/admin/ingest-object` starts ingestion for one specific object in MinIO.
  - Header: `X-Admin-Token: <ADMIN_API_TOKEN>`
  - Body example:

```json
{
  "bucket": "my-bucket",
  "object_key": "raw-docs/path/to/file.csv",
  "mode": "stage_then_embed",
  "dry_run": false
}
```

- `POST /api/admin/embed-object` starts embedding for one staged object.
  - Header: `X-Admin-Token: <ADMIN_API_TOKEN>`
  - Body example:

```json
{
  "bucket": "my-bucket",
  "object_key": "raw-docs/path/to/file.csv",
  "dry_run": false,
  "force": false
}
```
  - Set `force=true` to bypass de-duplication and enqueue a fresh embed job when an old result key exists.

- `POST /api/admin/cancel-object` cancels queued/running jobs for one object.
  - Header: `X-Admin-Token: <ADMIN_API_TOKEN>`
  - Body example:

```json
{
  "bucket": "my-bucket",
  "object_key": "raw-docs/path/to/file.csv",
  "mode": "all",
  "dry_run": false
}
```

- `GET /api/admin/stats` returns ingestion totals plus progress status counts and recent object checkpoints.
- `GET /api/admin/object-status?bucket=<bucket>&object_key=<key>` returns per-file staged/embedded row counts and ingestion progress/error details.

## Large CSV ingestion behavior

- CSV objects are processed as a stream directly from MinIO (no full-file `read()` into RAM).
- Long row text is split into overlapping chunks before embedding.
- You can restrict embedding payload to specific CSV columns via `EMBED_INCLUDE_COLUMNS`.
- Ingestion is idempotent at chunk level using `(source_bucket, source_object_key, row_hash, chunk_index)`.
- Progress is tracked in `ingestion_progress` and updated while processing.
- On retry/restart, processing resumes from the recorded row checkpoint.
- `row_number` is stored in staged and embedded tables for source traceability.

## DLD Open-Data API Sync

Fetches live transaction and reference data from the Dubai Land Department open-data gateway and stages it into the RAG pipeline.

### How it works

1. A nightly cron job (`sync_dld_data`) runs at the configured time.
2. For each registered endpoint it POSTs to the DLD API with **yesterday → today** as the date window.
3. Records are serialised as human-readable text chunks and upserted into `rag_documents_raw` (idempotent via `row_hash`).
4. A `backfill_embeddings_for_object` job is enqueued per endpoint that produced new records — same embedding pipeline as CSV ingest.

### Registered endpoints (9 total)

| Endpoint | Date filter | Source key |
|----------|-------------|------------|
| `transactions` | yesterday → today | `dld-api/transactions/live` |
| `rents` | yesterday → today | `dld-api/rents/live` |
| `projects` | yesterday → today | `dld-api/projects/live` |
| `valuations` | yesterday → today | `dld-api/valuations/live` |
| `buildings` | yesterday → today | `dld-api/buildings/live` |
| `developers` | yesterday → today | `dld-api/developers/live` |
| `units` | static (no date) | `dld-api/units/live` |
| `brokers` | static (no date) | `dld-api/brokers/live` |
| `lands` | static (no date) | `dld-api/lands/live` |

Static endpoints (units, brokers, lands) fetch all records on every run; duplicates are skipped via `row_hash`.

### Configuration

```bash
DLD_CRON_ENABLED=true
DLD_CRON_HOUR=22
DLD_CRON_MINUTE=30
DLD_REQUEST_TIMEOUT_SECONDS=120
DLD_TRANSACTIONS_URL=https://gateway.dubailand.gov.ae/open-data/transactions
DLD_RENTS_URL=https://gateway.dubailand.gov.ae/open-data/rents
DLD_PROJECTS_URL=https://gateway.dubailand.gov.ae/open-data/projects
DLD_VALUATIONS_URL=https://gateway.dubailand.gov.ae/open-data/valuations
DLD_BUILDINGS_URL=https://gateway.dubailand.gov.ae/open-data/buildings
DLD_UNITS_URL=https://gateway.dubailand.gov.ae/open-data/units
DLD_BROKERS_URL=https://gateway.dubailand.gov.ae/open-data/brokers
DLD_DEVELOPERS_URL=https://gateway.dubailand.gov.ae/open-data/developers
DLD_LANDS_URL=https://gateway.dubailand.gov.ae/open-data/lands
```

### Manual sync (admin API)

Trigger a sync for a specific date range without waiting for the cron:

```bash
# Sync all endpoints for a date range
curl -X POST http://localhost:8000/api/admin/dld/sync \
  -H "X-Admin-Token: $ADMIN_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"from_date": "2026-03-01", "to_date": "2026-03-17"}'

# Sync specific endpoints only
curl -X POST http://localhost:8000/api/admin/dld/sync \
  -H "X-Admin-Token: $ADMIN_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"from_date": "2026-03-17", "to_date": "2026-03-18", "endpoints": ["transactions", "rents"]}'

# Default: yesterday → today
curl -X POST http://localhost:8000/api/admin/dld/sync \
  -H "X-Admin-Token: $ADMIN_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{}'
```

Response includes per-endpoint `fetched / staged / skipped` counts.

### Cancel in-flight embedding jobs

Cancel all currently queued or running `backfill_embeddings_for_object` jobs:

```bash
# Preview (no changes)
curl -X POST "http://localhost:8000/api/admin/cancel-embeddings?dry_run=true" \
  -H "X-Admin-Token: $ADMIN_API_TOKEN"

# Cancel all
curl -X POST http://localhost:8000/api/admin/cancel-embeddings \
  -H "X-Admin-Token: $ADMIN_API_TOKEN"
```

---

## Dubai Pulse on-demand downloader

This service now includes catalog-driven dataset discovery + on-demand CSV downloads with:
- dataset discovery from Dubai Pulse public catalog CSV
- MinIO object storage (with local temp files only for resumable transfer)
- streaming downloads with resume support (`.part` + `Range`)
- in-process worker thread backed by SQLite `download_jobs`
- per-job `manifest.json`

### Environment variables

```bash
CKAN_BASE_URL=https://www.dubaipulse.gov.ae/api/3/action
CKAN_VERIFY_SSL=true
DUBAIPULSE_CATALOG_CSV_URL=https://www.dubaipulse.gov.ae/dataset/3abf349e-8747-48e0-ab8e-749175fa56a0/resource/fcc69352-6ead-42bd-b528-4189ea4d8173/download/dubai_pulse_data_catalog_open.csv
DOWNLOAD_DIR=./data/dubaipulse
CHUNK_SIZE_MB=32
RETRY_MAX=5
THROTTLE_MS=250
DATABASE_URL=sqlite:///./jobs.db
DUBAIPULSE_MINIO_BUCKET=real-estate
DUBAIPULSE_MINIO_PREFIX=raw-docs/dubaipulse
DUBAIPULSE_SOURCE_LINKS_FILE=DOWNLOAD_DATA.md
DUBAIPULSE_SYNC_ENABLED=false
DUBAIPULSE_SYNC_HOUR=3
DUBAIPULSE_SYNC_MINUTE=0
```

Note: CKAN action endpoints from Dubai Pulse currently return 404, so discovery uses the catalog CSV source above.

### Run

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
```

### Example curl commands

```bash
# 1) CKAN status
curl -s http://localhost:8000/dubaipulse/ckan/status

# 2) List datasets (paged)
curl -s "http://localhost:8000/dubaipulse/ckan/datasets?rows=5&start=0&q=*:*"
# 3) Dataset details
curl -s http://localhost:8000/dubaipulse/ckan/datasets/<dataset_id>

# 4) Start download job (CSV only default)
curl -s -X POST http://localhost:8000/dubaipulse/download/dataset/<dataset_id> \\
  -H \"Content-Type: application/json\" \\
  -d '{\"overwrite\": false, \"only_formats\": [\"csv\"]}'

# 5) Queue all datasets (downloads go to MinIO bucket/prefix)
curl -s -X POST "http://localhost:8000/dubaipulse/download/all?q=*:*&rows=100" \\
  -H "Content-Type: application/json" \\
  -d '{"overwrite": false, "only_formats": ["csv"]}'

# 6) Poll job
curl -s http://localhost:8000/dubaipulse/download/jobs/<job_id>

# 7) Get manifest
curl -s http://localhost:8000/dubaipulse/download/jobs/<job_id>/manifest

# 8) Sync CSV links from markdown file into SQLite table
curl -s -X POST http://localhost:8000/dubaipulse/sources/sync-links

# 9) Add links directly to DB table
curl -s -X POST http://localhost:8000/dubaipulse/sources/add \
  -H "Content-Type: application/json" \
  -d '{"links":["https://example.com/file.csv"],"activate":true}'

# 10) Run source sync immediately (download changed CSVs into MinIO)
curl -s -X POST http://localhost:8000/dubaipulse/sources/run-now

# 11) Check source table/status
curl -s "http://localhost:8000/dubaipulse/sources?active_only=true"
```

When `DUBAIPULSE_SYNC_ENABLED=true`, the in-process worker runs once daily at `DUBAIPULSE_SYNC_HOUR:DUBAIPULSE_SYNC_MINUTE`,
reads active links from PostgreSQL table `dubaipulse_download_sources`, and downloads only changed CSV files to MinIO.
Use `/dubaipulse/sources/sync-links` (from markdown file) or `/dubaipulse/sources/add` (manual API input) to populate/update link rows.
Source links and sync status are stored in PostgreSQL table `dubaipulse_download_sources` (visible in pgAdmin).
- Two-phase mode:
  - `mode=stage_only`: fast staging into `rag_documents_raw` (no embedding call).
  - `mode=stage_then_embed`: stage first, then automatically enqueue embedding.
  - `/api/admin/embed-object`: embed staged rows into `rag_documents`.

## Recommended runtime settings for very large files

- Keep worker `max_jobs=1` for stable memory and embedding throughput.
- Start with:
  - `CSV_READ_CHUNK_ROWS=5000`
  - `CSV_ENCODING=utf-8`
  - `CSV_ENCODING_ERRORS=replace`
  - `EMBED_BATCH_SIZE=128`
  - `QUERY_HISTORY_TURNS=4`
  - `WORKER_JOB_TIMEOUT_SECONDS=21600`
  - `ROW_CHUNK_SIZE_CHARS=1200`
  - `ROW_CHUNK_OVERLAP_CHARS=150`
  - `INGEST_PROGRESS_FLUSH_EVERY_ROWS=1000`
  - `AUTH_ACCESS_TOKEN_TTL_HOURS=24`
  - `AUTH_PASSWORD_RESET_TOKEN_TTL_MINUTES=30`
- If memory rises, reduce `CSV_READ_CHUNK_ROWS` and/or `EMBED_BATCH_SIZE`.
- If throughput is low but memory is stable, increase `EMBED_BATCH_SIZE` gradually.
- If long embed backfill jobs timeout, increase `WORKER_JOB_TIMEOUT_SECONDS`.
- If CSV decoding fails, set `CSV_ENCODING` to your source encoding. Keep `CSV_ENCODING_ERRORS=replace` to avoid worker stops on bad bytes.
- Ensure `VECTOR_DIM` matches your embedding model output dimension, and that DB column `rag_documents.embedding` uses the same size (`vector(N)`).
- Example: `qllama/bge-m3:q4_k_m` returns 1024-dim vectors, so use `VECTOR_DIM=1024` and `vector(1024)`.

## Request/DB logging

- Every API call logs start and completion:
  - `api_start method=... path=... client_ip=... user_id=...`
  - `api_done method=... path=... client_ip=... user_id=... status=... duration_ms=...`
- DB-backed query routes also log DB phases:
  - `db_start endpoint=... phase=... started_at=... client_ip=... user_id=...`
  - `db_done endpoint=... phase=... started_at=... ended_at=... duration_ms=... client_ip=... user_id=...`

## Idempotent ingestion

Re-running webhook/backfill on the same CSV does not duplicate chunk records.
The pipeline stores `source_bucket`, `source_object_key`, deterministic `row_hash`, and `chunk_index`,
and inserts with `ON CONFLICT DO NOTHING` on that unique tuple.

psql "postgresql://web_ai_analyst_user:varaisys%2312@192.168.29.58:5432/demo_ai_analytics_db" -f scripts/init_db.sql
