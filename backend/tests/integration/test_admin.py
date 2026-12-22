import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from httpx import AsyncClient

from tests.conftest import INTERNAL_HEADERS, register

H = INTERNAL_HEADERS
ADMIN = "admin@nivarabank.in"


def _lead(**over: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "lead_type": "application",
        "card_slug": "voyager",
        "full_name": "Rahul Verma",
        "phone": "9123456789",
        "city": "Bengaluru",
        "consent_confirmed": True,
        "summary": "Frequent flyer, 18 lakh salary; wants Voyager for lounges.",
    }
    body.update(over)
    return body


async def _customer_call_with_lead(client: AsyncClient) -> tuple[str, str]:
    """A customer finishes a call with a transcript, a trace and one lead. Returns (sid, lead_id)."""
    await register(client, email="rahul@example.com", name="Rahul Verma")
    sid = str((await client.post("/api/v1/call-sessions")).json()["session_id"])
    await client.post(f"/internal/v1/sessions/{sid}/status", headers=H, json={"status": "active"})
    await client.patch(f"/internal/v1/sessions/{sid}/profile", headers=H, json={"annual_income_inr": 1800000})
    now = datetime.now(UTC).isoformat()
    await client.post(
        f"/internal/v1/sessions/{sid}/events",
        headers=H,
        json={
            "transcript": [
                {
                    "seq": 0,
                    "speaker": "agent",
                    "text": "Hi Rahul, I'm Aria, an AI assistant.",
                    "occurred_at": now,
                },
                {"seq": 1, "speaker": "user", "text": "I fly abroad a lot.", "occurred_at": now},
            ],
            "trace": [
                {"seq": 0, "type": "tool_call", "name": "recommend_cards", "payload": {}, "occurred_at": now}
            ],
        },
    )
    lead = (await client.post(f"/internal/v1/sessions/{sid}/leads", headers=H, json=_lead())).json()
    await client.post(
        f"/internal/v1/sessions/{sid}/status",
        headers=H,
        json={"status": "ended", "end_reason": "agent_end", "usage": {"duration_seconds": 120}},
    )
    await client.post("/api/v1/auth/logout")
    return sid, str(lead["id"])


async def _as_admin(client: AsyncClient) -> None:
    await register(client, email=ADMIN, name="Asha Admin")


async def test_admin_routes_401_when_signed_out_and_403_for_customer(client: AsyncClient) -> None:
    paths = ["/stats", "/leads", f"/leads/{uuid.uuid4()}", "/sessions", f"/sessions/{uuid.uuid4()}", "/users"]
    for p in paths:
        assert (await client.get(f"/api/v1/admin{p}")).status_code == 401
    await register(client)
    for p in paths:
        r = await client.get(f"/api/v1/admin{p}")
        assert r.status_code == 403 and r.json()["code"] == "forbidden", p
    r = await client.patch(f"/api/v1/admin/leads/{uuid.uuid4()}", json={"status": "contacted"})
    assert r.status_code == 403


async def test_leads_list_filters_search_and_detail(client: AsyncClient) -> None:
    sid, lead_id = await _customer_call_with_lead(client)
    await _as_admin(client)

    page = (await client.get("/api/v1/admin/leads")).json()
    assert page["total"] == 1 and page["page"] == 1
    item = page["items"][0]
    assert item["card_name"] == "Nivara Voyager" and item["user_email"] == "rahul@example.com"
    assert item["annual_income_inr"] == 1800000 and item["session_transcript_available"] is True

    for query, expected in [
        ("status=new", 1),
        ("status=closed", 0),
        ("lead_type=callback", 0),
        ("card_slug=voyager", 1),
        ("card_slug=spark", 0),
        ("q=rahul", 1),
        ("q=56789", 1),
        ("q=nobody", 0),
        (f"created_from={(datetime.now(UTC) + timedelta(hours=1)).isoformat().replace('+', '%2B')}", 0),
    ]:
        assert (await client.get(f"/api/v1/admin/leads?{query}")).json()["total"] == expected, query
    assert (await client.get("/api/v1/admin/leads?status=bogus")).status_code == 422
    assert (await client.get("/api/v1/admin/leads?q=x")).status_code == 422  # min 2 chars

    detail = (await client.get(f"/api/v1/admin/leads/{lead_id}")).json()
    assert detail["session_id"] == sid and detail["consent_text_version"] == "v1"
    assert (await client.get(f"/api/v1/admin/leads/{uuid.uuid4()}")).status_code == 404


