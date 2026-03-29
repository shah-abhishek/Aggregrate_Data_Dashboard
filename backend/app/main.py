from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from app.auth_utils import get_active_session
from app.admin import router as admin_router
from app.file_chat import router as file_chat_router
from app.auth import router as auth_router
from app.bookmarks import router as bookmarks_router
from app.charts import router as charts_router
from app.db import create_db_pool, ensure_db_schema, init_jobs_db
from app.feedback import router as feedback_router
from app.forecast_api import router as forecast_router
from app.history import router as history_router
from app.jobs import router as dubaipulse_router
from app.jobs import start_download_worker, stop_download_worker
from app.legacy_ingestion import router as legacy_ingestion_router
from app.memory import router as memory_router
from app.privacy import router as privacy_router
from app.profile import router as profile_router
from app.profile import users_router as users_router
from app.query import router as query_router
from app.queue import create_redis_pool
from app.settings import settings
from app.webhooks import router as webhooks_router


limiter = Limiter(key_func=get_remote_address)


class _DropInvalidHttpRequestLog(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return "Invalid HTTP request received." not in record.getMessage()


def _configure_uvicorn_logging() -> None:
    logger = logging.getLogger("uvicorn.error")
    # Keep normal uvicorn warnings/errors, but suppress repetitive malformed-scan noise.
    logger.addFilter(_DropInvalidHttpRequestLog())


_configure_uvicorn_logging()
request_logger = logging.getLogger("uvicorn.error")


async def _resolve_user_id_for_logging(request: Request) -> str:
    auth_header = request.headers.get("authorization")
    if not auth_header:
        return "anonymous"
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        return "unknown"
    try:
        async with pool.acquire() as conn:
            session, _ = await get_active_session(conn, auth_header)
        return str(session["user_id"])
    except HTTPException:
        return "unauthenticated"
    except Exception:
        return "resolve_error"


@asynccontextmanager
async def lifespan(app: FastAPI):
    print(">>> startup: ensure_db_schema", flush=True)
    await ensure_db_schema()
    print(">>> startup: init_jobs_db", flush=True)
    init_jobs_db()
    print(">>> startup: create_db_pool", flush=True)
    app.state.db_pool = await create_db_pool()
    print(">>> startup: create_redis_pool", flush=True)
    app.state.arq_redis = await create_redis_pool()
    print(">>> startup: start_download_worker", flush=True)
    start_download_worker()
    print(">>> startup: done", flush=True)
    try:
        yield
    finally:
        stop_download_worker()
        await app.state.db_pool.close()
        await app.state.arq_redis.close()


app = FastAPI(title="Local RAG Pipeline API", lifespan=lifespan)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_allow_origins),
    allow_credentials=settings.cors_allow_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def log_request_lifecycle(request: Request, call_next):
    started = time.perf_counter()
    client_ip = request.client.host if request.client else "-"
    user_id = await _resolve_user_id_for_logging(request)
    request.state.user_id = user_id
    request_logger.info(
        "api_start method=%s path=%s client_ip=%s user_id=%s",
        request.method,
        request.url.path,
        client_ip,
        user_id,
    )
    response = await call_next(request)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    request_logger.info(
        "api_done method=%s path=%s client_ip=%s user_id=%s status=%s duration_ms=%.2f",
        request.method,
        request.url.path,
        client_ip,
        user_id,
        response.status_code,
        elapsed_ms,
    )
    return response


@app.get("/healthz")
@limiter.limit("120/minute")
async def health(request: Request):
    return {"ok": True}


@app.get("/")
@limiter.limit("120/minute")
async def root(request: Request):
    return {"service": "Local RAG Pipeline API", "ok": True}


app.include_router(webhooks_router)
app.include_router(file_chat_router)
app.include_router(query_router)
app.include_router(admin_router)
app.include_router(auth_router)
app.include_router(history_router)
app.include_router(bookmarks_router)
app.include_router(charts_router)
app.include_router(profile_router)
app.include_router(users_router)
app.include_router(memory_router)
app.include_router(feedback_router)
app.include_router(privacy_router)
app.include_router(legacy_ingestion_router)
app.include_router(dubaipulse_router)
app.include_router(forecast_router)
