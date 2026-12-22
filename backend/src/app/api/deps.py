from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import get_db
from app.core.errors import AppError
from app.core.security import decode_session_token, internal_token_valid
from app.models import User

DB = Annotated[AsyncSession, Depends(get_db)]


async def current_user(request: Request, db: DB) -> User:
    token = request.cookies.get(get_settings().session_cookie_name)
    claims = decode_session_token(token) if token else None
    user = await db.get(User, claims.user_id) if claims else None
    if user is None:
        raise AppError(401, "unauthenticated", "Please sign in.")
    return user


async def require_admin(user: Annotated[User, Depends(current_user)]) -> User:
    if user.role != "admin":
        raise AppError(403, "forbidden", "Admin access required.")
    return user


async def require_internal(x_internal_token: Annotated[str | None, Header()] = None) -> None:
    if not internal_token_valid(x_internal_token):
        raise AppError(401, "unauthenticated", "Invalid internal token.")


CurrentUser = Annotated[User, Depends(current_user)]
AdminUser = Annotated[User, Depends(require_admin)]
