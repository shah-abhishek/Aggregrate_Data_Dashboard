# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

---

## Quick Reference

### Common Commands

**Backend (FastAPI)**
```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# API development
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# Background worker
arq worker.WorkerSettings

# Tests
PYTHONPATH=. pytest -q tests/
pytest tests/test_ollama_retry.py -v  # Single test file
```

**Frontend (React + Vite)**
```bash
cd frontend
npm install

npm run dev        # Development server (port 3000)
npm run build      # Production build
npm run lint       # TypeScript type check
npm run clean      # Clear build artifacts
```

**Database**
```bash
# Local schema bootstrap
python scripts/init_local_db.py

# Check running queries
psql $POSTGRES_DSN -c "SELECT pid, query FROM pg_stat_activity WHERE state != 'idle';"
```

**Job Management**
```bash
# Cancel all jobs for a file
curl -X POST http://localhost:8000/api/admin/cancel-object \
  -H "X-Admin-Token: $ADMIN_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"bucket": "real-estate", "object_key": "path/file.csv", "mode": "all", "dry_run": false}'

# Check ingestion stats
curl http://localhost:8000/api/admin/stats -H "X-Admin-Token: $ADMIN_API_TOKEN"
```

---

## Architecture Overview

### High-Level Data Flow

```
User Query
    ↓
[FastAPI /api/query]
    ↓
├─→ [PostgreSQL: Load conversation history]
├─→ [Embed query] (Ollama embeddings)
├─→ [Hybrid search: pgvector + keyword RRF]
├─→ [Coverage assessment + guardrails]
├─→ [Language translation if needed]
├─→ [Generate next-best-action cards]
└─→ [Format QueryResponse schema]
    ↓
Return to Frontend with citations + coverage + safe_notice
```

### Async Ingestion Pipeline

```
MinIO CSV File
    ↓
[Webhook or Admin trigger]
    ↓
[Redis ARQ Queue]
    ↓
[Worker process]
    ├─→ Stage: process_csv_object_stage_only
    │   └→ Store chunked text in rag_documents_raw
    └─→ Embed: backfill_embeddings_for_object
        └→ Generate vectors + store in rag_documents
```

### Cron Jobs (Running in Worker)

| Job | Frequency | Purpose |
|-----|-----------|---------|
| `schedule_prefix_stage_then_embed` | Configurable (e.g., 9 PM daily) | Scan MinIO prefix for new/changed files |
| `purge_expired_memory` | Daily at 02:00 UTC | Delete expired `user_memory` entries |
| `export_training_dataset` | Weekly (optional) | Export anonymized training data |

---

## Core Architecture Components

### Backend Structure

**Query Orchestration** (`app/query.py`)
- Entry point: `POST /api/query` with multi-turn conversation support
- Returns formal `QueryResponse` schema with 26 fields (answer, citations, coverage, safe_notice, action_cards, etc.)
- Enforces guardrails: coverage assessment, PII detection, citation verification
- Supports both agentic (LangGraph) and legacy paths

**RAG & Embeddings** (`app/ollama.py`)
- `assess_coverage()`: categorizes evidence availability (none/low/moderate/high)
- `build_safe_notice()`: generates mandatory verification warnings when coverage is insufficient
- `apply_guardrails()`: PII redaction, citation enforcement, unsourced answer notes
- `translate_answer()`: translates final answer to user's language (ar, fr, zh, hi, ur) while maintaining citations

**Search & Retrieval** (`app/search.py`)
- Hybrid search: semantic (pgvector) + keyword (tsvector) via Reciprocal Rank Fusion (RRF)
- Filters by allowlisted domains (BE-SEARCH-06)
- Includes `last_updated_at` in citations (BE-SEARCH-07)

**Action Cards Engine** (`app/query.py::build_action_cards()`)
- Rule-based next-best-action recommendations
- Driven by intent (visa, property, mortgage, rent, flight, location, off-plan)
- Profile-aware fallback when no specific rules match
- Low-coverage verification card when evidence is insufficient

**Background Jobs** (`worker.py`)
- ARQ worker with cron scheduling
- Max concurrency: 1 job (controlled via `max_jobs` setting for stable memory)
- Job timeout: configurable via `WORKER_JOB_TIMEOUT_SECONDS`
- Idempotent jobs: deterministic job IDs prevent duplicates

**Privacy & Deletion** (`app/privacy.py`)
- `DELETE /api/account`: 12-step cascading deletion in single transaction
- Deletes: feedback, memory, memory profiles, onboarding answers, profiles, bookmarks, shared conversations, agent state checkpoints, chat messages, conversations, sessions, password reset tokens, user

**Training Pipeline** (`app/training.py`)
- Consent-aware: only users with `consent_anonymized_training = TRUE`
- PII scrubbing: emails, phones, IDs, Emirates IDs redacted
- Three dataset types: finetune (OpenAI-compatible JSONL), intent_classifier (Q+label), reranker (query+positive+negative)
- Separate from production data (filesystem JSONL export)

### Frontend Structure

