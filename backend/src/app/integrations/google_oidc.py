"""Google OpenID Connect, authorization-code flow with state, nonce and PKCE (S256). FR-AUTH-3.

Kept dependency-light (httpx + PyJWT) and testable: `transport` can be swapped for an httpx.MockTransport.
The id_token signature is verified against Google's JWKS, as are `aud`, `iss`, `exp` and the `nonce`.
"""

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt

AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
JWKS_URI = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
_JWKS_TTL_SECONDS = 3600

# Swapped in tests. None = real network.
transport: httpx.AsyncBaseTransport | None = None
_jwks_cache: tuple[float, dict[str, Any]] | None = None


class OIDCError(Exception):
    """Any failure in the flow. The message is for logs only, never shown to the user."""


@dataclass(frozen=True)
class AuthRequest:
    url: str
    state: str
    nonce: str
    code_verifier: str


@dataclass(frozen=True)
class GoogleIdentity:
    subject: str
    email: str
    email_verified: bool
    name: str | None


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def build_auth_request(client_id: str, redirect_uri: str) -> AuthRequest:
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    return AuthRequest(f"{AUTH_ENDPOINT}?{urlencode(params)}", state, nonce, verifier)


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=5.0), transport=transport)


async def _jwks(force: bool = False) -> dict[str, Any]:
    global _jwks_cache
    if not force and _jwks_cache and time.monotonic() - _jwks_cache[0] < _JWKS_TTL_SECONDS:
        return _jwks_cache[1]
    async with _client() as http:
        resp = await http.get(JWKS_URI)
    if resp.status_code != 200:
        raise OIDCError(f"jwks fetch failed: {resp.status_code}")
    keys: dict[str, Any] = resp.json()
    _jwks_cache = (time.monotonic(), keys)
    return keys


def reset_cache() -> None:
    global _jwks_cache
    _jwks_cache = None


async def _signing_key(kid: str) -> jwt.PyJWK:
    for force in (False, True):  # refetch once on an unknown kid (key rotation)
        for key in (await _jwks(force)).get("keys", []):
            if key.get("kid") == kid:
                return jwt.PyJWK(key)
    raise OIDCError(f"unknown signing key {kid}")


async def exchange_code(
    *, code: str, code_verifier: str, nonce: str, client_id: str, client_secret: str, redirect_uri: str
) -> GoogleIdentity:
    async with _client() as http:
        resp = await http.post(
            TOKEN_ENDPOINT,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
                "code_verifier": code_verifier,
            },
        )
    if resp.status_code != 200:
        raise OIDCError(f"token exchange failed: {resp.status_code}")
    id_token = resp.json().get("id_token")
    if not isinstance(id_token, str):
        raise OIDCError("no id_token in token response")
    try:
        header = jwt.get_unverified_header(id_token)
        key = await _signing_key(str(header.get("kid", "")))
        claims: dict[str, Any] = jwt.decode(
            id_token,
            key=key,
            algorithms=["RS256"],
            audience=client_id,
            options={"require": ["iss", "sub", "aud", "exp", "iat"]},
            leeway=60,
        )
    except jwt.PyJWTError as exc:
        raise OIDCError(f"invalid id_token: {exc}") from exc
    if claims.get("iss") not in ISSUERS:
        raise OIDCError("bad issuer")
    if not secrets.compare_digest(str(claims.get("nonce", "")), nonce):
        raise OIDCError("nonce mismatch")
    email = claims.get("email")
    if not isinstance(email, str) or not email:
        raise OIDCError("no email claim")
    return GoogleIdentity(
        subject=str(claims["sub"]),
        email=email.lower(),
        email_verified=claims.get("email_verified") in (True, "true"),
        name=claims.get("name"),
    )
