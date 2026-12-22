from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qsl, urlencode

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All runtime configuration. Values come from environment variables (see .env.example)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://nivara:nivara@localhost:5432/nivara"
    # Connections per backend process = pool_size + max_overflow. Kept small so one instance fits a hosted
    # pooler's limit (Supabase free session pooler: ~15). Raise for a dedicated Postgres.
    db_pool_size: int = 5
    db_max_overflow: int = 5

    # Auth
    jwt_secret: str = Field(min_length=32)
    session_ttl_hours: int = 12
    session_cookie_name: str = "nb_session"
    cookie_secure: bool = False
    frontend_origin: str = "http://localhost:5173"
    admin_emails: str = ""  # comma-separated allow-list

    # Google OIDC (S6). Disabled unless both client id and secret are set.
    google_client_id: str = ""
    google_client_secret: str = ""
    # Must match the redirect URI registered with Google. Default goes through the SPA origin (Vite proxies
    # /api to the backend), so the session cookie is set on the same origin as the app.
    google_redirect_uri: str = ""

    # Internal API (agent worker -> backend)
    internal_api_token: str = Field(min_length=24)

    # LiveKit
    livekit_api_key: str
    livekit_api_secret: str
    livekit_public_url: str = "ws://localhost:7880"
    agent_name: str = "nivara-sales"
    livekit_token_ttl_minutes: int = 15

    # OpenAI
    openai_api_key: str = ""
    openai_embedding_model: str = "text-embedding-3-small"
    embeddings_provider: Literal["openai", "fake"] = "openai"

    # Limits & thresholds
    call_max_minutes: int = 10
    call_warning_minutes: int = 9
    calls_per_day: int = 10
    session_join_timeout_seconds: int = 120
    events_grace_seconds: int = 60
    kb_min_score: float = 0.35
    retention_days: int = 30
    consent_text_version: str = "v1"

    datasets_dir: Path = Path(__file__).resolve().parents[4] / "ai" / "datasets"

    @field_validator("database_url")
    @classmethod
    def _use_asyncpg(cls, v: str) -> str:
        """Accept the plain URLs hosts hand out (Supabase, Render, Heroku-style) and run them on asyncpg.

        `postgres://` / `postgresql://` would make SQLAlchemy pick psycopg2, which is not installed, and
        asyncpg takes `ssl=` where libpq URLs carry `sslmode=`.
        """
        return normalize_database_url(v)

    @property
    def admin_email_set(self) -> set[str]:
        return {e.strip().lower() for e in self.admin_emails.split(",") if e.strip()}

    @property
    def google_enabled(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)

    @property
    def google_callback_url(self) -> str:
        return self.google_redirect_uri or f"{self.frontend_origin}/api/v1/auth/google/callback"

    @property
    def call_max_seconds(self) -> int:
        return self.call_max_minutes * 60


_SYNC_PREFIXES = ("postgres://", "postgresql://", "postgresql+psycopg2://", "postgresql+psycopg://")


def normalize_database_url(url: str) -> str:
    url = url.strip()
    for prefix in _SYNC_PREFIXES:
        if url.startswith(prefix):
            url = "postgresql+asyncpg://" + url[len(prefix) :]
            break
    if not url.startswith("postgresql+asyncpg://") or "?" not in url:
        return url
    base, query = url.split("?", 1)
    params = [("ssl" if k == "sslmode" else k, v) for k, v in parse_qsl(query, keep_blank_values=True)]
    return f"{base}?{urlencode(params)}" if params else base


@lru_cache
def get_settings() -> Settings:
    return Settings()
