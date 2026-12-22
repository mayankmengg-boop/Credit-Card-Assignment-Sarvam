import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import jwt
import structlog
from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import RedirectResponse

from app.api.deps import DB, CurrentUser
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.rate_limit import failed_login_limiter, register_limiter
from app.core.security import create_session_token
from app.integrations import google_oidc
from app.models import User
from app.schemas import LoginRequest, RegisterRequest, UserOut
from app.services import auth_service

router = APIRouter(tags=["auth"])
log = structlog.get_logger()

_OAUTH_COOKIE = "nb_oauth"
_OAUTH_COOKIE_PATH = "/api/v1/auth/google"
_OAUTH_AUDIENCE = "nivara-oauth"
_OAUTH_TTL = timedelta(minutes=10)
_SAFE_NEXT = re.compile(r"^/(?!/)[A-Za-z0-9/_-]*$")


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _set_session_cookie(response: Response, user: User) -> None:
    s = get_settings()
    response.set_cookie(
        s.session_cookie_name,
        create_session_token(user.id, user.role),
        max_age=s.session_ttl_hours * 3600,
        httponly=True,
        secure=s.cookie_secure,
        samesite="lax",
        path="/",
    )


@router.post("/auth/register", status_code=201, response_model=UserOut)
async def register(req: RegisterRequest, request: Request, response: Response, db: DB) -> UserOut:
    key = _client_ip(request)
    if register_limiter.is_limited(key):
        raise AppError(
            429,
            "rate_limited",
            "Too many sign-ups. Try again shortly.",
            headers={"Retry-After": str(register_limiter.retry_after(key))},
        )
    register_limiter.hit(key)
    user = await auth_service.register(db, req)
    _set_session_cookie(response, user)
    return await auth_service.to_user_out(db, user)


@router.post("/auth/login", response_model=UserOut)
async def login(req: LoginRequest, request: Request, response: Response, db: DB) -> UserOut:
    key = f"{_client_ip(request)}|{req.email.lower()}"
    if failed_login_limiter.is_limited(key):
        raise AppError(
            429,
            "rate_limited",
            "Too many failed attempts. Try again shortly.",
            headers={"Retry-After": str(failed_login_limiter.retry_after(key))},
        )
    user = await auth_service.authenticate(db, req.email, req.password)
    if user is None:
        failed_login_limiter.hit(key)
        raise AppError(401, "invalid_credentials", "Email or password is incorrect.")
    _set_session_cookie(response, user)
    return await auth_service.to_user_out(db, user)


@router.post("/auth/logout", status_code=204)
async def logout() -> Response:
    response = Response(status_code=204)
    response.delete_cookie(get_settings().session_cookie_name, path="/")
    return response


@router.get("/me", response_model=UserOut, tags=["me"])
async def me(user: CurrentUser, db: DB) -> UserOut:
    return await auth_service.to_user_out(db, user)


# ---------------- Google OIDC (S6) ----------------


@router.get("/auth/providers")
async def providers() -> dict[str, bool]:
    """Which sign-in methods this deployment offers (the SPA hides the Google button when it's off)."""
    return {"password": True, "google": get_settings().google_enabled}


def _frontend(path: str) -> str:
    return get_settings().frontend_origin.rstrip("/") + path


def _oauth_failed(reason: str, **kw: Any) -> RedirectResponse:
    log.warning("oauth_failed", reason=reason, **kw)
    response = RedirectResponse(_frontend("/login?error=oauth_failed"), status_code=302)
    response.delete_cookie(_OAUTH_COOKIE, path=_OAUTH_COOKIE_PATH)
    return response


@router.get("/auth/google/login", status_code=302)
async def google_login(next: Annotated[str | None, Query(max_length=200)] = None) -> RedirectResponse:
    s = get_settings()
    if not s.google_enabled:
        return RedirectResponse(_frontend("/login?error=oauth_unavailable"), status_code=302)
    target = next if next and _SAFE_NEXT.match(next) else "/call"
    req = google_oidc.build_auth_request(s.google_client_id, s.google_callback_url)
    flow = jwt.encode(
        {
            "state": req.state,
            "nonce": req.nonce,
            "cv": req.code_verifier,
            "next": target,
            "aud": _OAUTH_AUDIENCE,
            "exp": datetime.now(UTC) + _OAUTH_TTL,
        },
        s.jwt_secret,
        algorithm="HS256",
    )
    response = RedirectResponse(req.url, status_code=302)
    response.set_cookie(
        _OAUTH_COOKIE,
        flow,
        max_age=int(_OAUTH_TTL.total_seconds()),
        httponly=True,
        secure=s.cookie_secure,
        samesite="lax",  # sent on Google's top-level redirect back to us
        path=_OAUTH_COOKIE_PATH,
    )
    return response


@router.get("/auth/google/callback", status_code=302)
async def google_callback(
    request: Request,
    db: DB,
    code: Annotated[str | None, Query(max_length=2048)] = None,
    state: Annotated[str | None, Query(max_length=512)] = None,
    error: Annotated[str | None, Query(max_length=200)] = None,
) -> RedirectResponse:
    s = get_settings()
    if not s.google_enabled:
        return _oauth_failed("disabled")
    if error:
        return _oauth_failed("provider_error", error=error)
    raw = request.cookies.get(_OAUTH_COOKIE)
    if not (raw and code and state):
        return _oauth_failed("missing_params_or_cookie")
    try:
        flow = jwt.decode(raw, s.jwt_secret, algorithms=["HS256"], audience=_OAUTH_AUDIENCE)
    except jwt.PyJWTError:
        return _oauth_failed("bad_flow_cookie")
    if not secrets.compare_digest(str(flow.get("state", "")), state):
        return _oauth_failed("state_mismatch")
    try:
        identity = await google_oidc.exchange_code(
            code=code,
            code_verifier=str(flow["cv"]),
            nonce=str(flow["nonce"]),
            client_id=s.google_client_id,
            client_secret=s.google_client_secret,
            redirect_uri=s.google_callback_url,
        )
        user = await auth_service.login_with_google(db, identity)
    except google_oidc.OIDCError as exc:
        return _oauth_failed("oidc_error", detail=str(exc))
    except AppError as exc:
        return _oauth_failed(exc.code)
    response = RedirectResponse(_frontend(str(flow.get("next") or "/call")), status_code=302)
    response.delete_cookie(_OAUTH_COOKIE, path=_OAUTH_COOKIE_PATH)
    _set_session_cookie(response, user)
    log.info("oauth_login", user_id=str(user.id), provider="google")
    return response
