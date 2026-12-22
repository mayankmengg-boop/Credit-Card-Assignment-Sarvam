import hmac
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import get_settings

_hasher = PasswordHasher()  # argon2id with library defaults
_JWT_ALG = "HS256"
_JWT_AUDIENCE = "nivara-spa"

# Hash checked when the user does not exist, so login timing does not reveal registered emails.
_DUMMY_HASH = _hasher.hash("dummy-password-for-timing-0")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


@dataclass(frozen=True)
class SessionClaims:
    user_id: uuid.UUID
    role: str


def create_session_token(user_id: uuid.UUID, role: str) -> str:
    s = get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "role": role,
        "aud": _JWT_AUDIENCE,
        "iat": now,
        "exp": now + timedelta(hours=s.session_ttl_hours),
    }
    return jwt.encode(payload, s.jwt_secret, algorithm=_JWT_ALG)


def decode_session_token(token: str) -> SessionClaims | None:
    try:
        payload = jwt.decode(token, get_settings().jwt_secret, algorithms=[_JWT_ALG], audience=_JWT_AUDIENCE)
        return SessionClaims(user_id=uuid.UUID(payload["sub"]), role=str(payload["role"]))
    except (jwt.PyJWTError, KeyError, ValueError):
        return None


def internal_token_valid(presented: str | None) -> bool:
    if not presented:
        return False
    return hmac.compare_digest(presented.encode(), get_settings().internal_api_token.encode())
