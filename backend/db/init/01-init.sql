-- Runs on first Postgres container initialization only.
-- Enables required extensions in the `rag` database.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
