"""Integration fixtures: real Postgres+pgvector, migrated from zero, seeded with the fake embedder."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.core.rate_limit import failed_login_limiter, register_limiter
from app.integrations.embeddings import FakeEmbedder
from app.main import create_app
from app.services.seed import run_seed
from tests.conftest import SPA_HEADERS

BACKEND_DIR = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session", autouse=True)
def _migrated_db() -> None:
    """Downgrade to base then upgrade to head: exercises both directions of every migration."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


@pytest.fixture(scope="session", autouse=True)
async def _seeded(_migrated_db: None) -> None:
    async with get_sessionmaker()() as db:
        await run_seed(db, get_settings().datasets_dir, FakeEmbedder())


@pytest.fixture(autouse=True)
async def _clean_tables() -> AsyncIterator[None]:
    yield
    async with get_sessionmaker()() as db:
        await db.execute(
            text(
                "TRUNCATE leads, trace_events, transcript_turns, needs_profiles, call_sessions, "
                "oauth_identities, users CASCADE"
            )
        )
        await db.commit()
    failed_login_limiter.reset()
    register_limiter.reset()


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    async with AsyncClient(
        transport=ASGITransport(app=create_app()), base_url="http://test", headers=SPA_HEADERS
    ) as c:
        yield c
