"""Call-session lifecycle (docs/domain-model.md) and transcript/trace ingestion."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.integrations.livekit_tokens import mint_join_token
from app.models import (
    OPEN_SESSION_STATUSES,
    TERMINAL_SESSION_STATUSES,
    CallSession,
    TraceEvent,
    TranscriptTurn,
    User,
)
from app.schemas import (
    AgentSessionContext,
    CallSessionCreated,
    EventBatch,
    EventBatchResult,
    SessionStatusUpdate,
)
from app.services.redaction import redact_json, redact_text

log = structlog.get_logger()
IST = ZoneInfo("Asia/Kolkata")
_MAX_PAYLOAD_CHARS = 32_000


def ist_day_start(now: datetime) -> datetime:
    local = now.astimezone(IST)
    return local.replace(hour=0, minute=0, second=0, microsecond=0)


def first_name(full_name: str) -> str:
    return full_name.split()[0] if full_name.split() else full_name


# ---------------- sweeps ----------------


async def sweep_stale_sessions(db: AsyncSession, user_id: uuid.UUID | None = None) -> int:
    """created > join timeout → expired; active > max + 2 min → failed (agent died). Returns rows changed."""
    s = get_settings()
    now = datetime.now(UTC)
    scope = [CallSession.user_id == user_id] if user_id else []
    expired = await db.execute(
        update(CallSession)
        .where(
            CallSession.status == "created",
            CallSession.created_at < now - timedelta(seconds=s.session_join_timeout_seconds),
            *scope,
        )
        .values(status="expired", end_reason="expired", ended_at=now)
    )
    failed = await db.execute(
        update(CallSession)
        .where(
            CallSession.status == "active",
            CallSession.started_at < now - timedelta(seconds=s.call_max_seconds + 120),
            *scope,
        )
        .values(status="failed", end_reason="error", ended_at=now)
    )
    await db.commit()
    changed = int(expired.rowcount or 0) + int(failed.rowcount or 0)  # type: ignore[attr-defined]
    if changed:
        log.info("sessions_swept", changed=changed)
    return changed


# ---------------- customer-facing ----------------


async def create_session(db: AsyncSession, user: User) -> CallSessionCreated:
    s = get_settings()
    await sweep_stale_sessions(db, user.id)
    now = datetime.now(UTC)

    open_session = await db.scalar(
        select(CallSession.id).where(
            CallSession.user_id == user.id, CallSession.status.in_(OPEN_SESSION_STATUSES)
        )
    )
    if open_session:
        raise AppError(
            409,
            "session_already_active",
            f"You already have a call in progress ({open_session}).",
            extra={"session_id": str(open_session)},
        )

    today_count = await db.scalar(
        select(func.count())
        .select_from(CallSession)
        .where(CallSession.user_id == user.id, CallSession.created_at >= ist_day_start(now))
    )
    if (today_count or 0) >= s.calls_per_day:
        reset = ist_day_start(now) + timedelta(days=1)
        raise AppError(
            429,
            "daily_call_limit_reached",
            f"Daily limit of {s.calls_per_day} calls reached. Resets at {reset.isoformat()}.",
            extra={"resets_at": reset.isoformat()},
        )

    session_id = uuid.uuid4()
    session = CallSession(id=session_id, user_id=user.id, room_name=f"call-{session_id}", status="created")
    db.add(session)
    try:
        await db.commit()
    except IntegrityError as exc:  # concurrent create raced past the check: partial unique index
        await db.rollback()
        raise AppError(409, "session_already_active", "You already have a call in progress.") from exc

    token, expires_at = mint_join_token(
        room_name=session.room_name,
        identity=f"user-{user.id}",
        display_name=first_name(user.full_name),
        session_id=str(session_id),
    )
    log.info("session_created", session_id=str(session_id), user_id=str(user.id))
    return CallSessionCreated(
        session_id=session_id,
        room_name=session.room_name,
        livekit_url=s.livekit_public_url,
        token=token,
        token_expires_at=expires_at,
        max_duration_seconds=s.call_max_seconds,
    )


async def get_owned_session(db: AsyncSession, session_id: uuid.UUID, user_id: uuid.UUID) -> CallSession:
    session = await db.get(CallSession, session_id)
    if session is None or session.user_id != user_id:
        raise AppError(404, "not_found", "Call session not found.")
    return session


async def end_session_by_user(db: AsyncSession, session_id: uuid.UUID, user_id: uuid.UUID) -> CallSession:
    session = await get_owned_session(db, session_id, user_id)
    if session.status not in TERMINAL_SESSION_STATUSES:
        session.status = "ended"
        session.end_reason = "user_hangup"
        session.ended_at = datetime.now(UTC)
        await db.commit()
        log.info("session_ended", session_id=str(session_id), reason="user_hangup")
    return session


async def list_user_sessions(
    db: AsyncSession, user_id: uuid.UUID, page: int, page_size: int
) -> tuple[int, list[CallSession]]:
    total = await db.scalar(
        select(func.count()).select_from(CallSession).where(CallSession.user_id == user_id)
    )
    rows = await db.scalars(
        select(CallSession)
        .where(CallSession.user_id == user_id)
        .order_by(CallSession.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return int(total or 0), list(rows)


# ---------------- agent-facing (internal) ----------------


async def _get_session(db: AsyncSession, session_id: uuid.UUID) -> CallSession:
    session = await db.get(CallSession, session_id)
    if session is None:
        raise AppError(404, "not_found", "Call session not found.")
    return session


async def get_agent_context(db: AsyncSession, session_id: uuid.UUID) -> AgentSessionContext:
    s = get_settings()
    session = await _get_session(db, session_id)
    user = await db.get(User, session.user_id)
    assert user is not None
    return AgentSessionContext(
        session_id=session.id,
        status=session.status,
        user_first_name=first_name(user.full_name),
        user_full_name=user.full_name,
        user_email=user.email,
        max_duration_seconds=s.call_max_seconds,
        warning_at_seconds=s.call_warning_minutes * 60,
        consent_text_version=s.consent_text_version,
        now_ist=datetime.now(IST),
    )


async def apply_status_update(
    db: AsyncSession, session_id: uuid.UUID, upd: SessionStatusUpdate
) -> CallSession:
    session = await _get_session(db, session_id)
    now = datetime.now(UTC)
    if upd.model:
        session.model = upd.model
    if upd.voice:
        session.voice = upd.voice
    if upd.prompt_version:
        session.prompt_version = upd.prompt_version
    if upd.usage:
        session.usage = upd.usage.model_dump()

    if upd.status == "active":
        if session.status != "created":
            raise AppError(409, "session_not_active", f"Session is {session.status}; cannot become active.")
        session.status = "active"
        session.started_at = now
    elif session.status in OPEN_SESSION_STATUSES:
        session.status = upd.status
        session.end_reason = upd.end_reason or ("error" if upd.status == "failed" else "agent_end")
        session.ended_at = now
    # else: already terminal (e.g. user hung up first): keep the first end_reason, still record usage.
    await db.commit()
    log.info("session_status", session_id=str(session_id), status=session.status, reason=session.end_reason)
    return session


async def get_writable_session(db: AsyncSession, session_id: uuid.UUID) -> CallSession:
    """Invariant 5: conversation content is written only while active, or within the late-flush grace."""
    s = get_settings()
    session = await _get_session(db, session_id)
    in_grace = (
        session.status in ("ended", "failed")
        and session.ended_at is not None
        and datetime.now(UTC) - session.ended_at <= timedelta(seconds=s.events_grace_seconds)
    )
    if session.status != "active" and not in_grace:
        raise AppError(409, "session_not_active", f"Session is {session.status}; writes not accepted.")
    return session


async def append_events(db: AsyncSession, session_id: uuid.UUID, batch: EventBatch) -> EventBatchResult:
    await get_writable_session(db, session_id)

    accepted = 0
    if batch.transcript:
        rows = [
            {
                "session_id": session_id,
                "seq": t.seq,
                "speaker": t.speaker,
                "text": redact_text(t.text),
                "interrupted": t.interrupted,
                "occurred_at": t.occurred_at,
            }
            for t in batch.transcript
        ]
        res = await db.execute(
            pg_insert(TranscriptTurn)
            .values(rows)
            .on_conflict_do_nothing(index_elements=["session_id", "seq"])
            .returning(TranscriptTurn.id)
        )
        accepted += len(res.all())
    if batch.trace:
        trace_rows: list[dict[str, Any]] = []
        for e in batch.trace:
            payload = redact_json(e.payload)
            if len(str(payload)) > _MAX_PAYLOAD_CHARS:
                payload = {"truncated": True, "preview": str(payload)[:2000]}
            trace_rows.append(
                {
                    "session_id": session_id,
                    "seq": e.seq,
                    "type": e.type,
                    "name": e.name,
                    "payload": payload,
                    "latency_ms": e.latency_ms,
                    "occurred_at": e.occurred_at,
                }
            )
        res = await db.execute(
            pg_insert(TraceEvent)
            .values(trace_rows)
            .on_conflict_do_nothing(index_elements=["session_id", "seq"])
            .returning(TraceEvent.id)
        )
        accepted += len(res.all())
    await db.commit()
    total = len(batch.transcript) + len(batch.trace)
    return EventBatchResult(accepted=accepted, duplicates=total - accepted)
