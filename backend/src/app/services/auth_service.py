from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.security import hash_password, verify_password
from app.integrations.google_oidc import GoogleIdentity
from app.models import OAuthIdentity, User
from app.schemas import RegisterRequest, UserOut


def role_for_email(email: str) -> str:
    """FR-AUTH-5: admin iff allow-listed; re-evaluated at every login."""
    return "admin" if email.lower() in get_settings().admin_email_set else "customer"


async def register(db: AsyncSession, req: RegisterRequest) -> User:
    email = req.email.lower()
    user = User(
        email=email,
        full_name=req.full_name,
        password_hash=hash_password(req.password),
        role=role_for_email(email),
        last_login_at=datetime.now(UTC),
    )
    db.add(user)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise AppError(409, "email_already_registered", "An account with this email already exists.") from exc
    await db.refresh(user)
    return user


async def authenticate(db: AsyncSession, email: str, password: str) -> User | None:
    user = await db.scalar(select(User).where(User.email == email.lower()))
    if not verify_password(password, user.password_hash if user else None) or user is None:
        return None
    user.role = role_for_email(user.email)
    user.last_login_at = datetime.now(UTC)
    await db.commit()
    return user


async def to_user_out(db: AsyncSession, user: User) -> UserOut:
    providers = await db.scalars(select(OAuthIdentity.provider).where(OAuthIdentity.user_id == user.id))
    auth_providers: list[str] = (["password"] if user.password_hash else []) + sorted(set(providers))
    return UserOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        auth_providers=auth_providers,
        created_at=user.created_at,
        last_login_at=user.last_login_at,
    )


async def login_with_google(db: AsyncSession, identity: GoogleIdentity) -> User:
    """FR-AUTH-3: match the Google subject; else link by verified email; else create the account."""
    if not identity.email_verified:
        raise AppError(403, "forbidden", "Google account email is not verified.")
    for _ in range(2):  # second pass after losing a concurrent-create race
        user = await db.scalar(
            select(User)
            .join(OAuthIdentity, OAuthIdentity.user_id == User.id)
            .where(OAuthIdentity.provider == "google", OAuthIdentity.subject == identity.subject)
        )
        if user is None:
            user = await db.scalar(select(User).where(User.email == identity.email))
            if user is None:
                user = User(
                    email=identity.email,
                    full_name=(identity.name or identity.email.split("@")[0]).strip()[:100],
                    password_hash=None,
                    role=role_for_email(identity.email),
                )
                db.add(user)
                await db.flush()
            db.add(
                OAuthIdentity(
                    user_id=user.id, provider="google", subject=identity.subject, email_at_link=identity.email
                )
            )
        user.role = role_for_email(user.email)
        user.last_login_at = datetime.now(UTC)
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            continue
        await db.refresh(user)
        return user
    raise AppError(503, "service_unavailable", "Could not complete Google sign-in. Try again.")
