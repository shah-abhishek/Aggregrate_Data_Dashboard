# Web AI Analyst — Requirements Document

**Project:** Dubai Real Estate AI Assistant
**Version:** 1.1
**Date:** 2026-03-10
**Last Updated:** 2026-03-11

---

## 1. Project Overview

Web AI Analyst is a full-stack AI-powered assistant for Dubai real estate analytics. It provides intelligent search, conversational AI, data visualization, and personalized recommendations using a Retrieval-Augmented Generation (RAG) pipeline with agentic reasoning.

**Domain:** Dubai real estate market — commercial transactions, property trends, investment analysis, project discovery.

---

## 2. System Architecture

### 2.1 Technology Stack

| Layer | Technology |
|-------|-----------|
| **Frontend** | React 19, TypeScript, Vite 6, Tailwind CSS 4 |
| **Backend** | FastAPI, Python 3.12, Uvicorn |
| **Database** | PostgreSQL + pgvector extension |
| **Cache/Queue** | Redis + ARQ (async job queue) |
| **Object Storage** | MinIO (S3-compatible) |
| **LLM** | Ollama (local) or Anthropic Claude |
| **Embeddings** | Ollama (all-minilm, 768-dim) |
| **Agent Framework** | LangGraph + LangChain |
| **Charts** | Recharts (frontend), SQL-based aggregation (backend) |
| **i18n** | react-i18next (en, ar, fr, zh, hi, ur) |
| **Testing** | pytest (backend), Vitest (frontend) |

### 2.2 Infrastructure (Docker Compose)

- PostgreSQL with pgvector, pgcrypto extensions
- Redis
- MinIO
- ARQ background worker with cron scheduling

---

## 3. Backend Requirements

### 3.1 Authentication & Authorization

| ID | Requirement | Priority |
|----|------------|----------|
| BE-AUTH-01 | User registration with email/password (PBKDF2-SHA256 hashing, 310k iterations) | P0 |
| BE-AUTH-02 | Login with bearer token generation | P0 |
| BE-AUTH-03 | Logout with session revocation | P0 |
| BE-AUTH-04 | Get current user info (`/auth/me`) | P0 |
| BE-AUTH-05 | Password reset flow with token generation and email delivery (optional SMTP) | P1 |
| BE-AUTH-06 | Configurable session TTL (default 24 hours) | P1 |
| BE-AUTH-07 | Account deletion with cascading data removal (12-step transaction: feedback, memory, memory profiles, onboarding, profile, bookmarks, shared conversations, agent checkpoints, messages, conversations, sessions, tokens, user) | P1 |

**Endpoints:**
- `POST /api/auth/register`
- `POST /api/auth/login`
- `POST /api/auth/logout`
- `GET /api/auth/me`
- `POST /api/auth/forgot-password`
- `POST /api/auth/reset-password`

### 3.2 Query API — Main Intelligence Engine

| ID | Requirement | Priority |
|----|------------|----------|
| BE-QUERY-01 | Accept natural language questions via `POST /api/query` | P0 |
| BE-QUERY-02 | Intent detection: route to semantic, calculator, SQL, trend analysis, or discovery mode | P0 |
| BE-QUERY-03 | Hybrid search (semantic + keyword) with Reciprocal Rank Fusion (RRF) | P0 |
| BE-QUERY-04 | Personalization via user profile (area, property type, budget boosting) | P1 |
| BE-QUERY-05 | File-chat mode: scoped search to a single uploaded CSV (`source_object_key`) | P1 |
| BE-QUERY-06 | Web search integration (Anthropic or SearchAPI.io) with retry logic and configurable attempts | P1 |
| BE-QUERY-07 | Chart generation detection for transaction trend requests | P1 |
| BE-QUERY-08 | Analytics query: SQL generation for aggregations (count, sum, group by) | P1 |
| BE-QUERY-09 | Multi-turn conversation context (configurable history turns, default 4) | P1 |
| BE-QUERY-10 | Structured citation attribution from source metadata | P0 |
| BE-QUERY-11 | Guardrails: PII detection, citation enforcement, hallucination checks, knowledge-base source allowlisting | P0 |
| BE-QUERY-12 | Coverage assessment: evaluate answer completeness (none/low/moderate/high) | P1 |
| BE-QUERY-13 | Configurable answer style: `short_summary`, `long_summary`, `step_by_step` | P1 |
| BE-QUERY-14 | Web search mode: `off`, `auto`, `on` | P1 |
| BE-QUERY-15 | Knowledge-base source allowlisting: only retrieve documents from configured allowed sources (`RAG_ALLOWED_SOURCES`); enforced at SQL level in hybrid search | P0 |
| BE-QUERY-16 | Mandatory `safe_notice` field in response when citation coverage < threshold; `build_safe_notice()` returns verification warnings for `none` and `low` coverage | P1 |
| BE-QUERY-17 | Backend next-best-action recommendation engine: rule-based `build_action_cards()` generates contextual action cards based on query intent, keywords, user profile, and coverage level; returns up to 4 cards per response | P1 |
| BE-QUERY-18 | Formal RAG response schema: `QueryResponse` Pydantic model with required fields (`answer`, `citations[]`, `coverage`, `safe_notice`, `action_cards[]`) and optional fields (`reasoning_trace`, `analytics_payload`, `trend_payload`); 26 total fields | P1 |
| BE-QUERY-19 | Language-aware retrieval: always retrieve English chunks, translate final answer via LLM when `user_profile.language != 'en'`; supports ar, fr, zh, hi, ur; graceful fallback to English on translation failure | P1 |

