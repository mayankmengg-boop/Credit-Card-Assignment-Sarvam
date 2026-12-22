"""Read models for the admin area (FR-ADMIN-4..7). Lead administration lives in lead_service."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.core.errors import AppError
from app.models import CallSession, Lead, OAuthIdentity, TraceEvent, TranscriptTurn, User
from app.schemas import (
    AdminSessionDetail,
    AdminSessionRow,
    AdminStats,
    AdminUserRow,
    CallSessionSummary,
    LeadCreated,
    TraceEventOut,
    TranscriptTurnOut,
)
from app.services.call_session_service import ist_day_start
from app.services.profile_service import get_profile


async def _count_by(
    db: AsyncSession, column: InstrumentedAttribute[Any], ids: list[uuid.UUID]
) -> dict[uuid.UUID, int]:
    if not ids:
        return {}
    rows = await db.execute(select(column, func.count()).where(column.in_(ids)).group_by(column))
    return {k: int(v) for k, v in rows.all()}


def _row(session: CallSession, email: str, lead_count: int) -> AdminSessionRow:
    return AdminSessionRow(
        **CallSessionSummary.model_validate(session).model_dump(),
        user_id=session.user_id,
        user_email=email,
        lead_count=lead_count,
        transcript_purged_at=session.transcript_purged_at,
    )


async def list_sessions(
    db: AsyncSession,
    *,
    page: int,
    page_size: int,
    status: str | None = None,
    user_id: uuid.UUID | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
) -> tuple[int, list[AdminSessionRow]]:
    conds = []
    if status:
        conds.append(CallSession.status == status)
    if user_id:
        conds.append(CallSession.user_id == user_id)
    if created_from:
        conds.append(CallSession.created_at >= created_from)
    if created_to:
        conds.append(CallSession.created_at < created_to)
    total = await db.scalar(select(func.count()).select_from(CallSession).where(*conds))
    rows = (
        await db.execute(
            select(CallSession, User.email)
            .join(User, User.id == CallSession.user_id)
            .where(*conds)
            .order_by(CallSession.created_at.desc(), CallSession.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    counts = await _count_by(db, Lead.session_id, [s.id for s, _ in rows])
    return int(total or 0), [_row(s, email, counts.get(s.id, 0)) for s, email in rows]


async def session_detail(db: AsyncSession, session_id: uuid.UUID) -> AdminSessionDetail:
    found = (
        await db.execute(
            select(CallSession, User.email)
            .join(User, User.id == CallSession.user_id)
            .where(CallSession.id == session_id)
        )
    ).first()
    if found is None:
        raise AppError(404, "not_found", "Call session not found.")
    session, email = found
    turns = await db.scalars(
        select(TranscriptTurn).where(TranscriptTurn.session_id == session_id).order_by(TranscriptTurn.seq)
    )
    events = await db.scalars(
        select(TraceEvent).where(TraceEvent.session_id == session_id).order_by(TraceEvent.seq)
    )
    leads = list(
        await db.scalars(select(Lead).where(Lead.session_id == session_id).order_by(Lead.created_at))
    )
    profile = await get_profile(db, session_id)
    return AdminSessionDetail(
        **_row(session, email, len(leads)).model_dump(),
        model=session.model,
        voice=session.voice,
        prompt_version=session.prompt_version,
        usage=session.usage,
        profile=profile if profile.updated_at else None,
        transcript=[TranscriptTurnOut.model_validate(t) for t in turns],
        trace=[TraceEventOut.model_validate(e) for e in events],
        leads=[
            LeadCreated(
                id=lead.id,
                reference=lead.reference,
                outcome="created",
                status=lead.status,
                lead_type=lead.lead_type,
            )
            for lead in leads
        ],
    )


async def list_users(
    db: AsyncSession, *, page: int, page_size: int, q: str | None = None
) -> tuple[int, list[AdminUserRow]]:
    conds = []
    if q:
        like = f"%{q.strip().replace('%', '').replace('_', '')}%"
        conds.append(User.email.ilike(like) | User.full_name.ilike(like))
    total = await db.scalar(select(func.count()).select_from(User).where(*conds))
    users = list(
        await db.scalars(
            select(User)
            .where(*conds)
            .order_by(User.created_at.desc(), User.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    ids = [u.id for u in users]
    session_counts = await _count_by(db, CallSession.user_id, ids)
    lead_counts = await _count_by(db, Lead.user_id, ids)
    providers: dict[uuid.UUID, set[str]] = {}
    if ids:
        for uid, provider in (
            await db.execute(
                select(OAuthIdentity.user_id, OAuthIdentity.provider).where(OAuthIdentity.user_id.in_(ids))
            )
        ).all():
            providers.setdefault(uid, set()).add(provider)
    return int(total or 0), [
        AdminUserRow(
            id=u.id,
            email=u.email,
            full_name=u.full_name,
            role=u.role,
            auth_providers=(["password"] if u.password_hash else []) + sorted(providers.get(u.id, set())),
            created_at=u.created_at,
            last_login_at=u.last_login_at,
            session_count=session_counts.get(u.id, 0),
            lead_count=lead_counts.get(u.id, 0),
        )
        for u in users
    ]


async def stats(db: AsyncSession) -> AdminStats:
    now = datetime.now(UTC)
    week_ago = now - timedelta(days=7)
    sessions_today = await db.scalar(
        select(func.count()).select_from(CallSession).where(CallSession.created_at >= ist_day_start(now))
    )
    sessions_7d = await db.scalar(
        select(func.count()).select_from(CallSession).where(CallSession.created_at >= week_ago)
    )
    avg_duration = await db.scalar(
        select(func.avg(func.extract("epoch", CallSession.ended_at - CallSession.started_at))).where(
            CallSession.created_at >= week_ago,
            CallSession.started_at.is_not(None),
            CallSession.ended_at.is_not(None),
        )
    )

    async def by(column: InstrumentedAttribute[Any]) -> dict[str, int]:
        rows = await db.execute(select(column, func.count()).group_by(column))
        return {str(k) if k is not None else "none": int(v) for k, v in rows.all()}

    return AdminStats(
        sessions_today=int(sessions_today or 0),
        sessions_last_7d=int(sessions_7d or 0),
        avg_duration_seconds_7d=round(float(avg_duration), 1) if avg_duration is not None else None,
        leads_by_status=await by(Lead.status),
        leads_by_card=await by(Lead.card_slug),
        leads_by_type=await by(Lead.lead_type),
    )
