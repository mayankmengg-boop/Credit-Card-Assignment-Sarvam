from datetime import UTC, datetime, timedelta
from typing import Any

from httpx import AsyncClient
from sqlalchemy import select

from app.core.db import get_sessionmaker
from app.models import CallSession, Lead
from app.services import lead_rules
from tests.conftest import INTERNAL_HEADERS, register

H = INTERNAL_HEADERS


async def _active_session(client: AsyncClient, email: str = "priya@example.com") -> str:
    await register(client, email=email)
    sid = str((await client.post("/api/v1/call-sessions")).json()["session_id"])
    r = await client.post(f"/internal/v1/sessions/{sid}/status", json={"status": "active"}, headers=H)
    assert r.status_code == 200
    return sid


def _application(**over: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "lead_type": "application",
        "card_slug": "cashback-plus",
        "full_name": "Priya Sharma",
        "phone": "98765 43210",
        "city": "Pune",
        "consent_confirmed": True,
        "summary": "Salaried, about 6 lakh a year, shops online mostly; wants Cashback+.",
    }
    body.update(over)
    return body


def _valid_window() -> dict[str, str]:
    w = lead_rules.suggest_windows(None, timedelta(hours=1), datetime.now(UTC))[0]
    return {"start": w.start.isoformat(), "end": w.end.isoformat()}


async def test_application_lead_created_with_profile_snapshot(client: AsyncClient) -> None:
    sid = await _active_session(client)
    await client.patch(
        f"/internal/v1/sessions/{sid}/profile",
        headers=H,
        json={"employment_type": "salaried", "annual_income_inr": 600000},
    )
    r = await client.post(f"/internal/v1/sessions/{sid}/leads", headers=H, json=_application())
    assert r.status_code == 201, r.text
    body = r.json()
    assert lead_rules.REFERENCE_PATTERN.match(body["reference"])
    assert body["outcome"] == "created" and body["status"] == "new"
    assert "within 2 working days" in body["next_steps"] and "3210" in body["next_steps"]

    async with get_sessionmaker()() as db:
        lead = await db.scalar(select(Lead))
        assert lead is not None
        assert lead.phone_e164 == "+919876543210"
        assert lead.email == "priya@example.com"  # defaults to the account email
        assert lead.employment_type == "salaried" and lead.annual_income_inr == 600000
        assert lead.consent_contact is True and lead.consent_text_version == "v1"
        assert str(lead.session_id) == sid


async def test_dedupe_updates_open_lead_same_type_and_card(client: AsyncClient) -> None:
    sid = await _active_session(client)
    url = f"/internal/v1/sessions/{sid}/leads"
    first = (await client.post(url, headers=H, json=_application())).json()
    r = await client.post(url, headers=H, json=_application(city="Mumbai", phone="+91 91234 56789"))
    assert r.status_code == 200
    assert r.json()["outcome"] == "updated" and r.json()["reference"] == first["reference"]

    other = await client.post(url, headers=H, json=_application(card_slug="voyager"))
    assert other.status_code == 201 and other.json()["reference"] != first["reference"]

    async with get_sessionmaker()() as db:
        leads = list(await db.scalars(select(Lead).order_by(Lead.created_at)))
    assert len(leads) == 2
    assert leads[0].city == "Mumbai" and leads[0].phone_e164 == "+919123456789"


async def test_closed_lead_does_not_block_a_new_one(client: AsyncClient) -> None:
    sid = await _active_session(client)
    url = f"/internal/v1/sessions/{sid}/leads"
    first = (await client.post(url, headers=H, json=_application())).json()
    async with get_sessionmaker()() as db:
        lead = await db.get(Lead, first["id"])
        assert lead is not None
        lead.status = "closed"
        await db.commit()
    again = await client.post(url, headers=H, json=_application())
    assert again.status_code == 201 and again.json()["reference"] != first["reference"]


async def test_consent_required(client: AsyncClient) -> None:
    sid = await _active_session(client)
    r = await client.post(
        f"/internal/v1/sessions/{sid}/leads", headers=H, json=_application(consent_confirmed=False)
    )
    assert r.status_code == 422 and r.json()["code"] == "consent_required"
    async with get_sessionmaker()() as db:
        assert await db.scalar(select(Lead)) is None