**Request Schema:**
```json
{
  "question": "string",
  "query": "string (alias)",
  "top_k": 8,
  "conversation_id": "uuid | null",
  "history_turns": "int | null",
  "answer_style": "short_summary | long_summary | step_by_step",
  "source_object_key": "string | null",
  "enable_agent": false,
  "include_reasoning_trace": false,
  "web_search_mode": "off | auto | on"
}
```

### 3.3 Agent System — LangGraph Orchestration

| ID | Requirement | Priority |
|----|------------|----------|
| BE-AGENT-01 | LangGraph StateGraph with conditional routing based on intent | P0 |
| BE-AGENT-02 | Intent classification node (LLM-based): trend_analysis, comparison, aggregation, lookup, document_qa, financial_verdict, general_rag, calculator, discovery | P0 |
| BE-AGENT-03 | Retrieve node: hybrid search via `personalized_hybrid_search()` | P0 |
| BE-AGENT-04 | Counterfactual branch (CF-RAG): generate alternative questions and retrieve additional context | P1 |
| BE-AGENT-05 | Chain-of-thought (CoT) generation node | P1 |
| BE-AGENT-06 | Guardrail node: safety checks, citation enforcement | P0 |
| BE-AGENT-07 | Checkpoint store: persist agent state snapshots for auditability | P2 |
| BE-AGENT-08 | Discovery chat: open-ended conversation mode | P1 |
| BE-AGENT-09 | Agent toggle via `enable_agent` flag (default off) | P0 |

**Graph Flow:**
```
START → route_intent → [conditional]
  ├─ "discovery" → discovery_chat → guardrail → checkpoint → END
  ├─ "calculator" → retrieve → cot_generate → guardrail → checkpoint → END
  └─ "semantic"/"sql" → retrieve → counterfactual_branch → cot_generate → guardrail → checkpoint → END
```

**Agent Tools:**
- `semantic_search_tool` — hybrid search wrapper
- `calculator_tool` — safe expression evaluator (no `eval()`, only +,-,*,/,**)
- `sql_query_tool` — read-only SELECT execution (SELECT-only validation)

### 3.4 Search System

| ID | Requirement | Priority |
|----|------------|----------|
| BE-SEARCH-01 | Hybrid RRF search combining semantic (pgvector cosine distance) + keyword (tsvector) | P0 |
| BE-SEARCH-02 | Personalization: area preference boosting, property type boosting, budget filtering | P1 |
| BE-SEARCH-03 | File-scoped keyword search for uploaded CSVs | P1 |
| BE-SEARCH-04 | Slim metadata extraction for citations | P0 |
| BE-SEARCH-05 | Configurable `top_k` (1–50, default 8) | P0 |
| BE-SEARCH-06 | Knowledge-base source allowlisting via `RAG_ALLOWED_SOURCES` (`bucket:prefix` patterns); enforced in both semantic and keyword SQL CTEs; user-uploads bucket always exempt | P0 |
| BE-SEARCH-07 | Include `last_updated_at` in citation response when available from source metadata | P1 |

### 3.5 LLM Integration

| ID | Requirement | Priority |
|----|------------|----------|
| BE-LLM-01 | Unified LLM adapter supporting Ollama (OpenAI-compatible) and Anthropic Claude | P0 |
| BE-LLM-02 | Batched text embedding (configurable batch size, default 128) | P0 |
| BE-LLM-03 | Retry logic for embedding and chat (configurable max retries, default 3) | P0 |
| BE-LLM-04 | RAG context integration with markdown formatting | P0 |
| BE-LLM-05 | Chain-of-thought reasoning support | P1 |
| BE-LLM-06 | Counterfactual generation (CF-RAG) with configurable hypothesis count (default 3) | P1 |
| BE-LLM-07 | CF-RAG synthesis: merge all branches into coherent answer | P1 |
| BE-LLM-08 | PII detection (email, phone, SSN patterns) | P0 |
| BE-LLM-09 | Citation building from source metadata | P0 |
| BE-LLM-10 | Coverage assessment of answer completeness | P1 |
| BE-LLM-11 | Configurable timeouts (chat default 180s for CoT/CF-RAG, embed default 60s) | P1 |

### 3.6 Chart Generation

