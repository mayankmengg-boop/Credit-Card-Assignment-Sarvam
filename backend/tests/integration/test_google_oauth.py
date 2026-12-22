import json
import time
from collections.abc import Iterator
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import AsyncClient

from app.core.config import get_settings
from app.integrations import google_oidc
from tests.conftest import register

CLIENT_ID = "test-client.apps.googleusercontent.com"
_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_JWK = {**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(_KEY.public_key())), "kid": "k1", "alg": "RS256"}


class FakeGoogle:
    """Token endpoint + JWKS. `claims` overrides what goes into the next id_token."""

    def __init__(self) -> None:
        self.claims: dict[str, Any] = {}
        self.token_requests: list[dict[str, list[str]]] = []
        self.nonce = ""

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url == google_oidc.JWKS_URI:
            return httpx.Response(200, json={"keys": [_JWK]})
        if request.url == google_oidc.TOKEN_ENDPOINT:
            self.token_requests.append(parse_qs(request.content.decode()))
            now = int(time.time())
            claims = {
                "iss": "https://accounts.google.com",
                "aud": CLIENT_ID,
                "sub": "google-sub-123",
                "email": "Priya@Example.com",
                "email_verified": True,
                "name": "Priya Sharma",
                "nonce": self.nonce,
                "iat": now,
                "exp": now + 600,
                **self.claims,
            }
            token = jwt.encode(claims, _KEY, algorithm="RS256", headers={"kid": "k1"})
            return httpx.Response(200, json={"id_token": token, "access_token": "x"})
        return httpx.Response(404)


@pytest.fixture
def google() -> Iterator[FakeGoogle]:
    fake = FakeGoogle()
    google_oidc.transport = httpx.MockTransport(fake.handler)
    google_oidc.reset_cache()
    yield fake
    google_oidc.transport = None
    google_oidc.reset_cache()


async def _start(client: AsyncClient, google: FakeGoogle, next_path: str = "/call") -> str:
    r = await client.get(f"/api/v1/auth/google/login?next={next_path}")
    assert r.status_code == 302
    params = parse_qs(urlparse(r.headers["location"]).query)
    flow = jwt.decode(client.cookies["nb_oauth"], options={"verify_signature": False})
    google.nonce = flow["nonce"]
    return params["state"][0]


async def _callback(client: AsyncClient, state: str, code: str = "auth-code") -> httpx.Response:
    return await client.get(f"/api/v1/auth/google/callback?code={code}&state={state}")


async def test_providers_endpoint(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/auth/providers")).json() == {"password": True, "google": True}


async def test_login_redirect_uses_pkce_state_and_nonce(client: AsyncClient) -> None:
    r = await client.get("/api/v1/auth/google/login?next=/call")
    assert r.status_code == 302
    url = urlparse(r.headers["location"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == google_oidc.AUTH_ENDPOINT
    q = parse_qs(url.query)
    assert q["client_id"] == [CLIENT_ID] and q["code_challenge_method"] == ["S256"]
    assert q["redirect_uri"] == ["http://localhost:5173/api/v1/auth/google/callback"]
    assert q["scope"] == ["openid email profile"] and q["state"][0] and q["nonce"][0]
    assert "nb_oauth" in r.headers["set-cookie"] and "HttpOnly" in r.headers["set-cookie"]
    assert "cv" not in url.query  # the verifier never leaves the server


async def test_new_user_signs_in_with_google(client: AsyncClient, google: FakeGoogle) -> None:
    state = await _start(client, google, "/call")
    r = await _callback(client, state)
    assert r.status_code == 302 and r.headers["location"] == "http://localhost:5173/call"
    me = (await client.get("/api/v1/me")).json()
    assert me["email"] == "priya@example.com" and me["full_name"] == "Priya Sharma"
    assert me["auth_providers"] == ["google"] and me["role"] == "customer"
    sent = google.token_requests[0]
    assert (
        sent["code"] == ["auth-code"]
        and sent["code_verifier"][0]
        and sent["grant_type"] == ["authorization_code"]
    )

    # Same Google account again → same user, no duplicate identity.
    await client.post("/api/v1/auth/logout")
    state = await _start(client, google)
    assert (await _callback(client, state)).headers["location"].endswith("/call")
    assert (await client.get("/api/v1/me")).json()["id"] == me["id"]


async def test_google_links_existing_password_account(client: AsyncClient, google: FakeGoogle) -> None:
    created = await register(client)
    await client.post("/api/v1/auth/logout")
    state = await _start(client, google)
    await _callback(client, state)
    me = (await client.get("/api/v1/me")).json()
    assert me["id"] == created["id"] and me["auth_providers"] == ["password", "google"]
    # Password login still works after linking.
    await client.post("/api/v1/auth/logout")
    r = await client.post("/api/v1/auth/login", json={"email": "priya@example.com", "password": "secret123"})
    assert r.status_code == 200


async def test_admin_role_via_google(client: AsyncClient, google: FakeGoogle) -> None:
    google.claims = {"email": "admin@nivarabank.in", "sub": "admin-sub"}
    state = await _start(client, google)
    await _callback(client, state)
    assert (await client.get("/api/v1/me")).json()["role"] == "admin"


@pytest.mark.parametrize(
    "claims",
    [
        {"email_verified": False},
        {"aud": "someone-else"},
        {"iss": "https://evil.example"},
        {"nonce": "wrong-nonce"},
        {"exp": int(time.time()) - 3600},
    ],
)
async def test_bad_id_token_is_rejected(
    client: AsyncClient, google: FakeGoogle, claims: dict[str, Any]
) -> None:
    google.claims = claims
    state = await _start(client, google)
    r = await _callback(client, state)
    assert r.headers["location"] == "http://localhost:5173/login?error=oauth_failed"
    assert (await client.get("/api/v1/me")).status_code == 401


async def test_state_mismatch_and_missing_cookie(client: AsyncClient, google: FakeGoogle) -> None:
    await _start(client, google)
    r = await _callback(client, "forged-state")
    assert r.headers["location"].endswith("/login?error=oauth_failed")
    assert google.token_requests == []  # never exchanged the code
    client.cookies.clear()
    r = await _callback(client, "whatever")
    assert r.headers["location"].endswith("/login?error=oauth_failed")


async def test_provider_error_and_open_redirect_guard(client: AsyncClient, google: FakeGoogle) -> None:
    r = await client.get("/api/v1/auth/google/callback?error=access_denied")
    assert r.headers["location"].endswith("/login?error=oauth_failed")
    state = await _start(client, google, "//evil.example/x")
    r = await _callback(client, state)
    assert r.headers["location"] == "http://localhost:5173/call"


async def test_disabled_when_not_configured(client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "google_client_secret", "")
    assert (await client.get("/api/v1/auth/providers")).json()["google"] is False
    r = await client.get("/api/v1/auth/google/login")
    assert r.headers["location"] == "http://localhost:5173/login?error=oauth_unavailable"
