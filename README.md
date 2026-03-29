# Dubai Info Hub

A full-stack Dubai-focused knowledge platform that provides information about visa/residency, property, investments, flights, locations, and analytics — powered by an AI assistant with RAG (Retrieval-Augmented Generation) capabilities.

## Tech Stack

### Backend

| Technology | Purpose |
|------------|---------|
| **FastAPI** | Async Python web framework |
| **PostgreSQL** + **pgvector** | Relational database with vector similarity search |
| **asyncpg** | Async PostgreSQL driver |
| **Redis** + **arq** | Background job queue and cron scheduling |
| **Ollama** | Local LLM inference (chat + embeddings) |
| **Anthropic Claude** | Optional cloud LLM for chat (set `ANTHROPIC_API_KEY`) |
| **MinIO / S3** | Object storage for ingested documents |
| **httpx** | Async HTTP client for external API calls (DLD, web search) |
| **sentence-transformers** | Cross-encoder reranking model |

### Frontend

| Technology | Purpose |
|------------|---------|
| **React 19** | UI library |
| **Vite** | Build tool and dev server |
| **TypeScript 5** | Type safety |
| **Tailwind CSS** | Utility-first styling |
| **Axios** | HTTP client with Bearer token auth |
| **React Markdown** | Markdown rendering in chat responses |
| **Lucide React** | Icon library |
| **i18next** | Multi-language UI support |

## Features

- **AI Chat Assistant** — Intent-aware, multi-turn, multi-language (en, ar, hi, ur, fr, zh), personalized via user profile, with source citations and formal `QueryResponse` schema
- **RAG Pipeline** — CSV/document ingestion, vector embeddings (nomic-embed-text), hybrid semantic + keyword search via pgvector + RRF, coverage assessment, and safe notices for insufficient evidence
- **Cross-Encoder Reranking** — Optional cross-encoder model pre-loaded at startup re-scores retrieval results before answering (configurable via `RERANKER_ENABLED`)
- **Agentic Query Path** — LangGraph-based multi-step orchestration with tool use, reasoning traces, and persistent agent state (toggled via `AGENT_DEFAULT_ENABLED`)
- **Next-Best-Action Engine** — Rule-based action cards (visa, property, mortgage, rent, flight, location, off-plan) driven by intent, user profile, and coverage level
- **Language-Aware Translation** — Answers retrieved in English, translated via LLM when user language differs (ar, fr, zh, hi, ur)
- **DLD Live Data Sync** — Nightly cron fetches Dubai Land Department open-data across 9 endpoints (transactions, rents, projects, valuations, buildings, units, brokers, developers, lands) into the RAG pipeline
- **Dubai Pulse Downloader** — Catalog-driven dataset discovery and on-demand CSV download from Dubai Pulse, with streaming resume support and MinIO upload
- **Memory & Consent** — User memory with TTL, daily purge cron, memory dashboard for view/edit/delete
- **File Upload & Chat** — Upload documents for context-aware RAG queries
- **Voice Input** — Browser Web Speech API integration for speech-to-text chat input
- **Market Alerts** — Server-driven market alert banners in the UI
- **Analytics Dashboard** — Commercial transaction charts, price-per-sqm trend, project metrics
- **Currency Calculator** — Inline currency conversion utility
- **Authentication** — Email/password with Bearer tokens, password reset via SMTP email
- **Conversation Sharing** — Generate public share links for conversations
- **Account Deletion** — 12-step cascading deletion of all user data (GDPR compliant)
- **Offline Training Pipeline** — Consent-gated export of fine-tune, intent classifier, and reranker training datasets with PII scrubbing
- **Observability** — Per-request metrics tracking with admin reset endpoint

## Project Structure

```
web_ai_analist/
├── backend/
│   ├── app/
│   │   ├── main.py           # FastAPI entry point, router registration
│   │   ├── settings.py       # All config via .env
│   │   ├── db.py             # Schema bootstrap (tables, indexes)
│   │   ├── query.py          # Query orchestration, QueryResponse schema, action cards
│   │   ├── search.py         # Hybrid retrieval (pgvector + keyword RRF)
│   │   ├── ollama.py         # LLM/embedding client, coverage, guardrails, translation
│   │   ├── ingest.py         # CSV ingestion pipeline (stage + embed)
│   │   ├── dld_ingest.py     # DLD open-data API sync (9 endpoints)
│   │   ├── admin.py          # Admin endpoints (backfill, stats, DLD sync, cancel)
│   │   ├── auth.py           # Register, login, logout, password reset
│   │   ├── privacy.py        # 12-step cascading account deletion
│   │   ├── training.py       # Consent-aware training dataset export
│   │   ├── reranker.py       # Cross-encoder reranking
│   │   ├── forecast.py       # LSTM price forecast engine
│   │   ├── agent/            # LangGraph agentic query path
│   │   │   ├── graph.py      # State machine definition
│   │   │   ├── nodes.py      # Agent nodes (retrieve, rerank, answer, translate)
│   │   │   ├── tools.py      # Tool implementations
│   │   │   └── state.py      # Agent state schema
│   │   ├── jobs.py           # Dubai Pulse downloader + source sync
│   │   ├── history.py        # Conversation list / messages APIs
│   │   ├── bookmarks.py      # Bookmark save/list/delete
│   │   ├── memory.py         # User memory CRUD
│   │   ├── feedback.py       # Thumbs up/down feedback
│   │   ├── charts.py         # Commercial transaction chart endpoints
│   │   ├── file_chat.py      # File upload and document chat
│   │   └── observability.py  # Per-request metrics tracking
│   ├── worker.py             # ARQ worker: cron jobs (ingest, DLD, training, purge)
│   ├── scripts/              # DB bootstrap, training CLI scripts
│   ├── tests/                # Unit + eval test suites
│   ├── requirements.txt
│   └── .env
├── frontend/
│   ├── src/
│   │   ├── components/       # React components (Chatbot, Dashboard, MemoryDashboard…)
│   │   └── App.tsx           # Root component and routing
│   ├── package.json
│   └── vite.config.ts
└── README.md
```

