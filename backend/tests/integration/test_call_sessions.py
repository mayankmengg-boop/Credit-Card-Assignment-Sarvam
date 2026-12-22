import uuid
from datetime import UTC, datetime, timedelta

import jwt
from httpx import AsyncClient
from sqlalchemy import update

from app.core.db import get_sessionmaker
from app.models import CallSession
from tests.conftest import INTERNAL_HEADERS, register


async def _start(client: AsyncClient) -> dict[str, object]:
    r = await client.post("/api/v1/call-sessions")
    assert r.status_code == 201, r.text
    data: dict[str, object] = r.json()
    return data


async def test_create_session_returns_room_scoped_token_with_dispatch(client: AsyncClient) -> None:
    await register(client)
    data = await _start(client)
    claims = jwt.decode(str(data["token"]), options={"verify_signature": False})
    assert claims["video"]["room"] == data["room_name"] == f"call-{data['session_id']}"
    assert claims["video"]["canPublishSources"] == ["microphone"]
    dispatch = claims["roomConfig"]["agents"][0]
    assert dispatch["agentName"] == "nivara-sales" and str(data["session_id"]) in dispatch["metadata"]
    assert data["max_duration_seconds"] == 600


async def test_requires_login(client: AsyncClient) -> None:
    assert (await client.post("/api/v1/call-sessions")).status_code == 401


async def test_one_open_session_per_user(client: AsyncClient) -> None:
    await register(client)
    first = await _start(client)
    r = await client.post("/api/v1/call-sessions")
    assert r.status_code == 409 and r.json()["code"] == "session_already_active"
    assert r.json()["session_id"] == first["session_id"]
    # ending it frees the slot
    assert (await client.post(f"/api/v1/call-sessions/{first['session_id']}/end")).json()["status"] == "ended"
    await _start(client)


async def test_daily_limit(client: AsyncClient) -> None:
    await register(client)
    for _ in range(10):
        s = await _start(client)
        await client.post(f"/api/v1/call-sessions/{s['session_id']}/end")
    r = await client.post("/api/v1/call-sessions")
    assert r.status_code == 429 and r.json()["code"] == "daily_call_limit_reached"


async def test_stale_created_session_expires_and_frees_slot(client: AsyncClient) -> None:
    await register(client)
    s = await _start(client)
    async with get_sessionmaker()() as db:
        await db.execute(
            update(CallSession)
            .where(CallSession.id == uuid.UUID(str(s["session_id"])))
            .values(created_at=datetime.now(UTC) - timedelta(minutes=5))
        )
        await db.commit()
    await _start(client)  # sweep expired the stale one
    listing = (await client.get("/api/v1/call-sessions")).json()
    assert listing["total"] == 2 and {i["status"] for i in listing["items"]} == {"created", "expired"}


async def test_cannot_end_someone_elses_session(client: AsyncClient) -> None:
    await register(client)
    s = await _start(client)
    await client.post("/api/v1/auth/logout")
    await register(client, email="other@example.com")
    r = await client.post(f"/api/v1/call-sessions/{s['session_id']}/end")
    assert r.status_code == 404


async def test_agent_lifecycle_events_and_redaction(client: AsyncClient) -> None:
    await register(client)
    sid = (await _start(client))["session_id"]
    base = f"/internal/v1/sessions/{sid}"

    assert (await client.get(f"{base}/context")).status_code == 401  # internal token required
    ctx = (await client.get(f"{base}/context", headers=INTERNAL_HEADERS)).json()
    assert ctx["user_first_name"] == "Priya" and ctx["status"] == "created"

    # events before active are rejected
    now = datetime.now(UTC).isoformat()
    batch = {
        "transcript": [{"seq": 0, "speaker": "user", "text": "my PAN is ABCDE1234F", "occurred_at": now}],
        "trace": [
            {
                "seq": 0,
                "type": "tool_call",
                "name": "search_knowledge_base",
                "payload": {"query": "aadhaar 2345 6789 0123"},
                "occurred_at": now,
            }
        ],
    }
    assert (await client.post(f"{base}/events", json=batch, headers=INTERNAL_HEADERS)).status_code == 409

    r = await client.post(
        f"{base}/status", json={"status": "active", "model": "gpt-realtime"}, headers=INTERNAL_HEADERS
    )
    assert r.status_code == 200 and r.json()["status"] == "active"

    r = await client.post(f"{base}/events", json=batch, headers=INTERNAL_HEADERS)
    assert r.status_code == 202 and r.json() == {"accepted": 2, "duplicates": 0}
    r = await client.post(f"{base}/events", json=batch, headers=INTERNAL_HEADERS)  # idempotent retry
    assert r.json() == {"accepted": 0, "duplicates": 2}

    # user hangs up first; agent's later 'ended' keeps user_hangup but records usage; late flush in grace
    await client.post(f"/api/v1/call-sessions/{sid}/end")
    r = await client.post(
        f"{base}/status",
        headers=INTERNAL_HEADERS,
        json={"status": "ended", "end_reason": "disconnect", "usage": {"duration_seconds": 42}},
    )
    assert r.json()["end_reason"] == "user_hangup"
    late = {"transcript": [{"seq": 1, "speaker": "agent", "text": "Goodbye!", "occurred_at": now}]}
    assert (await client.post(f"{base}/events", json=late, headers=INTERNAL_HEADERS)).status_code == 202

    async with get_sessionmaker()() as db:
        from sqlalchemy import select

        from app.models import TraceEvent, TranscriptTurn

        turns = list(await db.scalars(select(TranscriptTurn.text).order_by(TranscriptTurn.seq)))
        payload = await db.scalar(select(TraceEvent.payload))
        session = await db.get(CallSession, uuid.UUID(str(sid)))
    assert turns == ["my PAN is [REDACTED:pan]", "Goodbye!"]
    assert payload == {"query": "aadhaar [REDACTED:aadhaar]"}
    assert session is not None and session.usage and session.usage["duration_seconds"] == 42


async def test_kb_search_grounded_and_threshold(client: AsyncClient) -> None:
    r = await client.post(
        "/internal/v1/kb/search", headers=INTERNAL_HEADERS, json={"query": "What is the late payment fee?"}
    )
    body = r.json()
    assert r.status_code == 200 and not body["below_threshold"]
    # Fake bag-of-words embedder: check retrieval + threshold plumbing; ranking quality is the eval's job.
    assert "fees-late-payment" in [i["id"] for i in body["items"]]
    assert all(i["score"] >= 0.35 for i in body["items"])

    r = await client.post(
        "/internal/v1/kb/search", headers=INTERNAL_HEADERS, json={"query": "zebra quantum blockchain llama"}
    )
    assert r.json() == {"items": [], "below_threshold": True}


async def test_readyz(client: AsyncClient) -> None:
    r = await client.get("/readyz")
    assert r.status_code == 200 and r.json()["status"] == "ok" and r.json()["cards"] == 5