async def test_invalid_phone_and_unknown_card(client: AsyncClient) -> None:
    sid = await _active_session(client)
    url = f"/internal/v1/sessions/{sid}/leads"
    r = await client.post(url, headers=H, json=_application(phone="12345"))
    assert r.status_code == 422 and r.json()["code"] == "invalid_phone"
    r = await client.post(url, headers=H, json=_application(card_slug="platinum-x"))
    assert r.status_code == 422 and r.json()["code"] == "unknown_card"


async def test_type_rules_are_validation_errors(client: AsyncClient) -> None:
    sid = await _active_session(client)
    url = f"/internal/v1/sessions/{sid}/leads"
    r = await client.post(url, headers=H, json=_application(card_slug=None))
    assert r.status_code == 422 and r.json()["code"] == "validation_error"
    r = await client.post(url, headers=H, json=_application(lead_type="callback", card_slug=None))
    assert r.status_code == 422 and r.json()["code"] == "validation_error"
    r = await client.post(url, headers=H, json=_application(extra_field=1))
    assert r.status_code == 422


async def test_callback_lead_valid_window(client: AsyncClient) -> None:
    sid = await _active_session(client)
    window = _valid_window()
    r = await client.post(
        f"/internal/v1/sessions/{sid}/leads",
        headers=H,
        json=_application(lead_type="callback", card_slug=None, callback_window=window),
    )
    assert r.status_code == 201, r.text
    assert "between" in r.json()["next_steps"] and "IST" in r.json()["next_steps"]


async def test_callback_invalid_window_returns_suggestions(client: AsyncClient) -> None:
    sid = await _active_session(client)
    now_ist = datetime.now(lead_rules.IST)
    days_to_sunday = (6 - now_ist.weekday()) % 7 or 7
    sunday_10pm = (now_ist + timedelta(days=days_to_sunday)).replace(
        hour=22, minute=0, second=0, microsecond=0
    )
    r = await client.post(
        f"/internal/v1/sessions/{sid}/leads",
        headers=H,
        json=_application(
            lead_type="callback",
            card_slug=None,
            callback_window={
                "start": sunday_10pm.isoformat(),
                "end": (sunday_10pm + timedelta(hours=1)).isoformat(),
            },
        ),
    )
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "invalid_callback_window" and "Sundays" in body["detail"]
    assert len(body["suggested_windows"]) == 3
    for w in body["suggested_windows"]:
        start, end = datetime.fromisoformat(w["start"]), datetime.fromisoformat(w["end"])
        assert lead_rules.window_problems(start, end, datetime.now(UTC)) == []

    # Taking a suggestion succeeds.
    r = await client.post(
        f"/internal/v1/sessions/{sid}/leads",
        headers=H,
        json=_application(lead_type="callback", card_slug=None, callback_window=body["suggested_windows"][0]),
    )
    assert r.status_code == 201


async def test_lead_redacts_and_requires_active_session(client: AsyncClient) -> None:
    sid = await _active_session(client)
    url = f"/internal/v1/sessions/{sid}/leads"
    r = await client.post(
        url,
        headers=H,
        json=_application(summary="Wants Cashback+. Shared Aadhaar 2345 6789 0123 by mistake."),
    )
    assert r.status_code == 201
    async with get_sessionmaker()() as db:
        lead = await db.scalar(select(Lead))
        assert lead is not None and "[REDACTED:aadhaar]" in lead.summary and "2345" not in lead.summary

    await client.post(f"/internal/v1/sessions/{sid}/status", headers=H, json={"status": "ended"})
    async with get_sessionmaker()() as db:  # push ended_at past the late-flush grace
        s = await db.get(CallSession, sid)
        assert s is not None
        s.started_at = datetime.now(UTC) - timedelta(minutes=10)
        s.ended_at = datetime.now(UTC) - timedelta(minutes=5)
        await db.commit()
    r = await client.post(url, headers=H, json=_application(card_slug="voyager"))
    assert r.status_code == 409 and r.json()["code"] == "session_not_active"


async def test_leads_endpoint_requires_internal_token(client: AsyncClient) -> None:
    sid = await _active_session(client)
    r = await client.post(f"/internal/v1/sessions/{sid}/leads", json=_application())
    assert r.status_code == 401