| ID | Requirement | Priority |
|----|------------|----------|
| BE-CHART-01 | Commercial transaction price trend endpoint with filters (property_type, option_name, place, location, months) | P0 |
| BE-CHART-02 | Recent commercial transactions endpoint with geo/property metadata | P0 |
| BE-CHART-03 | Revenue trend endpoint | P1 |
| BE-CHART-04 | Area-revenue scatter plot endpoint | P1 |
| BE-CHART-05 | Price vs size correlation endpoint | P1 |
| BE-CHART-06 | Intelligent field matching (case-insensitive, COALESCE on field variants) | P1 |
| BE-CHART-07 | Flexible date parsing (DD-MM-YYYY for `instance_date`) | P1 |
| BE-CHART-08 | Index-optimized queries with expression indexes, configurable scan limit (1M rows) | P2 |

**Endpoints:**
- `GET /api/v1/charts/commercial-transactions/price-trend`
- `GET /api/v1/charts/commercial-transactions/recent`
- `GET /api/v1/charts/revenue-trend`
- `GET /api/v1/charts/area-revenue-scatter`
- `GET /api/v1/charts/price-vs-size`

### 3.7 Chat Widget Detection

| ID | Requirement | Priority |
|----|------------|----------|
| BE-WIDGET-01 | Extract chart requests from natural language queries | P1 |
| BE-WIDGET-02 | Regex-based detection for price trends, transaction trends, property comparisons | P1 |
| BE-WIDGET-03 | Return structured widget request (kind, months, location, property_type) | P1 |

### 3.8 File Upload & Chat

| ID | Requirement | Priority |
|----|------------|----------|
| BE-FILE-01 | CSV file upload to MinIO (`user-uploads` bucket) | P1 |
| BE-FILE-02 | Async ingestion job (chunk, embed, store to PostgreSQL) | P1 |
| BE-FILE-03 | Ingestion progress tracking (`ingestion_progress` table) | P1 |
| BE-FILE-04 | File listing for authenticated users | P1 |
| BE-FILE-05 | Query scoped to uploaded file via `source_object_key` | P1 |

**Endpoints:**
- `POST /api/files/upload`
- `GET /api/files/status`
- `GET /api/files/list`

### 3.9 Conversation History & Sharing

| ID | Requirement | Priority |
|----|------------|----------|
| BE-HIST-01 | List user conversations with pagination | P0 |
| BE-HIST-02 | Retrieve messages for a conversation | P0 |
| BE-HIST-03 | Create shareable public link (UUID-based) | P1 |
| BE-HIST-04 | Public conversation view (no auth required) | P1 |
| BE-HIST-05 | Share preview (metadata without messages) | P2 |
| BE-HIST-06 | Revoke share link | P1 |

**Endpoints:**
- `GET /api/history/conversations`
- `GET /api/history/conversations/{id}/messages`
- `POST /api/history/conversations/{id}/share`
- `GET /api/history/shared/{share_id}`
- `GET /api/history/shared/{share_id}/preview`
- `DELETE /api/history/conversations/{id}/share`

### 3.10 User Profiles & Onboarding

| ID | Requirement | Priority |
|----|------------|----------|
| BE-PROF-01 | Get/update user profile | P0 |
| BE-PROF-02 | Onboarding flow (purpose, property types, budget, location, timeline, language, assistant style) | P1 |
| BE-PROF-03 | Consent management for data retention | P1 |
| BE-PROF-04 | Bulk preference setter | P1 |

**Profile Fields:** `purpose_primary`, `budget_min/max`, `property_types[]`, `location_preferences[]`, `timeline`, `language`, `assistant_style`

**Endpoints:**
- `GET /api/profile`
- `POST /api/profile/onboarding`
- `PATCH /api/profile`
- `PATCH /api/profile/consent`
- `POST /api/users/preferences`

### 3.11 User Memory & Preferences

| ID | Requirement | Priority |
|----|------------|----------|
| BE-MEM-01 | Key-value memory entries with configurable expiry (default 12 months) | P1 |
| BE-MEM-02 | Category-based organization | P1 |
| BE-MEM-03 | Max 200 keys per user (configurable) | P2 |
| BE-MEM-04 | Consent-gated access | P1 |
| BE-MEM-05 | Agentic memory profile (compressed history, risk tolerance, tracked entities) | P2 |

**Endpoints:**
- `GET /api/memory` · `POST /api/memory` · `DELETE /api/memory` · `DELETE /api/memory/{key}`
- `GET /api/memory/profile` · `PUT /api/memory/profile`

### 3.12 Bookmarks

| ID | Requirement | Priority |
|----|------------|----------|
| BE-BOOK-01 | Create bookmark with title, question, answer, metadata | P1 |
| BE-BOOK-02 | List bookmarks for authenticated user | P1 |
| BE-BOOK-03 | Delete bookmark | P1 |
| BE-BOOK-04 | Link to conversation/message (optional) | P2 |

**Endpoints:** `POST /api/bookmarks` · `GET /api/bookmarks` · `DELETE /api/bookmarks/{id}`

### 3.13 Feedback Collection