## Prerequisites

Make sure the following services are running before starting:

| Service | Default Address |
|---------|----------------|
| **PostgreSQL** (with pgvector extension) | `localhost:5433` |
| **Redis** | `localhost:6379` |
| **MinIO** (or S3-compatible storage) | `localhost:9000` |
| **OLLAMA** | `localhost:11434` |

**Required OLLAMA models:**

```bash
ollama pull gpt-oss:20b          # Chat model
ollama pull nomic-embed-text     # Embedding model
```

## Getting Started

### 1. Clone the repository

```bash
git clone http://registry.varaisys.com/internal-projects/web_ai_analist.git
cd web_ai_analist
```

### 2. Backend Setup

```bash
cd backend

# Create and activate a virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt
```

Create a `.env` file in the `backend/` directory:

```env
# Database
DATABASE_URL=postgresql+asyncpg://postgres:root@localhost:5433/postgres

# Security
SECRET_KEY=your-secret-key

# CORS
CORS_ALLOW_ORIGINS=http://localhost:3000

# OLLAMA
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_CHAT_MODEL=gpt-oss:20b
OLLAMA_EMBED_MODEL=nomic-embed-text
OLLAMA_EMBED_DIM=768

# S3 / MinIO
S3_ENDPOINT_URL=http://127.0.0.1:9000
S3_ACCESS_KEY=minioadmin
S3_SECRET_KEY=minioadmin123
S3_BUCKET_NAME=detail-project

# Redis
REDIS_URL=redis://localhost:6379

# Source validation
TRUST_ALL_HTTPS_SOURCES=true

# Optional
# FLIGHTS_API_KEY=
# PLACES_API_KEY=
# GOOGLE_CSE_API_KEY=
# GOOGLE_CSE_ID=
```

Run database migrations and start the server:

```bash
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

### 3. Frontend Setup

```bash
cd frontend

# Install dependencies
npm install

# Start the development server
npm run dev
```

The frontend will be available at `http://localhost:3000`.

## API Overview

Interactive API docs: `http://localhost:8000/docs`

| Module | Prefix | Key Endpoints |
|--------|--------|---------------|
| **Auth** | `/api/auth` | `POST /register`, `POST /login`, `POST /logout`, `GET /me`, `POST /forgot-password`, `POST /reset-password` |
| **Query** | `/api` | `POST /query`, `GET /query/metrics/active-projects-total-aed`, `GET /query/metrics/top-pending-projects` |
| **Charts** | `/api/v1/charts` | `GET /commercial-transactions/recent`, `GET /commercial-transactions/price-trend` |
| **History** | `/api/history` | `GET /conversations`, `GET /conversations/{id}/messages`, `POST /conversations/{id}/share` |
| **Bookmarks** | `/api/bookmarks` | `POST /`, `GET /`, `DELETE /{id}` |
| **Memory** | `/api/memory` | `GET /`, `POST /`, `DELETE /{key}` |
| **Profile** | `/api/profile` | `GET /`, `PATCH /`, `PATCH /consent` |
| **Feedback** | `/api/feedback` | `POST /` (thumbs up/down per message) |
| **Privacy** | `/api/account` | `DELETE /` (12-step cascade) |
| **Admin** | `/api/admin` | `POST /backfill`, `POST /ingest-object`, `POST /embed-object`, `POST /cancel-object`, `POST /cancel-embeddings`, `GET /stats`, `GET /object-status`, `POST /dld/sync`, `POST /training/export`, `GET /observability/metrics` |
| **Dubai Pulse** | `/dubaipulse` | `POST /sources/add`, `POST /sources/sync-links`, `POST /sources/run-now`, `GET /ckan/datasets`, `POST /download/dataset/{id}` |

## Database Schema

| Table | Description |
|-------|-------------|
| `rag_documents` | Embedded chunks used for retrieval |
| `rag_documents_raw` | Staged chunks awaiting embedding |
| `ingestion_progress` | Per-object ingestion state tracking |
| `app_users` | User auth identities |
| `app_user_sessions` | Issued bearer token sessions |
| `app_password_reset_tokens` | One-time password reset tokens |
| `chat_conversations` | Conversation session metadata |
| `chat_messages` | Ordered messages per conversation |
| `app_bookmarks` | User-saved question/answer snapshots |
| `user_profiles` | Onboarding preferences and consent flags |
| `user_memory` | Persistent user preferences with TTL |
| `user_memory_profiles` | Agentic memory state snapshots |
| `user_feedback` | Thumbs up/down feedback per message |
| `agent_state_checkpoints` | LangGraph agent state for agentic path |
| `training_datasets` | Training export job tracking |
| `dubaipulse_download_sources` | Dubai Pulse source link registry |
