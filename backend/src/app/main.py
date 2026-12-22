import asyncio
import contextlib
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import health
from app.api.internal import routes as internal_routes
from app.api.v1 import admin, auth, call_sessions, cards
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.core.errors import register_error_handlers
from app.core.logging import RequestIdMiddleware, configure_logging
from app.middleware.csrf import CSRFMiddleware
from app.services.call_session_service import sweep_stale_sessions
from app.services.retention import PURGE_INTERVAL_SECONDS, purge_expired_conversations

log = structlog.get_logger()
SWEEP_INTERVAL_SECONDS = 60


async def _background_loop() -> None:
    """Session sweeps every minute (expired / dead-agent sessions); retention purge every hour."""
    last_purge = float("-inf")
    while True:
        try:
            async with get_sessionmaker()() as db:
                await sweep_stale_sessions(db)
                if time.monotonic() - last_purge >= PURGE_INTERVAL_SECONDS:
                    await purge_expired_conversations(db)
                    last_purge = time.monotonic()
        except Exception:
            log.exception("background_loop_error")
        await asyncio.sleep(SWEEP_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    task = asyncio.create_task(_background_loop()) if get_settings().app_env != "test" else None
    yield
    if task:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


def create_app() -> FastAPI:
    s = get_settings()
    configure_logging(s.log_level)
    app = FastAPI(
        title="Nivara Bank Voice Card Advisor API",
        version=health.VERSION,
        lifespan=lifespan,
        docs_url="/docs" if s.app_env != "production" else None,
    )
    register_error_handlers(app)

    # Starlette: the last middleware added is outermost. Request flow: RequestId → CORS → CSRF → routes.
    app.add_middleware(CSRFMiddleware, allowed_origin=s.frontend_origin)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[s.frontend_origin],
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-Requested-With"],
        expose_headers=["X-Request-ID", "Retry-After"],
    )
    app.add_middleware(RequestIdMiddleware)

    app.include_router(health.router)
    app.include_router(auth.router, prefix="/api/v1")
    app.include_router(call_sessions.router, prefix="/api/v1")
    app.include_router(cards.router, prefix="/api/v1")
    app.include_router(admin.router, prefix="/api/v1")
    app.include_router(internal_routes.router, prefix="/internal/v1")
    return app


app = create_app()
