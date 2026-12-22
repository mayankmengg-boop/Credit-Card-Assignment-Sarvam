import uuid

from httpx import AsyncClient

from app.core.db import get_sessionmaker
from app.models import CallSession
from tests.conftest import INTERNAL_HEADERS, register

H = INTERNAL_HEADERS


async def _active_session(client: AsyncClient) -> str:
    await register(client)
    sid = str((await client.post("/api/v1/call-sessions")).json()["session_id"])
    r = await client.post(f"/internal/v1/sessions/{sid}/status", json={"status": "active"}, headers=H)
    assert r.status_code == 200
    return sid


# ---------------- public catalog ----------------


async def test_cards_require_login(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/cards")).status_code == 401


async def test_list_and_get_cards(client: AsyncClient) -> None:
    await register(client)
    items = (await client.get("/api/v1/cards")).json()["items"]
    assert [c["slug"] for c in items] == ["spark", "cashback-plus", "everyday", "voyager", "signature"]
    voyager = (await client.get("/api/v1/cards/voyager")).json()
    assert voyager["annual_fee_inr"] == 2999 and voyager["fee_waiver_spend_inr"] == 400000
    assert voyager["finance_charge_monthly_pct"] == 3.75 and voyager["fees_exclude_gst"] is True
    assert (await client.get("/api/v1/cards/platinum-x")).status_code == 404
    assert (await client.get("/api/v1/cards/BAD_SLUG!")).status_code == 422


async def test_internal_cards_same_shape(client: AsyncClient) -> None:
    r = await client.get("/internal/v1/cards", headers=H)
    assert r.status_code == 200 and len(r.json()["items"]) == 5
    assert (await client.get("/internal/v1/cards")).status_code == 401


# ---------------- profile merge ----------------


async def test_profile_patch_merges_and_clears(client: AsyncClient) -> None:
    sid = await _active_session(client)
    url = f"/internal/v1/sessions/{sid}/profile"
    r = await client.patch(
        url,
        headers=H,
        json={
            "employment_type": "salaried",
            "annual_income_inr": 900000,
            "spend_categories": ["fuel", "fuel", "groceries"],
        },
    )
    assert r.status_code == 200
    assert r.json()["spend_categories"] == ["fuel", "groceries"]  # de-duplicated

    r = await client.patch(url, headers=H, json={"age": 31, "annual_income_inr": None})  # absent keeps
    body = r.json()
    assert body["employment_type"] == "salaried" and body["age"] == 31 and body["annual_income_inr"] is None


async def test_profile_validation_and_redaction(client: AsyncClient) -> None:
    sid = await _active_session(client)
    url = f"/internal/v1/sessions/{sid}/profile"
    r = await client.patch(url, headers=H, json={"age": 12, "cibil_band": "900"})
    assert r.status_code == 422 and {e["field"] for e in r.json()["errors"]} == {"age", "cibil_band"}
    r = await client.patch(url, headers=H, json={"primary_goal": "my PAN is ABCDE1234F, want lounges"})
    assert r.json()["primary_goal"] == "my PAN is [REDACTED:pan], want lounges"


async def test_profile_rejected_when_session_not_active(client: AsyncClient) -> None:
    await register(client)
    sid = (await client.post("/api/v1/call-sessions")).json()["session_id"]  # still 'created'
    r = await client.patch(f"/internal/v1/sessions/{sid}/profile", headers=H, json={"age": 30})
    assert r.status_code == 409 and r.json()["code"] == "session_not_active"


# ---------------- recommendation & eligibility ----------------


async def test_recommendation_uses_profile_and_records_card(client: AsyncClient) -> None:
    sid = await _active_session(client)
    await client.patch(
        f"/internal/v1/sessions/{sid}/profile",
        headers=H,
        json={
            "employment_type": "salaried",
            "annual_income_inr": 1800000,
            "age": 34,
            "cibil_band": "750_plus",
            "spend_categories": ["travel_international"],
            "travel_frequency": "few_times_year",
        },
    )
    r = await client.post(f"/internal/v1/sessions/{sid}/recommendations", headers=H, json={})
    assert r.status_code == 200
    body = r.json()
    assert body["items"][0]["slug"] == "voyager" and body["missing_profile_fields"] == []
    async with get_sessionmaker()() as db:
        session = await db.get(CallSession, uuid.UUID(sid))
    assert session is not None and session.recommended_card_slug == "voyager"
    # body is optional
    assert (await client.post(f"/internal/v1/sessions/{sid}/recommendations", headers=H)).status_code == 200


async def test_eligibility_endpoint(client: AsyncClient) -> None:
    sid = await _active_session(client)
    url = f"/internal/v1/sessions/{sid}/eligibility"
    r = await client.post(url, headers=H, json={"card_slug": "voyager"})
    assert r.json()["status"] == "insufficient_info"  # empty profile
    await client.patch(
        f"/internal/v1/sessions/{sid}/profile",
        headers=H,
        json={"employment_type": "salaried", "annual_income_inr": 250000, "age": 30, "cibil_band": "lt_650"},
    )
    body = (await client.post(url, headers=H, json={"card_slug": "signature"})).json()
    assert body["status"] == "likely_ineligible" and body["alternatives"] == ["spark"]
    r = await client.post(url, headers=H, json={"card_slug": "platinum-x"})
    assert r.status_code == 422 and r.json()["code"] == "unknown_card"