| ID | Requirement | Priority |
|----|------------|----------|
| BE-FEED-01 | Submit feedback (thumbs_up/thumbs_down + optional reason) | P1 |
| BE-FEED-02 | Configurable reason options (inaccurate, incomplete, irrelevant, harmful, other) | P2 |
| BE-FEED-03 | Admin-only feedback listing | P2 |

**Endpoints:** `POST /api/feedback` · `GET /api/feedback`

### 3.14 Data Ingestion Pipeline

| ID | Requirement | Priority |
|----|------------|----------|
| BE-INGEST-01 | CSV ingestion: streaming read with pandas (chunked, default 5000 rows) | P0 |
| BE-INGEST-02 | Text chunking (default 1200 chars, 150 overlap, 200 min) | P0 |
| BE-INGEST-03 | Batched embedding with retry and context-length fallback (recursive split) | P0 |
| BE-INGEST-04 | Row deduplication via SHA256 hash | P0 |
| BE-INGEST-05 | Chunk deduplication via composite key (bucket, object_key, row_hash, chunk_index) | P0 |
| BE-INGEST-06 | Progress tracking with configurable flush interval | P1 |
| BE-INGEST-07 | Stage-only mode (raw documents without embedding) | P2 |
| BE-INGEST-08 | Backfill embeddings for existing raw documents | P2 |
| BE-INGEST-09 | Optional column filtering (`EMBED_INCLUDE_COLUMNS`) | P2 |
| BE-INGEST-10 | Source allowlist enforcement: reject ingestion from non-allowed sources before any processing; controlled by `RAG_ALLOWED_SOURCES`; user-uploads bucket always exempt | P0 |

### 3.15 Admin API

| ID | Requirement | Priority |
|----|------------|----------|
| BE-ADMIN-01 | Backfill: scan MinIO prefix, enqueue ingestion for new/changed files | P1 |
| BE-ADMIN-02 | Ingest single object (modes: full, stage_only, stage_then_embed) | P1 |
| BE-ADMIN-03 | Cancel ingestion jobs | P2 |
| BE-ADMIN-04 | System statistics endpoint | P2 |
| BE-ADMIN-05 | Object ingestion status | P2 |
| BE-ADMIN-06 | `x-admin-token` header authentication | P0 |
| BE-ADMIN-07 | Trigger training dataset export (finetune, intent_classifier, reranker) | P1 |
| BE-ADMIN-08 | List training dataset exports with status, record counts, intent distribution | P1 |
| BE-ADMIN-09 | View training export logs | P2 |

**Endpoints:**
- `POST /api/admin/backfill` · `POST /api/admin/backfill-csv`
- `POST /api/admin/ingest-object` · `POST /api/admin/embed-object`
- `POST /api/admin/cancel-object` · `GET /api/admin/stats` · `GET /api/admin/object-status`
- `POST /api/admin/training/export` · `GET /api/admin/training/datasets` · `GET /api/admin/training/datasets/{id}/logs`

### 3.16 Offline Training Pipeline

| ID | Requirement | Priority |
|----|------------|----------|
| BE-TRAIN-01 | Consent-gated data export: only include users with `consent_anonymized_training = TRUE` | P0 |
| BE-TRAIN-02 | PII scrubbing on all exported text (emails, phones, IDs, Emirates ID) | P0 |
| BE-TRAIN-03 | Fine-tuning dataset export: OpenAI-compatible JSONL with system/user/assistant messages, intent, sources, feedback signal | P1 |
| BE-TRAIN-04 | Intent classifier dataset export: (question, intent_label) pairs from consented conversations | P1 |
| BE-TRAIN-05 | Reranker dataset export: (query, positive_doc, negative_doc) triples from feedback-annotated conversations | P1 |
| BE-TRAIN-06 | Train/val/test split (configurable, default 80/10/10) | P1 |
| BE-TRAIN-07 | Dataset tracking: status, record count, consented users, intent distribution, feedback summary per export | P1 |
| BE-TRAIN-08 | Export logging: per-step audit trail in `training_logs` table | P1 |
| BE-TRAIN-09 | Background job execution via ARQ worker | P1 |
| BE-TRAIN-10 | Optional weekly cron schedule for automated exports (`TRAINING_CRON_ENABLED`) | P2 |
| BE-TRAIN-11 | Agent state checkpoint enrichment: inject intent, context_rows, web search results into training records | P1 |
| BE-TRAIN-12 | Feedback signal integration: tag records as positive/negative/mixed based on user feedback | P1 |
| BE-TRAIN-13 | CLI script (`build_finetune_dataset.py`) with consent enforcement and `--skip-consent` dev flag | P1 |

**Database Tables:**

- `training_datasets` — export metadata (status, record_count, intent_distribution, feedback_summary)
- `training_logs` — per-export audit log

**Configuration:**

- `TRAINING_OUTPUT_DIR` (default: `data/training`)
- `TRAINING_MIN_MESSAGES` (default: 2)
- `TRAINING_TRAIN_FRAC` / `TRAINING_VAL_FRAC` (default: 0.8 / 0.1)
- `TRAINING_CRON_ENABLED` / `TRAINING_CRON_DAY_OF_WEEK` / `TRAINING_CRON_HOUR`

