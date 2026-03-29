import os

import asyncpg
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from app.settings import settings


CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS rag_documents (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    content TEXT NOT NULL,
    metadata JSONB NOT NULL,
    source_bucket TEXT,
    source_object_key TEXT,
    row_hash TEXT,
    chunk_index INT NOT NULL DEFAULT 0,
    row_number BIGINT,
    embedding VECTOR(%d) NOT NULL,
    search_vector TSVECTOR GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS rag_documents_raw (
    id BIGSERIAL PRIMARY KEY,
    content TEXT NOT NULL,
    metadata JSONB NOT NULL,
    source_bucket TEXT,
    source_object_key TEXT,
    row_hash TEXT,
    chunk_index INT NOT NULL DEFAULT 0,
    row_number BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE rag_documents ADD COLUMN IF NOT EXISTS source_bucket TEXT;
ALTER TABLE rag_documents ADD COLUMN IF NOT EXISTS source_object_key TEXT;
ALTER TABLE rag_documents ADD COLUMN IF NOT EXISTS row_hash TEXT;
ALTER TABLE rag_documents ADD COLUMN IF NOT EXISTS chunk_index INT NOT NULL DEFAULT 0;
ALTER TABLE rag_documents ADD COLUMN IF NOT EXISTS row_number BIGINT;
ALTER TABLE rag_documents ADD COLUMN IF NOT EXISTS metadata JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE rag_documents ADD COLUMN IF NOT EXISTS search_vector TSVECTOR GENERATED ALWAYS AS (to_tsvector('english', content)) STORED;

ALTER TABLE rag_documents_raw ADD COLUMN IF NOT EXISTS source_bucket TEXT;
ALTER TABLE rag_documents_raw ADD COLUMN IF NOT EXISTS source_object_key TEXT;
ALTER TABLE rag_documents_raw ADD COLUMN IF NOT EXISTS row_hash TEXT;
ALTER TABLE rag_documents_raw ADD COLUMN IF NOT EXISTS chunk_index INT NOT NULL DEFAULT 0;
ALTER TABLE rag_documents_raw ADD COLUMN IF NOT EXISTS row_number BIGINT;
ALTER TABLE rag_documents_raw ADD COLUMN IF NOT EXISTS metadata JSONB NOT NULL DEFAULT '{}'::jsonb;

CREATE INDEX IF NOT EXISTS rag_documents_embedding_ivfflat_idx
ON rag_documents USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100);

CREATE INDEX IF NOT EXISTS rag_documents_search_vector_gin_idx
ON rag_documents USING gin (search_vector);

CREATE INDEX IF NOT EXISTS rag_documents_source_row_lookup_idx
ON rag_documents (source_bucket, source_object_key, row_hash, chunk_index);
CREATE INDEX IF NOT EXISTS rag_documents_source_row_number_idx
ON rag_documents (source_bucket, source_object_key, row_number);

CREATE INDEX IF NOT EXISTS rag_documents_raw_source_row_lookup_idx
ON rag_documents_raw (source_bucket, source_object_key, row_hash, chunk_index);
CREATE INDEX IF NOT EXISTS rag_documents_raw_source_row_number_idx
ON rag_documents_raw (source_bucket, source_object_key, row_number);
CREATE INDEX IF NOT EXISTS rag_documents_raw_source_id_idx
ON rag_documents_raw (source_bucket, source_object_key, id);
CREATE INDEX IF NOT EXISTS rag_documents_raw_source_object_key_idx
ON rag_documents_raw (source_object_key);
CREATE INDEX IF NOT EXISTS rag_documents_raw_project_status_expr_idx
ON rag_documents_raw (
    lower(
        btrim(
            COALESCE(
                metadata->>'project_status',
                metadata->>'PROJECT_STATUS',
                metadata->>'project status',
                metadata->>'status',
                metadata->>'STATUS',
                ''
            )
        )
    )
);
CREATE INDEX IF NOT EXISTS rag_documents_raw_project_type_expr_idx
ON rag_documents_raw (
    lower(
        btrim(
            COALESCE(
                metadata->>'prj_type_en',
                metadata->>'PRJ_TYPE_EN',
                metadata->>'project_type_en',
                metadata->>'PROJECT_TYPE_EN',
                metadata->>'project_type',
                metadata->>'PROJECT_TYPE',
                metadata->>'project_classification_en',
                ''
            )
        )
    )
);
CREATE OR REPLACE FUNCTION immutable_to_date_ddmmyyyy(value TEXT)
RETURNS DATE
LANGUAGE SQL
IMMUTABLE
AS $$
    SELECT to_date(value, 'DD-MM-YYYY')
$$;
CREATE INDEX IF NOT EXISTS rag_documents_raw_tx_instance_date_expr_idx
ON rag_documents_raw (
    (
        CASE
            WHEN COALESCE(metadata->>'instance_date', '') ~ '^[0-9]{2}-[0-9]{2}-[0-9]{4}$'
            THEN immutable_to_date_ddmmyyyy(metadata->>'instance_date')
            ELSE NULL::date
        END
    )
)
WHERE source_object_key LIKE 'Transactions%%'
   OR source_object_key LIKE '%%/Transactions%%';
CREATE INDEX IF NOT EXISTS rag_documents_raw_tx_area_name_en_expr_idx
ON rag_documents_raw ((metadata->>'area_name_en'))
WHERE source_object_key LIKE 'Transactions%%'
   OR source_object_key LIKE '%%/Transactions%%';
CREATE INDEX IF NOT EXISTS rag_documents_raw_tx_property_type_en_expr_idx
ON rag_documents_raw ((metadata->>'property_type_en'))
WHERE source_object_key LIKE 'Transactions%%'
   OR source_object_key LIKE '%%/Transactions%%';

DROP INDEX IF EXISTS rag_documents_source_row_dedupe_idx;
CREATE UNIQUE INDEX IF NOT EXISTS rag_documents_source_row_chunk_dedupe_idx
ON rag_documents (source_bucket, source_object_key, row_hash, chunk_index)
WHERE source_bucket IS NOT NULL
  AND source_object_key IS NOT NULL
  AND row_hash IS NOT NULL
  AND chunk_index IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS rag_documents_raw_source_row_chunk_dedupe_idx
ON rag_documents_raw (source_bucket, source_object_key, row_hash, chunk_index)
WHERE source_bucket IS NOT NULL
  AND source_object_key IS NOT NULL
  AND row_hash IS NOT NULL
  AND chunk_index IS NOT NULL;

CREATE TABLE IF NOT EXISTS app_users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email TEXT NOT NULL,
    full_name TEXT,
    password_hash TEXT NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS app_users_email_unique_idx
ON app_users (lower(email));

CREATE TABLE IF NOT EXISTS app_user_sessions (
    id BIGSERIAL PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS app_user_sessions_token_hash_unique_idx
ON app_user_sessions (token_hash);

CREATE INDEX IF NOT EXISTS app_user_sessions_user_idx
ON app_user_sessions (user_id, expires_at DESC);

CREATE TABLE IF NOT EXISTS app_password_reset_tokens (
    id BIGSERIAL PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    used_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS app_password_reset_tokens_token_hash_unique_idx
ON app_password_reset_tokens (token_hash);

CREATE INDEX IF NOT EXISTS app_password_reset_tokens_user_idx
ON app_password_reset_tokens (user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS chat_conversations (
    id UUID PRIMARY KEY,
    user_id UUID REFERENCES app_users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE chat_conversations
ADD COLUMN IF NOT EXISTS user_id UUID REFERENCES app_users(id) ON DELETE SET NULL;
ALTER TABLE chat_conversations ADD COLUMN IF NOT EXISTS title TEXT;

CREATE TABLE IF NOT EXISTS chat_messages (
    id BIGSERIAL PRIMARY KEY,
    conversation_id UUID NOT NULL REFERENCES chat_conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS conversation_id UUID;
ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS role TEXT;
ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS content TEXT;
ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now();

DO $$
DECLARE col RECORD;
BEGIN
    FOR col IN
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'chat_messages'
          AND is_nullable = 'NO'
          AND column_name NOT IN ('id', 'conversation_id', 'role', 'content', 'created_at')
    LOOP
        EXECUTE format(
            'ALTER TABLE chat_messages ALTER COLUMN %%I DROP NOT NULL',
            col.column_name
        );
    END LOOP;
END $$;

CREATE INDEX IF NOT EXISTS chat_messages_conversation_idx
ON chat_messages (conversation_id, created_at ASC);

CREATE INDEX IF NOT EXISTS chat_conversations_user_idx
ON chat_conversations (user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS app_bookmarks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    question TEXT,
    answer TEXT,
    conversation_id UUID REFERENCES chat_conversations(id) ON DELETE SET NULL,
    message_id BIGINT REFERENCES chat_messages(id) ON DELETE SET NULL,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE app_bookmarks ADD COLUMN IF NOT EXISTS user_id UUID;
ALTER TABLE app_bookmarks ADD COLUMN IF NOT EXISTS title TEXT;
ALTER TABLE app_bookmarks ADD COLUMN IF NOT EXISTS question TEXT;
ALTER TABLE app_bookmarks ADD COLUMN IF NOT EXISTS answer TEXT;
ALTER TABLE app_bookmarks ADD COLUMN IF NOT EXISTS conversation_id UUID;
ALTER TABLE app_bookmarks ADD COLUMN IF NOT EXISTS message_id BIGINT;
ALTER TABLE app_bookmarks ADD COLUMN IF NOT EXISTS metadata JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE app_bookmarks ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now();

DO $$
DECLARE col RECORD;
BEGIN
    FOR col IN
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'app_bookmarks'
          AND is_nullable = 'NO'
          AND column_name NOT IN (
              'id', 'user_id', 'title', 'question', 'answer',
              'conversation_id', 'message_id', 'metadata', 'created_at'
          )
    LOOP
        EXECUTE format(
            'ALTER TABLE app_bookmarks ALTER COLUMN %%I DROP NOT NULL',
            col.column_name
        );
    END LOOP;
END $$;

CREATE INDEX IF NOT EXISTS app_bookmarks_user_idx
ON app_bookmarks (user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS app_shared_conversations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id UUID NOT NULL REFERENCES chat_conversations(id) ON DELETE CASCADE,
    owner_user_id UUID NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (conversation_id)
);

ALTER TABLE app_shared_conversations ADD COLUMN IF NOT EXISTS conversation_id UUID;
ALTER TABLE app_shared_conversations ADD COLUMN IF NOT EXISTS owner_user_id UUID;
ALTER TABLE app_shared_conversations ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE app_shared_conversations ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now();
ALTER TABLE app_shared_conversations ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();

CREATE UNIQUE INDEX IF NOT EXISTS app_shared_conversations_conversation_unique_idx
ON app_shared_conversations (conversation_id);

CREATE INDEX IF NOT EXISTS app_shared_conversations_owner_idx
ON app_shared_conversations (owner_user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS dubaipulse_download_sources (
    id BIGSERIAL PRIMARY KEY,
    source_url TEXT NOT NULL UNIQUE,
    source_name TEXT,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    minio_object_key TEXT,
    remote_etag TEXT,
    remote_last_modified TEXT,
    remote_content_length BIGINT,
    last_signature TEXT,
    last_status TEXT,
    last_error TEXT,
    last_checked_at TIMESTAMPTZ,
    last_downloaded_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS dubaipulse_download_sources_active_idx
ON dubaipulse_download_sources (is_active, updated_at DESC);

CREATE TABLE IF NOT EXISTS ingestion_progress (
    source_bucket TEXT NOT NULL,
    source_object_key TEXT NOT NULL,
    status TEXT NOT NULL,
    source_etag TEXT,
    source_last_modified TIMESTAMPTZ,
    last_processed_row BIGINT NOT NULL DEFAULT 0,
    rows_total_estimate BIGINT,
    error TEXT,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (source_bucket, source_object_key)
);

ALTER TABLE ingestion_progress ADD COLUMN IF NOT EXISTS source_etag TEXT;
ALTER TABLE ingestion_progress ADD COLUMN IF NOT EXISTS source_last_modified TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS ingestion_progress_status_idx
ON ingestion_progress (status, updated_at DESC);

-- ===== Profile & Onboarding =====

CREATE TABLE IF NOT EXISTS user_profiles (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL UNIQUE REFERENCES app_users(id) ON DELETE CASCADE,
    purpose_primary TEXT,
    budget_min NUMERIC,
    budget_max NUMERIC,
    property_types TEXT[] NOT NULL DEFAULT '{}',
    location_preferences TEXT[] NOT NULL DEFAULT '{}',
    timeline TEXT,
    language TEXT NOT NULL DEFAULT 'en',
    assistant_style TEXT NOT NULL DEFAULT 'short_summary',
    goal_track TEXT,
    consent_save_preferences BOOLEAN NOT NULL DEFAULT FALSE,
    consent_anonymized_training BOOLEAN NOT NULL DEFAULT FALSE,
    consented_at TIMESTAMPTZ,
    onboarding_completed BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS user_profiles_user_id_unique_idx
ON user_profiles (user_id);

CREATE TABLE IF NOT EXISTS onboarding_answers (
    id BIGSERIAL PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    question_key TEXT NOT NULL,
    answer_value TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS onboarding_answers_user_key_unique_idx
ON onboarding_answers (user_id, question_key);

CREATE INDEX IF NOT EXISTS onboarding_answers_user_idx
ON onboarding_answers (user_id);

-- ===== User Memory =====

CREATE TABLE IF NOT EXISTS user_memory (
    id BIGSERIAL PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'general',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ
);

CREATE UNIQUE INDEX IF NOT EXISTS user_memory_user_key_unique_idx
ON user_memory (user_id, key);

CREATE INDEX IF NOT EXISTS user_memory_user_category_idx
ON user_memory (user_id, category, updated_at DESC);

CREATE INDEX IF NOT EXISTS user_memory_expires_idx
ON user_memory (expires_at)
WHERE expires_at IS NOT NULL;

-- ===== User Feedback =====

CREATE TABLE IF NOT EXISTS user_feedback (
    id BIGSERIAL PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    message_id BIGINT REFERENCES chat_messages(id) ON DELETE SET NULL,
    conversation_id UUID REFERENCES chat_conversations(id) ON DELETE SET NULL,
    rating TEXT NOT NULL CHECK (rating IN ('thumbs_up', 'thumbs_down')),
    reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS user_feedback_user_message_unique_idx
ON user_feedback (user_id, message_id)
WHERE message_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS user_feedback_user_idx
ON user_feedback (user_id, created_at DESC);

CREATE INDEX IF NOT EXISTS user_feedback_message_idx
ON user_feedback (message_id)
WHERE message_id IS NOT NULL;

-- ===== User Memory Profiles (Agentic Long-Term Memory) =====

CREATE TABLE IF NOT EXISTS user_memory_profiles (
    id                   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id              UUID NOT NULL UNIQUE REFERENCES app_users(id) ON DELETE CASCADE,
    compressed_history   TEXT,
    risk_tolerance_score FLOAT NOT NULL DEFAULT 0.5,
    tracked_entities     JSONB NOT NULL DEFAULT '[]'::jsonb,
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS user_memory_profiles_user_id_idx
    ON user_memory_profiles (user_id);

-- ===== Agent State Checkpoints (LangGraph Auditing & Recovery) =====

CREATE TABLE IF NOT EXISTS agent_state_checkpoints (
    id              BIGSERIAL PRIMARY KEY,
    thread_id       UUID NOT NULL,
    conversation_id UUID REFERENCES chat_conversations(id) ON DELETE SET NULL,
    state_data      JSONB NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS agent_state_checkpoints_thread_idx
    ON agent_state_checkpoints (thread_id, created_at DESC);

CREATE INDEX IF NOT EXISTS agent_state_checkpoints_conv_idx
    ON agent_state_checkpoints (conversation_id, created_at DESC)
    WHERE conversation_id IS NOT NULL;

-- ===== Offline Training Pipeline =====

CREATE TABLE IF NOT EXISTS training_datasets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'running', 'completed', 'failed')),
    dataset_type TEXT NOT NULL DEFAULT 'finetune'
        CHECK (dataset_type IN ('finetune', 'intent_classifier', 'reranker')),
    record_count INT NOT NULL DEFAULT 0,
    consented_users INT NOT NULL DEFAULT 0,
    intent_distribution JSONB NOT NULL DEFAULT '{}'::jsonb,
    feedback_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
    config JSONB NOT NULL DEFAULT '{}'::jsonb,
    output_path TEXT,
    error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS training_datasets_status_idx
    ON training_datasets (status, created_at DESC);

CREATE TABLE IF NOT EXISTS training_logs (
    id BIGSERIAL PRIMARY KEY,
    dataset_id UUID NOT NULL REFERENCES training_datasets(id) ON DELETE CASCADE,
    level TEXT NOT NULL DEFAULT 'info',
    message TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS training_logs_dataset_idx
    ON training_logs (dataset_id, created_at ASC);
"""


async def _ensure_required_extensions(conn: asyncpg.Connection) -> None:
    required = ("vector", "pgcrypto")
    missing: list[str] = []

    for ext in required:
        exists = await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = $1)",
            ext,
        )
        if exists:
            continue
        try:
            await conn.execute(f"CREATE EXTENSION IF NOT EXISTS {ext};")
        except asyncpg.InsufficientPrivilegeError:
            missing.append(ext)

    if missing:
        names = ", ".join(sorted(missing))
        raise RuntimeError(
            "Missing required PostgreSQL extension(s): "
            f"{names}. Current DB user cannot create extensions. "
            "Install them once as a superuser, then restart the API/worker."
        )


async def ensure_db_schema() -> None:
    import asyncio

    max_attempts = 3
    for attempt in range(1, max_attempts + 1):
        conn = await asyncpg.connect(settings.postgres_dsn, timeout=30)
        try:
            await _ensure_required_extensions(conn)

            # Skip full DDL if core tables already exist (fast path)
            tables_exist = await conn.fetchval(
                "SELECT COUNT(*) FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name IN ("
                "'rag_documents','rag_documents_raw','app_users','chat_conversations',"
                "'chat_messages','user_profiles','user_memory','user_feedback',"
                "'training_datasets')"
            )
            if tables_exist >= 9:
                print(">>> ensure_db_schema: all core tables exist, skipping DDL", flush=True)
                return

            # Terminate sessions that may block DDL
            await conn.execute(
                "SELECT pg_terminate_backend(pid) "
                "FROM pg_stat_activity "
                "WHERE pid != pg_backend_pid() "
                "  AND datname = current_database() "
                "  AND (state = 'idle in transaction' "
                "       OR (state = 'idle' AND state_change < now() - interval '10 seconds'))"
            )
            await conn.execute("SET lock_timeout = '30s'")
            await conn.execute(CREATE_TABLE_SQL % settings.vector_dim)
            return  # success
        except asyncpg.exceptions.LockNotAvailableError:
            if attempt < max_attempts:
                print(
                    f">>> ensure_db_schema: lock timeout (attempt {attempt}/{max_attempts}), retrying...",
                    flush=True,
                )
                await asyncio.sleep(5 * attempt)
            else:
                raise
        finally:
            await conn.close()


async def create_db_pool() -> asyncpg.Pool:
    return await asyncpg.create_pool(settings.postgres_dsn, min_size=1, max_size=10)


# Separate SQLite/SQLAlchemy storage for Dubai Pulse download jobs.
_jobs_engine = create_engine(
    os.getenv("DATABASE_URL", "sqlite:///./jobs.db"),
    connect_args={"check_same_thread": False},
)
JobsSessionLocal = sessionmaker(bind=_jobs_engine, autocommit=False, autoflush=False, class_=Session)


def init_jobs_db() -> None:
    from app.models import Base

    Base.metadata.create_all(bind=_jobs_engine)
    with _jobs_engine.begin() as conn:
        columns = {col["name"] for col in inspect(conn).get_columns("download_jobs")}
        if "overwrite" not in columns:
            conn.execute(text("ALTER TABLE download_jobs ADD COLUMN overwrite BOOLEAN NOT NULL DEFAULT 0"))
        if "only_formats_json" not in columns:
            conn.execute(
                text("ALTER TABLE download_jobs ADD COLUMN only_formats_json TEXT NOT NULL DEFAULT '[\"csv\"]'")
            )