async def test_lead_status_transitions_and_notes(client: AsyncClient) -> None:
    _, lead_id = await _customer_call_with_lead(client)
    await _as_admin(client)
    url = f"/api/v1/admin/leads/{lead_id}"

    r = await client.patch(url, json={"status": "converted"})
    assert r.status_code == 409 and r.json()["code"] == "invalid_status_transition"
    assert r.json()["allowed"] == ["closed", "contacted"]

    r = await client.patch(url, json={"status": "contacted", "admin_notes": "Called, PAN ABCDE1234F noted"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "contacted" and body["status_changed_at"] is not None
    assert body["admin_notes"] == "Called, PAN [REDACTED:pan] noted"

    assert (await client.patch(url, json={"status": "converted"})).json()["status"] == "converted"
    assert (await client.patch(url, json={"status": "closed"})).status_code == 409  # terminal
    assert (await client.patch(url, json={"admin_notes": None})).json()["admin_notes"] is None
    assert (await client.patch(url, json={})).status_code == 422
    assert (await client.patch(url, json={"status": "contacted", "x": 1})).status_code == 422


async def test_sessions_list_and_detail(client: AsyncClient) -> None:
    sid, _ = await _customer_call_with_lead(client)
    await _as_admin(client)

    page = (await client.get("/api/v1/admin/sessions")).json()
    assert page["total"] == 1
    row = page["items"][0]
    assert row["id"] == sid and row["lead_count"] == 1 and row["user_email"] == "rahul@example.com"
    assert row["status"] == "ended" and row["end_reason"] == "agent_end"
    assert (await client.get("/api/v1/admin/sessions?status=active")).json()["total"] == 0
    assert (await client.get(f"/api/v1/admin/sessions?user_id={row['user_id']}")).json()["total"] == 1
    assert (await client.get(f"/api/v1/admin/sessions?user_id={uuid.uuid4()}")).json()["total"] == 0

    detail = (await client.get(f"/api/v1/admin/sessions/{sid}")).json()
    assert [t["speaker"] for t in detail["transcript"]] == ["agent", "user"]
    assert detail["trace"][0]["name"] == "recommend_cards"
    assert detail["profile"]["annual_income_inr"] == 1800000
    assert detail["usage"]["duration_seconds"] == 120
    assert len(detail["leads"]) == 1 and detail["leads"][0]["lead_type"] == "application"
    assert (await client.get(f"/api/v1/admin/sessions/{uuid.uuid4()}")).status_code == 404


async def test_users_list_and_stats(client: AsyncClient) -> None:
    await _customer_call_with_lead(client)
    await _as_admin(client)

    users = (await client.get("/api/v1/admin/users")).json()
    assert users["total"] == 2
    rahul = next(u for u in users["items"] if u["email"] == "rahul@example.com")
    assert (
        rahul["session_count"] == 1 and rahul["lead_count"] == 1 and rahul["auth_providers"] == ["password"]
    )
    assert rahul["role"] == "customer"
    assert (await client.get("/api/v1/admin/users?q=asha")).json()["total"] == 1

    stats = (await client.get("/api/v1/admin/stats")).json()
    assert stats["sessions_today"] == 1 and stats["sessions_last_7d"] == 1
    assert stats["avg_duration_seconds_7d"] is not None
    assert stats["leads_by_status"] == {"new": 1}
    assert stats["leads_by_card"] == {"voyager": 1}
    assert stats["leads_by_type"] == {"application": 1}