### 3.17 Dubai Pulse Integration

| ID | Requirement | Priority |
|----|------------|----------|
| BE-PULSE-01 | CKAN API client for Dubai Pulse datasets | P1 |
| BE-PULSE-02 | Dataset listing and detail retrieval | P1 |
| BE-PULSE-03 | Queued dataset download with progress tracking | P1 |
| BE-PULSE-04 | Resumable downloads with etag/last-modified tracking | P2 |
| BE-PULSE-05 | CSV-only format filtering | P2 |
| BE-PULSE-06 | Source link management (add, sync, run-now) | P2 |
| BE-PULSE-07 | Background source sync via cron | P2 |

**Endpoints:**
- `GET /api/dubaipulse/ckan/status` · `GET /api/dubaipulse/ckan/datasets` · `GET /api/dubaipulse/ckan/datasets/{id}`
- `POST /api/dubaipulse/download/dataset/{id}` · `POST /api/dubaipulse/download/all`
- `GET /api/dubaipulse/download/jobs/{id}` · `GET /api/dubaipulse/download/jobs/{id}/manifest`
- `GET /api/dubaipulse/sources` · `POST /api/dubaipulse/sources/sync-links` · `POST /api/dubaipulse/sources/run-now` · `POST /api/dubaipulse/sources/add`

### 3.18 Webhooks

| ID | Requirement | Priority |
|----|------------|----------|
| BE-HOOK-01 | MinIO object creation trigger (auto-ingest on upload) | P2 |
| BE-HOOK-02 | Internal market event trigger | P2 |

**Endpoints:** `POST /api/webhooks/minio` · `POST /api/webhooks/market-events`

### 3.19 Background Worker & Cron

| ID | Requirement | Priority |
|----|------------|----------|
| BE-WORK-01 | ARQ worker for async job processing (Redis-backed) | P0 |
| BE-WORK-02 | Job timeout: configurable (default 6 hours) | P1 |
| BE-WORK-03 | Daily cron: scan MinIO prefix, stage + embed new/changed files | P1 |
| BE-WORK-04 | Change detection via etag/last_modified | P1 |
| BE-WORK-05 | Daily cron job to purge expired `user_memory` entries (runs at 02:00 UTC); physically deletes rows where `expires_at < now()` | P1 |

### 3.20 Metrics Endpoints

| ID | Requirement | Priority |
|----|------------|----------|
| BE-METRIC-01 | Active projects total AED | P1 |
| BE-METRIC-02 | Top pending projects | P1 |
| BE-METRIC-03 | Top pending commercial projects | P1 |

**Endpoints:**
- `GET /api/query/metrics/active-projects-total-aed`
- `GET /api/query/metrics/top-pending-projects`
- `GET /api/query/metrics/top-pending-commercial-projects`

### 3.21 Middleware & Cross-Cutting

| ID | Requirement | Priority |
|----|------------|----------|
| BE-MW-01 | CORS (configurable origins, default "*") | P0 |
| BE-MW-02 | Rate limiting via slowapi (120 requests/minute default) | P0 |
| BE-MW-03 | Request logging (method, path, user_id, status, duration) | P1 |
| BE-MW-04 | User ID resolution from bearer token on each request | P0 |

---

## 4. Frontend Requirements

### 4.1 Authentication UI

| ID | Requirement | Priority |
|----|------------|----------|
| FE-AUTH-01 | Login form (email + password, remember-me option) | P0 |
| FE-AUTH-02 | Registration form (full name + email + password) | P0 |
| FE-AUTH-03 | Forgot password flow (email-based reset) | P1 |
| FE-AUTH-04 | Password reset form (token + new password) | P1 |
| FE-AUTH-05 | Validation (password 8+ chars, no spaces) | P0 |
| FE-AUTH-06 | Token-based session management (localStorage/sessionStorage) | P0 |
| FE-AUTH-07 | Dev mode: display reset token for testing | P2 |

### 4.2 Chat Interface

| ID | Requirement | Priority |
|----|------------|----------|
| FE-CHAT-01 | Real-time chat with AI assistant (message send/receive) | P0 |
| FE-CHAT-02 | Markdown rendering with GitHub-flavored markdown | P0 |
| FE-CHAT-03 | Code block rendering with copy/download buttons | P0 |
| FE-CHAT-04 | LaTeX/math expression rendering (KaTeX) | P1 |
| FE-CHAT-05 | Structured markdown with collapsible sections | P1 |
| FE-CHAT-06 | Suggested follow-up questions | P1 |
| FE-CHAT-07 | Citations panel with source attribution and recency badges | P0 |
| FE-CHAT-08 | Feedback system (thumbs up/down per message) | P1 |
| FE-CHAT-09 | Bookmark responses with auto-generated titles | P1 |
| FE-CHAT-10 | Agent reasoning trace display (collapsible, with intent icons) | P1 |
| FE-CHAT-11 | Action cards for proactive next steps (prefers backend `action_cards[]`, falls back to client-side generation) | P1 |
| FE-CHAT-12 | Safe notices for guardrail warnings | P1 |
| FE-CHAT-13 | Inline chart widgets within messages (line charts with modal expansion) | P1 |

