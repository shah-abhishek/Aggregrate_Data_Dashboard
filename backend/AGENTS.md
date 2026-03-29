# AGENTS.md

## Scope
- These instructions apply to the backend repo rooted at `/home/abhishek/Desktop/web_ai_analist/backend`.
- Prefer changes that fit the existing FastAPI backend architecture and avoid introducing parallel patterns without a clear reason.

## Stack
- Python backend with FastAPI entrypoints under `app/`.
- Background jobs use ARQ with Redis.
- Persistence uses PostgreSQL with `pgvector`.
- Local infrastructure is managed with `docker-compose.yml`.
- Primary setup and API details live in `README.md` and `ARCHITECTURE.md`.

## Working Style
- Keep edits small, local, and easy to review.
- Preserve existing module structure unless a refactor is required by the task.
- Prefer reusing current helpers and services over adding duplicate utilities.
- Avoid changing environment variable names, API shapes, or DB behavior unless the task requires it.

## Code Guidelines
- Follow existing Python style in the touched files.
- Add type hints where the surrounding code already uses them or where they materially improve clarity.
- Keep request/response schema changes aligned with `app/schemas.py` and any affected route modules.
- Put business logic in application modules, not directly in route handlers, when the logic is non-trivial.
- Favor explicit error handling and user-visible API errors over silent fallbacks.

## Backend Conventions
- FastAPI routes are under `app/` such as `app/main.py`, `app/query.py`, `app/auth.py`, and related modules.
- Search and retrieval logic should stay consistent with existing modules like `app/search.py`, `app/google_search.py`, and agent code under `app/agent/`.
- Database-related changes should account for initialization scripts in `db/init/` and `scripts/init_local_db.py`.
- Auth changes should stay compatible with the current auth flow in `app/auth.py` and `app/auth_utils.py`.

## Tests And Verification
- Add or update focused tests under `tests/` when behavior changes.
- Prefer targeted test runs first, then broader runs if needed.
- Relevant existing suites include:
  - `tests/test_ingest_unit.py`
  - `tests/test_query_freshness_guard.py`
  - `tests/test_agent_nodes.py`
  - `tests/evals/test_agent_evals.py`

## Local Commands
- Install deps: `pip install -r requirements.txt`
- Start infra: `docker compose up -d postgres redis minio`
- Initialize DB: `python scripts/init_local_db.py`
- Run app locally: `uvicorn app.main:app --reload`
- Run tests: `pytest`

## Change Safety
- Do not remove or rewrite unrelated user changes.
- For config-dependent features, prefer reading from existing settings/config modules before adding new configuration paths.
- If a change affects external integrations, document required env vars or operational steps in `README.md` when appropriate.

## When Updating Docs
- Keep `README.md` high signal and task-oriented.
- Put deeper implementation details in existing design docs instead of bloating the README.
