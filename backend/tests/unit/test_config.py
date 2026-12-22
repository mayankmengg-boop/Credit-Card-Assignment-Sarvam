import pytest

from app.core.config import Settings, normalize_database_url

ASYNC = "postgresql+asyncpg://postgres.ref:p%40ss@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (ASYNC, ASYNC),
        (ASYNC + "?ssl=require", ASYNC + "?ssl=require"),
        (ASYNC.replace("postgresql+asyncpg", "postgresql"), ASYNC),
        (ASYNC.replace("postgresql+asyncpg", "postgres") + "?sslmode=require", ASYNC + "?ssl=require"),
        (ASYNC.replace("postgresql+asyncpg", "postgresql+psycopg2"), ASYNC),
        ("  " + ASYNC + "\n", ASYNC),
    ],
)
def test_database_url_is_normalized_to_asyncpg(raw: str, expected: str) -> None:
    assert normalize_database_url(raw) == expected


def test_settings_apply_normalization() -> None:
    s = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url="postgresql://u:p@h:5432/db?sslmode=require",
        jwt_secret="x" * 40,
        internal_api_token="y" * 30,
        livekit_api_key="k",
        livekit_api_secret="s",
    )
    assert s.database_url == "postgresql+asyncpg://u:p@h:5432/db?ssl=require"