**Key Directories**
- `src/components/`: Reusable UI components (Chatbot, MemoryDashboard, etc.)
- `src/app/`: Next.js App Router pages
- `src/lib/`: API client utilities, hooks

**Component Patterns**
- TypeScript for type safety
- Tailwind CSS (utility-first) for styling
- i18n support (i18next) for multi-language UI
- React Markdown for rendered responses
- Lucide React for icons

**API Integration**
- Axios for HTTP calls
- Bearer token auth for protected endpoints
- Proper handling of QueryResponse schema fields

### Database Schema (Key Tables)

| Table | Purpose |
|-------|---------|
| `rag_documents` | Final retrieval index (embedded chunks) |
| `rag_documents_raw` | Staging table (text-only, no vectors) |
| `chat_conversations` | Conversation sessions |
| `chat_messages` | Multi-turn conversation history |
| `user_profiles` | User preferences (language, style, consent flags) |
| `user_memory` | Persistent user preferences with TTL |
| `user_memory_profiles` | Agentic memory state snapshots |
| `app_users` | Auth identities |
| `user_feedback` | Thumbs up/down + reasons |
| `training_datasets` | Training export tracking |
| `agent_state_checkpoints` | LangGraph state for agentic path |

---

## Recent Changes (2026-03-11)

The codebase was enhanced with the **Personalization & Training Plan** implementation. All 27 items from the vision are now complete:

**New Features**
- Formal response schema (`QueryResponse` Pydantic model, BE-QUERY-18)
- Next-best-action engine with intent/profile/coverage awareness (BE-QUERY-17)
- Language-aware answer translation (BE-QUERY-19)
- Memory purge cron at 02:00 UTC (BE-WORK-05)
- 12-step cascading account deletion (BE-AUTH-07)

**Modified Files** (document updates only)
- `GAP_ANALYSIS.md`: Updated to 100% coverage
- `REQUIREMENTS.md`: Added BE-QUERY-16/17/18/19, BE-SEARCH-07, BE-WORK-05, FE-CONSENT-01; promoted items to P1
- `ARCHITECTURE.md`: Enhanced with query response schema, translation, action cards, memory purge details
- `README.md` (root & backend): Updated feature list with new capabilities

**See Also**: `GAP_ANALYSIS.md` for detailed requirement-by-requirement mapping.

---

## Important Patterns & Invariants

### Multi-Turn Conversation
- First query: omit `conversation_id` (backend auto-creates)
- Subsequent queries: send same `conversation_id` to preserve history
- History is loaded up to `QUERY_HISTORY_TURNS` (default 4) for context building
- Persistent if user is authenticated

### Consent & Privacy
- All training exports require user consent (`consent_anonymized_training = TRUE`)
- Users can toggle consent in settings anytime
- Account deletion cascades: no data left behind
- Training data separated from production (filesystem, not DB)

### Coverage Assessment
- `none`: No matching documents retrieved (always shows safe_notice)
- `low`: <20% of retrieved documents support the answer (shows safe_notice)
- `moderate`: 20-70% support
- `high`: >70% support
- Safe notice is MANDATORY when coverage < threshold

### Response Schema (`QueryResponse`)
Required fields:
- `answer`, `citations[]`, `coverage`, `safe_notice`, `action_cards[]`

Optional fields:
- `reasoning_trace`, `analytics_payload`, `trend_payload`

All fields must be populated before returning from `/api/query`.

### Job Idempotency
- Jobs identified by deterministic hash: `{function}:{bucket}:{object_key}`
- Re-running same job is deduplicated
- Use `force=true` on embed endpoint to bypass deduplication
- Document chunks deduplicated by `(bucket, object_key, row_hash, chunk_index)` tuple

### Ingestion Progress States
- `in_progress` / `stage_in_progress` / `embedding_in_progress`: Active
- `staged`: Text chunks stored, awaiting embedding
- `completed`: All data embedded and queryable
- `failed`: Error occurred (see `ingestion_progress.error`)

### Vector Dimension
- Must match actual embedding model output
- E.g., `nomic-embed-text` outputs 768-dim → set `VECTOR_DIM=768`
- DB column and API config must align or queries fail

---

## Configuration (`.env` Critical Settings)

```bash
# Database
POSTGRES_DSN=postgresql+asyncpg://user:pass@host:5432/db

# Queue
REDIS_URL=redis://localhost:6379

# Storage
MINIO_ENDPOINT=http://localhost:9000
MINIO_ACCESS_KEY=minioadmin
MINIO_SECRET_KEY=minioadmin123

# LLM (Ollama)
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_EMBED_MODEL=nomic-embed-text
OLLAMA_CHAT_MODEL=gpt-oss:20b
VECTOR_DIM=768

# Auth
ADMIN_API_TOKEN=change-me
AUTH_ACCESS_TOKEN_TTL_HOURS=24
AUTH_PASSWORD_RESET_TOKEN_TTL_MINUTES=30

# Training (optional)
TRAINING_CRON_ENABLED=true
TRAINING_CRON_DAY_OF_WEEK=0  # Monday
TRAINING_CRON_HOUR=3         # 3 AM

# Ingestion cron (optional)
CRON_INGEST_ENABLED=true
CRON_INGEST_HOUR=21
CRON_INGEST_MINUTE=0
CRON_INGEST_BUCKET=real-estate
CRON_INGEST_PREFIX=raw-docs
CRON_INGEST_SUFFIX=.csv
```