### 4.3 Chat Input

| ID | Requirement | Priority |
|----|------------|----------|
| FE-INPUT-01 | Multiline textarea with send button | P0 |
| FE-INPUT-02 | Voice input via Web Speech Recognition API | P1 |
| FE-INPUT-03 | Agent mode toggle | P1 |
| FE-INPUT-04 | Web search mode controls (off/auto/on) | P1 |
| FE-INPUT-05 | Language selection | P1 |
| FE-INPUT-06 | Auto-stop voice after 2s silence | P2 |

### 4.4 Navigation & Layout

| ID | Requirement | Priority |
|----|------------|----------|
| FE-NAV-01 | Collapsible sidebar with navigation sections | P0 |
| FE-NAV-02 | View-based routing: chat, dashboard, history, bookmarks, files, settings, shared | P0 |
| FE-NAV-03 | User profile display in sidebar | P1 |
| FE-NAV-04 | URL-based shared chat routing (`/shared-chat/{shareId}`) | P1 |

### 4.5 Home View

| ID | Requirement | Priority |
|----|------------|----------|
| FE-HOME-01 | Landing page with suggestion cards (Market Trends, Investment ROI, Projects, Valuation) | P1 |
| FE-HOME-02 | Click-to-ask from suggestion cards | P1 |

### 4.6 Dashboard

| ID | Requirement | Priority |
|----|------------|----------|
| FE-DASH-01 | Stats cards (key metrics) | P1 |
| FE-DASH-02 | Bar charts (project types, statistics) | P1 |
| FE-DASH-03 | Pie charts (category distributions) | P1 |
| FE-DASH-04 | Line charts (price trends, transactions over time) | P1 |
| FE-DASH-05 | Built with Recharts library | P1 |

### 4.7 File Upload

| ID | Requirement | Priority |
|----|------------|----------|
| FE-FILE-01 | Drag-and-drop CSV file upload | P1 |
| FE-FILE-02 | File list with status badges (Ready, Processing, Failed, Queued) | P1 |
| FE-FILE-03 | Processing status polling (4-second intervals) | P1 |
| FE-FILE-04 | "Chat About File" button for file-scoped queries | P1 |
| FE-FILE-05 | File size display formatting (B, KB, MB) | P2 |

### 4.8 History

| ID | Requirement | Priority |
|----|------------|----------|
| FE-HIST-01 | Conversation history listing | P0 |
| FE-HIST-02 | Search and filter conversations | P1 |
| FE-HIST-03 | Date-based organization | P1 |
| FE-HIST-04 | Click to resume conversation | P0 |

### 4.9 Bookmarks

| ID | Requirement | Priority |
|----|------------|----------|
| FE-BOOK-01 | Saved answers listing | P1 |
| FE-BOOK-02 | Category filters | P2 |
| FE-BOOK-03 | Checklist rendering for step-based content | P2 |

### 4.10 Onboarding

| ID | Requirement | Priority |
|----|------------|----------|
| FE-ONBOARD-01 | Welcome modal with multi-step flow | P1 |
| FE-ONBOARD-02 | Steps: purpose selection → property types → preferences → save | P1 |
| FE-ONBOARD-03 | Profile preferences persistence | P1 |

### 4.10.1 Consent UI

| ID | Requirement | Priority |
|----|------------|----------|
| FE-CONSENT-01 | Consent toggle components: "Save my preferences" and "Help improve the assistant" toggles visible in both onboarding (WelcomeModal step 2) and settings (MemoryDashboard privacy controls section); backed by `consent_save_preferences` and `consent_anonymized_training` profile fields | P1 |

### 4.11 User Memory Dashboard

| ID | Requirement | Priority |
|----|------------|----------|
| FE-MEM-01 | User preference management UI (profile fields, consent toggles, agent memory) | P1 |
| FE-MEM-02 | Language preference setting | P1 |
| FE-MEM-03 | Risk tolerance configuration | P2 |
| FE-MEM-04 | Tracked entities management | P2 |

### 4.12 Sharing

| ID | Requirement | Priority |
|----|------------|----------|
| FE-SHARE-01 | Share conversation via public link (modal UI) | P1 |
| FE-SHARE-02 | Create/revoke share functionality | P1 |
| FE-SHARE-03 | Read-only shared conversation view | P1 |

### 4.13 Text-to-Speech

| ID | Requirement | Priority |
|----|------------|----------|
| FE-TTS-01 | Floating speech button on text selection | P2 |
| FE-TTS-02 | Web Speech API integration (play/stop toggle) | P2 |
| FE-TTS-03 | Auto-positioning near selected text | P2 |

### 4.14 Internationalization

