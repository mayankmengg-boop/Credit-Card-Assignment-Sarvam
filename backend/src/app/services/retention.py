"""Retention purge (FR-DATA-3, docs/database/data-model.md "Retention").

Conversation content older than RETENTION_DAYS is hard-deleted: transcript turns, trace events and the
needs profile. Session metadata (status, timings, usage, recommended card) and leads are kept, and the
session is stamped with transcript_purged_at so the admin UI can say why the transcript is gone.
"""

from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import TERMINAL_SESSION_STATUSES, CallSession, NeedsProfile, TraceEvent, TranscriptTurn

log = structlog.get_logger()
PURGE_INTERVAL_SECONDS = 3600


async def purge_expired_conversations(db: AsyncSession, now: datetime | None = None) -> int:
    """Returns the number of sessions purged. Idempotent; safe to run concurrently with live calls."""
    now = now or datetime.now(UTC)
    cutoff = now - timedelta(days=get_settings().retention_days)
    due = (
        select(CallSession.id)
        .where(
            CallSession.created_at < cutoff,
            CallSession.transcript_purged_at.is_(None),
            CallSession.status.in_(TERMINAL_SESSION_STATUSES),
        )
        .scalar_subquery()
    )
    turns = await db.execute(delete(TranscriptTurn).where(TranscriptTurn.session_id.in_(due)))
    events = await db.execute(delete(TraceEvent).where(TraceEvent.session_id.in_(due)))
    profiles = await db.execute(delete(NeedsProfile).where(NeedsProfile.session_id.in_(due)))
    stamped = await db.execute(
        update(CallSession).where(CallSession.id.in_(due)).values(transcript_purged_at=now)
    )
    await db.commit()
    purged = int(stamped.rowcount or 0)  # type: ignore[attr-defined]
    if purged:
        log.info(
            "retention_purge",
            sessions=purged,
            transcript_turns=int(turns.rowcount or 0),  # type: ignore[attr-defined]
            trace_events=int(events.rowcount or 0),  # type: ignore[attr-defined]
            needs_profiles=int(profiles.rowcount or 0),  # type: ignore[attr-defined]
            cutoff=cutoff.isoformat(),
        )
    return purged