---

## Troubleshooting

**Symptom: Empty matches from `/api/query`**
- Data is only in `rag_documents_raw` (staged, not embedded)
- Action: Call `/api/admin/embed-object` or use `mode=stage_then_embed`

**Symptom: Vector dimension mismatch error**
- `VECTOR_DIM` config doesn't match actual embedding model output
- Action: Align config and re-ingest

**Symptom: Chunk too long for embedding**
- Fallback split logic exists in `app/ingest.py`
- Consider: reduce `ROW_CHUNK_SIZE_CHARS` if persistent

**Symptom: Training export finds no users**
- No users have consented to training export
- Check: `SELECT COUNT(*) FROM user_profiles WHERE consent_anonymized_training = TRUE`

**Symptom: Worker jobs not executing**
- Worker not running or Redis unreachable
- Check: Same Redis instance for API and worker
- Restart: `pkill -f "arq worker"`; then `arq worker.WorkerSettings`

---

## Development Notes

### Adding a New Endpoint
1. Create route in appropriate `app/` module (or new one)
2. Add Pydantic request/response models
3. Register router in `app/main.py`
4. Document in `ARCHITECTURE.md` / `README.md`
5. Add admin token check if needed: `_verify_admin_token(header)`

### Modifying Query Logic
- Entry: `app/query.py::query_endpoint()`
- Both paths (agentic + legacy) must return valid `QueryResponse`
- Always call: coverage assessment → safe notice → guardrails → translation → action cards
- Order matters: translation happens AFTER guardrails but BEFORE action cards

### Adding Database Table
1. Create schema in `app/db.py::ensure_db_schema()`
2. Add to `scripts/init_db.sql` for manual bootstrap
3. Add migration if using Alembic (currently manual)
4. Update `ARCHITECTURE.md` data model section

### Training Data Adjustments
- Modify rules in `app/training.py` (PII patterns, record builders)
- Adjust dataset config: `TRAINING_MIN_MESSAGES`, `TRAINING_TRAIN_FRAC`, etc.
- Test with `--dry-run` before triggering export

---

## Key Files Reference

| File | Purpose |
|------|---------|
| `backend/app/main.py` | FastAPI app setup, router registration, startup/shutdown hooks |
| `backend/app/query.py` | Query orchestration, response schema, action cards, translation |
| `backend/app/ollama.py` | LLM calls, embeddings, coverage assessment, guardrails, translation |
| `backend/app/search.py` | Hybrid retrieval (pgvector + keyword RRF) |
| `backend/app/privacy.py` | Account deletion cascade (12 steps) |
| `backend/app/training.py` | Consent-aware dataset export, PII scrubbing |
| `backend/worker.py` | ARQ worker config, cron schedules |
| `backend/ARCHITECTURE.md` | Detailed system design, API contracts, data model |
| `frontend/src/components/Chatbot.tsx` | Main chat UI, action cards consumption |
| `frontend/src/lib/api.ts` | API client, auth token management |
| `GAP_ANALYSIS.md` | Requirement-by-requirement alignment (100% complete) |
| `REQUIREMENTS.md` | Full specification with priority levels |

---

## Common Workflows

### Ingest a CSV File
```bash
# Option 1: Via admin API
curl -X POST http://localhost:8000/api/admin/ingest-object \
  -H "X-Admin-Token: $ADMIN_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"bucket": "real-estate", "object_key": "path/file.csv", "mode": "stage_then_embed", "dry_run": false}'

# Option 2: Via MinIO webhook (automatic)
# Set webhook target: POST http://localhost:8000/api/webhooks/minio

# Option 3: Via backfill
curl -X POST http://localhost:8000/api/admin/backfill \
  -H "X-Admin-Token: $ADMIN_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"bucket": "real-estate", "prefix": "raw-docs", "recursive": true, "mode": "stage_then_embed"}'
```

### Export Training Data
```bash
# On-demand
curl -X POST http://localhost:8000/api/admin/training/export \
  -H "X-Admin-Token: $ADMIN_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"dataset_type": "finetune"}'

# Check status
curl http://localhost:8000/api/admin/training/datasets \
  -H "X-Admin-Token: $ADMIN_API_TOKEN" | jq '.datasets[] | {id, status, record_count}'
```

### Debug a Query
```bash
# Test query with logging
curl -X POST http://localhost:8000/api/query \
  -H "Content-Type: application/json" \
  -d '{
    "question": "What is the cheapest apartment in Dubai?",
    "top_k": 8,
    "history_turns": 4
  }' | jq '.coverage, .safe_notice, .action_cards'
```