| ID | Requirement | Priority |
|----|------------|----------|
| FE-I18N-01 | Multi-language support: English, Arabic, French, Chinese, Hindi, Urdu | P1 |
| FE-I18N-02 | RTL layout support for Arabic and Urdu | P1 |
| FE-I18N-03 | Language preference persisted to localStorage | P1 |
| FE-I18N-04 | Translation namespaces: auth, nav, sidebar, chat, onboarding, dashboard, history, bookmarks, common | P1 |

### 4.15 Market Alerts

| ID | Requirement | Priority |
|----|------------|----------|
| FE-ALERT-01 | Toast notification banner for market alerts | P2 |
| FE-ALERT-02 | 5-minute polling interval | P2 |

### 4.16 Animations

| ID | Requirement | Priority |
|----|------------|----------|
| FE-ANIM-01 | Motion library for UI animations and transitions | P2 |

---

## 5. Database Schema

### 5.1 PostgreSQL Tables

| Table | Purpose |
|-------|---------|
| `rag_documents` | Embedded chunks with vectors (pgvector), TSVECTOR for keyword search |
| `rag_documents_raw` | Raw documents without embeddings (staging) |
| `app_users` | User accounts (UUID, email, password_hash, is_active) |
| `app_user_sessions` | Active sessions (token_hash, expires_at, revoked_at) |
| `app_password_reset_tokens` | Password reset flow tokens |
| `chat_conversations` | Conversation threads (UUID, user_id) |
| `chat_messages` | Messages (role, content, conversation_id) |
| `app_bookmarks` | User bookmarks (title, question, answer, metadata JSONB) |
| `app_shared_conversations` | Shared conversation links (UUID share_id, is_active) |
| `user_profiles` | Onboarding & preferences (property types[], locations[], budget, style) |
| `onboarding_answers` | Individual onboarding responses |
| `user_memory` | Key-value memory entries with expiry |
| `user_memory_profiles` | Agentic long-term memory (risk score, tracked entities JSONB) |
| `user_feedback` | Ratings (thumbs_up/down, reason) |
| `ingestion_progress` | File processing status tracking |
| `agent_state_checkpoints` | LangGraph reasoning snapshots (state_data JSONB) |
| `training_datasets` | Training export metadata (status, record_count, intent_distribution, feedback_summary JSONB) |
| `training_logs` | Per-export audit trail (dataset_id, level, message) |

### 5.2 SQLite Tables (Dubai Pulse)

| Table | Purpose |
|-------|---------|
| `download_jobs` | Dataset download tracking |
| `download_sources` | Source link tracking with etag/last-modified |

### 5.3 Key Indexes

- IVFFlat vector index on `rag_documents.embedding`
- GIN index on `rag_documents.search_vector`
- Dedup composite index on (source_bucket, source_object_key, row_hash, chunk_index)
- Unique index on `app_users.email`
- Unique index on `app_user_sessions.token_hash`

---

## 6. Configuration & Environment Variables

### 6.1 Backend (.env)

| Category | Variables |
|----------|----------|
| **API** | `API_HOST`, `API_PORT` |
| **Database** | `POSTGRES_DSN`, `REDIS_URL`, `VECTOR_DIM` (768) |
| **MinIO** | `MINIO_ENDPOINT`, `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY`, `MINIO_SECURE` |
| **Embedding** | `OLLAMA_BASE_URL`, `OLLAMA_API_KEY`, `OLLAMA_EMBED_MODEL`, `EMBED_TIMEOUT_SECONDS`, `EMBED_MAX_RETRIES`, `EMBED_BATCH_SIZE` |
| **Chat LLM** | `OLLAMA_CHAT_MODEL`, `ANTHROPIC_API_KEY`, `ANTHROPIC_CHAT_MODEL`, `ANTHROPIC_MAX_TOKENS`, `CHAT_TIMEOUT_SECONDS` |
| **Web Search** | `SEARCH_API_KEY`, `SEARCH_API_BASE_URL`, `SEARCH_API_ENGINE`, `WEB_SEARCH_ATTEMPTS`, `ALLOWED_DOMAINS` |
| **RAG Allowlist** | `RAG_ALLOWED_SOURCES` (comma-separated `bucket:prefix` patterns, empty = allow all) |
| **Auth** | `AUTH_ACCESS_TOKEN_TTL_HOURS`, `AUTH_PASSWORD_PBKDF2_ITERATIONS`, `AUTH_PASSWORD_RESET_TOKEN_TTL_MINUTES` |
| **Email** | `EMAIL_ENABLED`, `EMAIL_FROM`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_USE_TLS` |
| **CORS** | `CORS_ALLOW_ORIGINS`, `CORS_ALLOW_CREDENTIALS` |
| **CSV** | `CSV_READ_CHUNK_ROWS`, `ROW_CHUNK_SIZE_CHARS`, `ROW_CHUNK_OVERLAP_CHARS`, `ROW_CHUNK_MIN_CHARS`, `EMBED_INCLUDE_COLUMNS` |
| **Admin** | `ADMIN_API_TOKEN` |
| **Cron** | `CRON_INGEST_ENABLED`, `CRON_INGEST_HOUR`, `CRON_INGEST_MINUTE`, `CRON_INGEST_BUCKET`, `CRON_INGEST_PREFIX` |
| **Agent** | `AGENT_DEFAULT_ENABLED`, `CF_RAG_HYPOTHESES_COUNT` |
| **Memory** | `MEMORY_DEFAULT_EXPIRY_MONTHS`, `MEMORY_MAX_KEYS_PER_USER`, `QUERY_HISTORY_TURNS` |
| **Training** | `TRAINING_OUTPUT_DIR`, `TRAINING_MIN_MESSAGES`, `TRAINING_TRAIN_FRAC`, `TRAINING_VAL_FRAC`, `TRAINING_CRON_ENABLED`, `TRAINING_CRON_DAY_OF_WEEK`, `TRAINING_CRON_HOUR` |

### 6.2 Frontend (.env)

| Variable | Purpose |
|----------|---------|
| `VITE_API_BASE_URL` | Backend API endpoint (default: `http://localhost:8000`) |
| `GEMINI_API_KEY` | Optional Gemini integration |

