from dataclasses import dataclass
import os
from pathlib import Path


def _load_env_file() -> None:
    env_path = Path('.env')
    if not env_path.exists():
        return

    for raw_line in env_path.read_text(encoding='utf-8').splitlines():
        line = raw_line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue

        key, value = line.split('=', 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ[key] = value


_load_env_file()


def _as_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _as_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _as_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _as_csv(name: str, default: str) -> tuple[str, ...]:
    raw = os.getenv(name, default)
    parts = [item.strip() for item in raw.split(",")]
    return tuple(item for item in parts if item)


@dataclass(frozen=True)
class Settings:
    api_host: str = os.getenv('API_HOST', '0.0.0.0')
    api_port: int = _as_int('API_PORT', 8000)

    redis_url: str = os.getenv('REDIS_URL', '')

    postgres_dsn: str = os.getenv('POSTGRES_DSN', '')

    minio_endpoint: str = os.getenv('MINIO_ENDPOINT', '')
    minio_access_key: str = os.getenv('MINIO_ACCESS_KEY', 'minioadmin')
    minio_secret_key: str = os.getenv('MINIO_SECRET_KEY', 'minioadmin')
    minio_secure: bool = os.getenv('MINIO_SECURE', 'false').lower() == 'true'

    ollama_base_url: str = os.getenv('OLLAMA_BASE_URL', '')
    ollama_api_key: str = os.getenv('OLLAMA_API_KEY', 'ollama')
    ollama_chat_model: str = os.getenv('OLLAMA_CHAT_MODEL', 'gpt-oss:20b')
    ollama_embed_model: str = os.getenv('OLLAMA_EMBED_MODEL', 'nomic-embed-text')
    embed_timeout_seconds: float = _as_float('EMBED_TIMEOUT_SECONDS', 60.0)
    embed_max_retries: int = _as_int('EMBED_MAX_RETRIES', 3)
    embed_batch_size: int = _as_int('EMBED_BATCH_SIZE', 128)

    # Anthropic — set ANTHROPIC_API_KEY to use Claude instead of Ollama for chat
    anthropic_api_key: str = os.getenv('ANTHROPIC_API_KEY', '')
    anthropic_chat_model: str = os.getenv('ANTHROPIC_CHAT_MODEL', 'claude-3-5-sonnet-20241022')
    anthropic_max_tokens: int = _as_int('ANTHROPIC_MAX_TOKENS', 8192)
    search_api_key: str = os.getenv(
        'SERPAPI_API_KEY',
        os.getenv(
            'SERP_API_KEY',
            os.getenv('SEARCH_API_KEY', os.getenv('GOOGLE_CSE_API_KEY', '')),
        ),
    )
    search_api_base_url: str = os.getenv(
        'SEARCH_API_BASE_URL',
        'https://www.searchapi.io/api/v1/search',
    )
    search_api_engine: str = os.getenv('SEARCH_API_ENGINE', 'google')
    search_api_timeout_seconds: float = _as_float(
        'SEARCH_API_TIMEOUT_SECONDS',
        _as_float('GOOGLE_CSE_TIMEOUT_SECONDS', 15.0),
    )
    web_search_attempts: int = _as_int(
        'WEB_SEARCH_ATTEMPTS',
        _as_int('SEARCH_API_ATTEMPTS', 5),
    )
    query_history_turns: int = _as_int('QUERY_HISTORY_TURNS', 4)
    worker_job_timeout_seconds: int = _as_int('WORKER_JOB_TIMEOUT_SECONDS', 21600)
    # Per-function job timeouts (override the global timeout above)
    worker_stage_timeout_seconds: int = _as_int('WORKER_STAGE_TIMEOUT_SECONDS', 1800)   # 30 min for CSV staging
    worker_embed_timeout_seconds: int = _as_int('WORKER_EMBED_TIMEOUT_SECONDS', 3600)   # 1 hour for embedding
    worker_dld_sync_timeout_seconds: int = _as_int('WORKER_DLD_SYNC_TIMEOUT_SECONDS', 600)  # 10 min for DLD fetch

    vector_dim: int = _as_int('VECTOR_DIM', 768)
    csv_read_chunk_rows: int = _as_int('CSV_READ_CHUNK_ROWS', 5000)
    csv_encoding: str = os.getenv('CSV_ENCODING', 'utf-8')
    csv_encoding_errors: str = os.getenv('CSV_ENCODING_ERRORS', 'replace')
    row_chunk_size_chars: int = _as_int('ROW_CHUNK_SIZE_CHARS', 1200)
    row_chunk_overlap_chars: int = _as_int('ROW_CHUNK_OVERLAP_CHARS', 150)
    row_chunk_min_chars: int = _as_int('ROW_CHUNK_MIN_CHARS', 200)
    embed_include_columns: tuple[str, ...] = _as_csv('EMBED_INCLUDE_COLUMNS', '')
    ingest_progress_flush_every_rows: int = _as_int('INGEST_PROGRESS_FLUSH_EVERY_ROWS', 1000)

    auth_access_token_ttl_hours: int = _as_int('AUTH_ACCESS_TOKEN_TTL_HOURS', 24)
    auth_password_pbkdf2_iterations: int = _as_int('AUTH_PASSWORD_PBKDF2_ITERATIONS', 310000)
    auth_password_reset_token_ttl_minutes: int = _as_int('AUTH_PASSWORD_RESET_TOKEN_TTL_MINUTES', 30)
    auth_return_reset_token: bool = _as_bool('AUTH_RETURN_RESET_TOKEN', True)
    frontend_reset_password_url: str = os.getenv('FRONTEND_RESET_PASSWORD_URL', '')
    frontend_share_base_url: str = os.getenv('FRONTEND_SHARE_BASE_URL', '')
    email_enabled: bool = _as_bool('EMAIL_ENABLED', False)
    email_from: str = os.getenv('EMAIL_FROM', 'no-reply@example.com')
    smtp_host: str = os.getenv('SMTP_HOST', '')
    smtp_port: int = _as_int('SMTP_PORT', 587)
    smtp_username: str = os.getenv('SMTP_USERNAME', '')
    smtp_password: str = os.getenv('SMTP_PASSWORD', '')
    smtp_use_tls: bool = _as_bool('SMTP_USE_TLS', True)
    cors_allow_origins: tuple[str, ...] = _as_csv('CORS_ALLOW_ORIGINS', '*')
    cors_allow_credentials: bool = _as_bool('CORS_ALLOW_CREDENTIALS', False)

    cron_ingest_enabled: bool = _as_bool('CRON_INGEST_ENABLED', False)
    cron_ingest_hour: int = _as_int('CRON_INGEST_HOUR', 21)
    cron_ingest_minute: int = _as_int('CRON_INGEST_MINUTE', 0)
    cron_ingest_bucket: str = os.getenv('CRON_INGEST_BUCKET', 'real-estate')
    cron_ingest_prefix: str = os.getenv(
        'CRON_INGEST_PREFIX',
        'raw-docs/www.dubaipulse.gov.ae/2026-02-19/dubai-realstate-data',
    )
    cron_ingest_recursive: bool = _as_bool('CRON_INGEST_RECURSIVE', True)
    cron_ingest_suffix: str = os.getenv('CRON_INGEST_SUFFIX', '.csv')

    admin_api_token: str = os.getenv('ADMIN_API_TOKEN', '')

    # Profile & personalization
    profile_default_language: str = os.getenv('PROFILE_DEFAULT_LANGUAGE', 'en')
    profile_default_assistant_style: str = os.getenv('PROFILE_DEFAULT_ASSISTANT_STYLE', 'short_summary')

    # Memory service
    memory_default_expiry_months: int = _as_int('MEMORY_DEFAULT_EXPIRY_MONTHS', 12)
    memory_max_keys_per_user: int = _as_int('MEMORY_MAX_KEYS_PER_USER', 200)

    # Feedback
    feedback_reasons_allowed: tuple[str, ...] = _as_csv('FEEDBACK_REASONS_ALLOWED', 'inaccurate,incomplete,irrelevant,harmful,other')

    # Privacy
    data_retention_months: int = _as_int('DATA_RETENTION_MONTHS', 24)

    # Allowlist for web search domains (empty = allow all)
    allowed_domains: tuple[str, ...] = _as_csv('ALLOWED_DOMAINS', '')

    # Allowlist for knowledge-base sources (empty = allow all).
    # Comma-separated "bucket:prefix" patterns, e.g.
    #   "real-estate:raw-docs/www.dubaipulse.gov.ae,real-estate:raw-docs/dld.gov.ae"
    # A document matches if its source_bucket:source_object_key starts with any
    # listed pattern.  User-uploaded files ("user-uploads" bucket) are always
    # allowed regardless of this setting.
    rag_allowed_sources: tuple[str, ...] = _as_csv('RAG_ALLOWED_SOURCES', '')

    # Guardrails
    guardrail_citation_required: bool = _as_bool('GUARDRAIL_CITATION_REQUIRED', True)

    # Offline training pipeline
    training_output_dir: str = os.getenv('TRAINING_OUTPUT_DIR', 'data/training')
    training_min_messages: int = _as_int('TRAINING_MIN_MESSAGES', 2)
    training_train_frac: float = _as_float('TRAINING_TRAIN_FRAC', 0.8)
    training_val_frac: float = _as_float('TRAINING_VAL_FRAC', 0.1)
    training_cron_enabled: bool = _as_bool('TRAINING_CRON_ENABLED', False)
    training_cron_day_of_week: int = _as_int('TRAINING_CRON_DAY_OF_WEEK', 0)  # Monday
    training_cron_hour: int = _as_int('TRAINING_CRON_HOUR', 3)

    # Agentic RAG — LangGraph orchestration
    agent_default_enabled: bool = _as_bool('AGENT_DEFAULT_ENABLED', False)
    cf_rag_hypotheses_count: int = _as_int('CF_RAG_HYPOTHESES_COUNT', 3)
    # Allow longer timeouts for multi-step CoT & CF-RAG LLM calls (default 180 s)
    chat_timeout_seconds: float = _as_float('CHAT_TIMEOUT_SECONDS', 180.0)

    # ── BE-RAG-01: Cross-encoder reranker ──────────────────────────────
    reranker_enabled: bool = _as_bool('RERANKER_ENABLED', False)
    reranker_model: str = os.getenv('RERANKER_MODEL', 'cross-encoder/ms-marco-MiniLM-L-6-v2')
    reranker_top_k: int = _as_int('RERANKER_TOP_K', 8)
    reranker_candidate_multiplier: int = _as_int('RERANKER_CANDIDATE_MULTIPLIER', 5)

    # ── BE-RAG-02: Query rewriting ─────────────────────────────────────
    query_rewriter_enabled: bool = _as_bool('QUERY_REWRITER_ENABLED', False)

    # ── BE-OBS-01: Observability ───────────────────────────────────────
    observability_enabled: bool = _as_bool('OBSERVABILITY_ENABLED', True)
    observability_max_events: int = _as_int('OBSERVABILITY_MAX_EVENTS', 10000)

    # ── DLD Open-Data API ───────────────────────────────────────────────
    dld_cron_enabled: bool = _as_bool('DLD_CRON_ENABLED', False)
    dld_cron_hour: int = _as_int('DLD_CRON_HOUR', 22)
    dld_cron_minute: int = _as_int('DLD_CRON_MINUTE', 30)
    # HTTP timeout (shared across all DLD endpoints)
    dld_request_timeout_seconds: float = _as_float('DLD_REQUEST_TIMEOUT_SECONDS', 120.0)
    # Per-endpoint URLs (add more here as new endpoints are registered)
    dld_transactions_url: str = os.getenv(
        'DLD_TRANSACTIONS_URL',
        'https://gateway.dubailand.gov.ae/open-data/transactions',
    )
    dld_rents_url: str = os.getenv(
        'DLD_RENTS_URL',
        'https://gateway.dubailand.gov.ae/open-data/rents',
    )
    dld_projects_url: str = os.getenv(
        'DLD_PROJECTS_URL',
        'https://gateway.dubailand.gov.ae/open-data/projects',
    )
    dld_valuations_url: str = os.getenv(
        'DLD_VALUATIONS_URL',
        'https://gateway.dubailand.gov.ae/open-data/valuations',
    )
    dld_buildings_url: str = os.getenv(
        'DLD_BUILDINGS_URL',
        'https://gateway.dubailand.gov.ae/open-data/buildings',
    )
    dld_units_url: str = os.getenv(
        'DLD_UNITS_URL',
        'https://gateway.dubailand.gov.ae/open-data/units',
    )
    dld_brokers_url: str = os.getenv(
        'DLD_BROKERS_URL',
        'https://gateway.dubailand.gov.ae/open-data/brokers',
    )
    dld_developers_url: str = os.getenv(
        'DLD_DEVELOPERS_URL',
        'https://gateway.dubailand.gov.ae/open-data/developers',
    )
    dld_lands_url: str = os.getenv(
        'DLD_LANDS_URL',
        'https://gateway.dubailand.gov.ae/open-data/lands',
    )

    # ── BE-AI-01: LSTM Forecast Engine ─────────────────────────────────
    forecast_enabled: bool = _as_bool('FORECAST_ENABLED', False)
    forecast_lookback: int = _as_int('FORECAST_LOOKBACK', 6)
    forecast_epochs: int = _as_int('FORECAST_EPOCHS', 200)
    forecast_lr: float = _as_float('FORECAST_LR', 0.001)
    forecast_hidden_size: int = _as_int('FORECAST_HIDDEN_SIZE', 64)
    forecast_num_layers: int = _as_int('FORECAST_NUM_LAYERS', 2)
    forecast_model_cache_dir: str = os.getenv('FORECAST_MODEL_CACHE_DIR', 'data/forecast_models')


settings = Settings()
