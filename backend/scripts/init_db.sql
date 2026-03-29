-- Optional helper SQL if you want to run schema setup manually.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS rag_documents (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    content TEXT NOT NULL,
    metadata JSONB NOT NULL,
    source_bucket TEXT,
    source_object_key TEXT,
    row_hash TEXT,
    chunk_index INT NOT NULL DEFAULT 0,
    row_number BIGINT,
    embedding VECTOR(1024) NOT NULL,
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
            'ALTER TABLE chat_messages ALTER COLUMN %I DROP NOT NULL',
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
            'ALTER TABLE app_bookmarks ALTER COLUMN %I DROP NOT NULL',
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
