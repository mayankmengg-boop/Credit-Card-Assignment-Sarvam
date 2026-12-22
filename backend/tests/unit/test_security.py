import uuid

from app.core.security import (
    create_session_token,
    decode_session_token,
    hash_password,
    internal_token_valid,
    verify_password,
)


def test_password_hash_roundtrip() -> None:
    h = hash_password("secret123")
    assert h.startswith("$argon2id$")
    assert verify_password("secret123", h)
    assert not verify_password("wrong", h)
    assert not verify_password("secret123", None)


def test_session_token_roundtrip_and_tamper() -> None:
    uid = uuid.uuid4()
    token = create_session_token(uid, "admin")
    claims = decode_session_token(token)
    assert claims is not None and claims.user_id == uid and claims.role == "admin"
    assert decode_session_token(token[:-2] + "xx") is None
    assert decode_session_token("garbage") is None


def test_internal_token() -> None:
    assert internal_token_valid("test-internal-token-0123456789")
    assert not internal_token_valid("nope")
    assert not internal_token_valid(None)
