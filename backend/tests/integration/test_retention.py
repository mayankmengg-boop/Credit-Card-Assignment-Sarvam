from datetime import UTC, datetime, timedelta

from httpx import AsyncClient
from sqlalchemy import func, select

from app.core.db import get_sessionmaker
from app.models import CallSession, Lead, NeedsProfile, TraceEvent, TranscriptTurn
from app.services.retention import purge_expired_conversations
from tests.conftest import INTERNAL_HEADERS, register

H = INTERNAL_HEADERS


async def _finished_call(client: AsyncClient, with_lead: bool) -> str:
    sid = str((await client.post("/api/v1/call-sessions")).json()["session_id"])
    await client.post(f"/internal/v1/sessions/{sid}/status", headers=H, json={"status": "active"})
    await client.patch(f"/internal/v1/sessions/{sid}/profile", headers=H, json={"age": 30, "city": "Pune"})
    now = datetime.now(UTC).isoformat()
    await client.post(
        f"/internal/v1/sessions/{sid}/events",
        headers=H,
        json={
            "transcript": [{"seq": 0, "speaker": "user", "text": "hello", "occurred_at": now}],
            "trace": [{"seq": 0, "type": "tool_call", "name": "x", "payload": {}, "occurred_at": now}],
        },
    )
    if with_lead:
        r = await client.post(
            f"/internal/v1/sessions/{sid}/leads",
            headers=H,
            json={
                "lead_type": "application",
                "card_slug": "spark",
                "full_name": "Priya Sharma",
                "phone": "9876543210",
                "city": "Pune",
                "consent_confirmed": True,
                "summary": "Student, wants Spark FD-backed card.",
            },
        )
        assert r.status_code == 201
    await client.post(f"/internal/v1/sessions/{sid}/status", headers=H, json={"status": "ended"})
    return sid


async def _age(sid: str, days: int) -> None:
    async with get_sessionmaker()() as db:
        s = await db.get(CallSession, sid)
        assert s is not None
        shift = timedelta(days=days)
        s.created_at -= shift
        s.started_at = s.started_at - shift if s.started_at else None
        s.ended_at = s.ended_at - shift if s.ended_at else None
        await db.commit()


async def _count(model: type, sid: str) -> int:
    async with get_sessionmaker()() as db:
        return int(
            await db.scalar(select(func.count()).select_from(model).where(model.session_id == sid)) or 0
        )  # type: ignore[attr-defined]


async def test_purge_deletes_old_content_and_keeps_metadata_and_leads(client: AsyncClient) -> None:
    await register(client, email="admin@nivarabank.in", name="Asha Admin")
    old = await _finished_call(client, with_lead=True)
    await client.post(f"/api/v1/call-sessions/{old}/end")
    recent = await _finished_call(client, with_lead=False)
    await _age(old, 31)
    await _age(recent, 29)

    async with get_sessionmaker()() as db:
        assert await purge_expired_conversations(db) == 1

    for model in (TranscriptTurn, TraceEvent, NeedsProfile):
        assert await _count(model, old) == 0, model
        assert await _count(model, recent) == 1, model

    async with get_sessionmaker()() as db:
        s = await db.get(CallSession, old)
        assert s is not None and s.transcript_purged_at is not None
        assert s.status == "ended" and s.started_at is not None  # metadata kept
        lead = await db.scalar(select(Lead))
        assert lead is not None and str(lead.session_id) == old  # lead kept, still linked
        assert (await db.get(CallSession, recent)).transcript_purged_at is None  # type: ignore[union-attr]

    # Admin views reflect the purge (J11).
    detail = (await client.get(f"/api/v1/admin/sessions/{old}")).json()
    assert detail["transcript_purged_at"] and detail["transcript"] == [] and detail["profile"] is None
    lead_out = (await client.get(f"/api/v1/admin/leads/{lead.id}")).json()
    assert lead_out["session_transcript_available"] is False

    async with get_sessionmaker()() as db:  # idempotent
        assert await purge_expired_conversations(db) == 0


async def test_purge_skips_open_sessions(client: AsyncClient) -> None:
    await register(client)
    sid = str((await client.post("/api/v1/call-sessions")).json()["session_id"])
    await client.post(f"/internal/v1/sessions/{sid}/status", headers=H, json={"status": "active"})
    await _age(sid, 40)
    async with get_sessionmaker()() as db:
        assert await purge_expired_conversations(db) == 0
