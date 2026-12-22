"""Shared test environment. DB fixtures live in tests/integration/conftest.py.

Set TEST_DATABASE_URL to point elsewhere (default matches docker compose's `db` service on localhost).
"""

import os

os.environ.setdefault("TEST_DATABASE_URL", "postgresql+asyncpg://nivara:nivara@localhost:5432/nivara_test")
os.environ.update(
    APP_ENV="test",
    DATABASE_URL=os.environ["TEST_DATABASE_URL"],
    JWT_SECRET="test-jwt-secret-0123456789abcdef0123456789",
    INTERNAL_API_TOKEN="test-internal-token-0123456789",
    LIVEKIT_API_KEY="devkey",
    LIVEKIT_API_SECRET="secret-secret-secret-secret-secret-00",
    EMBEDDINGS_PROVIDER="fake",
    ADMIN_EMAILS="admin@nivarabank.in",
    FRONTEND_ORIGIN="http://localhost:5173",
    GOOGLE_CLIENT_ID="test-client.apps.googleusercontent.com",
    GOOGLE_CLIENT_SECRET="test-google-secret",
)

from httpx import AsyncClient  # noqa: E402

INTERNAL_HEADERS = {"X-Internal-Token": "test-internal-token-0123456789"}
SPA_HEADERS = {"X-Requested-With": "nivara-spa"}


async def register(
    client: AsyncClient,
    email: str = "priya@example.com",
    name: str = "Priya Sharma",
    password: str = "secret123",
) -> dict[str, object]:
    resp = await client.post(
        "/api/v1/auth/register", json={"email": email, "full_name": name, "password": password}
    )
    assert resp.status_code == 201, resp.text
    data: dict[str, object] = resp.json()
    return data