---

## 7. Non-Functional Requirements

| ID | Requirement | Priority |
|----|------------|----------|
| NFR-01 | Rate limiting: 120 requests/minute per client | P0 |
| NFR-02 | Async I/O throughout (FastAPI, asyncpg, httpx) | P0 |
| NFR-03 | Structured request logging (method, path, user_id, duration) | P1 |
| NFR-04 | Configurable CORS for cross-origin frontend access | P0 |
| NFR-05 | Background job processing with configurable timeout (default 6 hours) | P1 |
| NFR-06 | Memory-efficient CSV streaming (chunked reads) | P1 |
| NFR-07 | ACID-compliant database transactions for auth and account operations | P0 |
| NFR-08 | PII detection and safety guardrails | P0 |
| NFR-09 | RTL layout support for Arabic/Urdu | P1 |
| NFR-10 | Responsive UI with Tailwind CSS | P0 |

---

## 8. Testing Requirements

### 8.1 Backend Tests

| Test Suite | Coverage |
|------------|----------|
| `test_agent_nodes.py` | Unit tests for agentic nodes |
| `test_agent_evals.py` | Agent reasoning evaluation tests |
| `test_chat_widgets.py` | Chart request parsing |
| `test_ingest_unit.py` | Text chunking, embedding fallback |
| `test_search_compact.py` | Metadata extraction |
| `test_cot_cfrag.py` | CoT & CF-RAG logic |
| `test_ollama_retry.py` | Retry logic |
| `test_query_freshness_guard.py` | Web search guards |
| `test_google_search.py` | Web search integration |

### 8.2 Frontend Tests

- Vitest with Testing Library (React, Jest-DOM)
- JSDOM environment

---

## 9. Project File Structure

### 9.1 Backend

```
backend/
├── app/
│   ├── agent/          # LangGraph agentic RAG pipeline
│   │   ├── graph.py, nodes.py, state.py, tools.py, memory_loader.py
│   ├── admin.py, auth.py, auth_utils.py, bookmarks.py
│   ├── charts.py, chat_widgets.py, ckan.py, config.py
│   ├── db.py, downloader.py, email_service.py, feedback.py
│   ├── file_chat.py, google_search.py, history.py, ingest.py
│   ├── jobs.py, legacy_ingestion.py, main.py, memory.py
│   ├── minio_client.py, models.py, ollama.py, privacy.py
│   ├── profile.py, query.py, queue.py, schemas.py
│   ├── search.py, settings.py, training.py, webhooks.py
├── tests/
├── scripts/
├── worker.py
├── requirements.txt
├── docker-compose.yml
└── .env.example
```

### 9.2 Frontend

```
frontend/
├── src/
│   ├── components/     # All React components
│   ├── api/            # API integration (agentApi.ts)
│   ├── data/           # Mock data
│   ├── i18n/           # Translations (en, ar, fr, zh, hi, ur)
│   ├── App.tsx, main.tsx, index.css
├── public/
├── package.json
├── vite.config.ts
├── vitest.config.ts
├── tsconfig.json
└── .env.example
```

---

## 10. API Endpoint Summary

**Total: 50+ endpoints** across 12 route groups:

| Group | Count | Base Path |
|-------|-------|-----------|
| Auth | 6 | `/api/auth` |
| Query | 1 + 3 metrics | `/api/query` |
| Charts | 5 | `/api/v1/charts` |
| Files | 3 | `/api/files` |
| History | 6 | `/api/history` |
| Bookmarks | 3 | `/api/bookmarks` |
| Feedback | 2 | `/api/feedback` |
| Memory | 6 | `/api/memory` |
| Profile | 4 | `/api/profile` |
| Admin | 10 | `/api/admin` |
| Dubai Pulse | 11 | `/api/dubaipulse` |
| Webhooks | 2 | `/api/webhooks` |
| Privacy | 1 | `/api/account` |
| Users | 1 | `/api/users` |
