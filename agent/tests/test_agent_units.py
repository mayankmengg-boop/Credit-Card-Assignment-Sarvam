import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

os.environ.setdefault("INTERNAL_API_TOKEN", "test-internal-token-0123456789")

from livekit.agents import ToolError  # noqa: E402

from nivara_agent.backend_client import BackendClient, BackendError  # noqa: E402
from nivara_agent.prompt import load_prompt  # noqa: E402
from nivara_agent.recorder import EventRecorder  # noqa: E402
from nivara_agent.sales_agent import NivaraSalesAgent  # noqa: E402
from nivara_agent.worker import summarize_usage  # noqa: E402

REPO = Path(__file__).resolve().parents[2]


class FakeBackend:
    """Records posted event batches; can be told to fail."""

    def __init__(self) -> None:
        self.batches: list[dict[str, Any]] = []
        self.fail_with: BackendError | None = None
        self.kb_result: dict[str, Any] = {"items": [], "below_threshold": True}

    async def post_events(
        self, session_id: str, transcript: list[dict[str, Any]], trace: list[dict[str, Any]]
    ) -> dict[str, Any]:
        if self.fail_with:
            raise self.fail_with
        self.batches.append({"transcript": list(transcript), "trace": list(trace)})
        return {"accepted": len(transcript) + len(trace), "duplicates": 0}

    async def kb_search(self, query: str, card_slug: str | None = None, top_k: int = 3) -> dict[str, Any]:
        if self.fail_with:
            raise self.fail_with
        return self.kb_result


# ---------------- recorder ----------------


async def test_recorder_assigns_independent_seqs_and_flushes() -> None:
    fb = FakeBackend()
    rec = EventRecorder(fb, "s1")  # type: ignore[arg-type]
    rec.transcript("user", "hello")
    rec.transcript("agent", "  ")  # blank: ignored
    rec.event("tool_call", "x")
    rec.transcript("agent", "hi there")
    await rec.flush()
    [batch] = fb.batches
    assert [t["seq"] for t in batch["transcript"]] == [0, 1]
    assert [e["seq"] for e in batch["trace"]] == [0]
    await rec.flush()
    assert len(fb.batches) == 1  # nothing left to send


async def test_recorder_keeps_buffer_on_network_error_and_drops_on_409() -> None:
    fb = FakeBackend()
    rec = EventRecorder(fb, "s1")  # type: ignore[arg-type]
    rec.transcript("user", "hello")
    fb.fail_with = BackendError(0, "network_error", "down")
    await rec.flush()
    fb.fail_with = None
    await rec.flush()
    assert fb.batches[0]["transcript"][0]["text"] == "hello"  # retried, same seq

    rec.transcript("user", "again")
    fb.fail_with = BackendError(409, "session_not_active", None)
    await rec.flush()
    fb.fail_with = None
    await rec.flush()
    assert len(fb.batches) == 1  # dropped, not retried forever


# ---------------- tools ----------------


def _agent(fb: FakeBackend) -> tuple[NivaraSalesAgent, EventRecorder]:
    rec = EventRecorder(fb, "s1")  # type: ignore[arg-type]

    async def _end(_: str) -> None:
        return None

    return NivaraSalesAgent(
        instructions="x", session_id="s1", backend=fb, recorder=rec, on_end_call=_end
    ), rec  # type: ignore[arg-type]


async def _kb(agent: NivaraSalesAgent, query: str) -> dict[str, Any]:
    result: dict[str, Any] = await agent.search_knowledge_base(SimpleNamespace(), query=query)  # type: ignore[call-arg, arg-type]
    return result


async def test_kb_tool_returns_articles_and_traces_scores_only() -> None:
    fb = FakeBackend()
    fb.kb_result = {
        "below_threshold": False,
        "items": [
            {
                "id": "fees-late-payment",
                "category": "fees",
                "card_slug": None,
                "question": "Q?",
                "answer": "₹500 for ₹501 to ₹5,000",
                "score": 0.81,
            }
        ],
    }
    agent, rec = _agent(fb)
    out = await _kb(agent, "late fee?")
    assert out == {
        "found": True,
        "articles": [{"id": "fees-late-payment", "question": "Q?", "answer": "₹500 for ₹501 to ₹5,000"}],
    }
    await rec.flush()
    trace = fb.batches[0]["trace"]
    assert [e["type"] for e in trace] == ["tool_call", "tool_result"]
    assert trace[0]["payload"] == {"args": {"query": "late fee?", "card_slug": None}}
    assert trace[1]["payload"]["hits"] == [{"id": "fees-late-payment", "score": 0.81}]
    assert trace[1]["latency_ms"] is not None


async def test_kb_tool_no_match_is_explicit() -> None:
    agent, _ = _agent(FakeBackend())
    assert await _kb(agent, "crypto?") == {"found": False, "articles": []}


async def test_backend_failure_becomes_tool_error_and_error_trace() -> None:
    fb = FakeBackend()
    agent, rec = _agent(fb)
    fb.fail_with = BackendError(502, "upstream_error", "embeddings down")
    with pytest.raises(ToolError, match="temporarily unavailable"):
        await _kb(agent, "late fee?")
    fb.fail_with = None
    await rec.flush()
    assert [e["type"] for e in fb.batches[0]["trace"]] == ["tool_call", "error"]


# ---------------- backend client ----------------


async def test_backend_client_maps_problem_json() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-internal-token"] == "tok-0123456789012345678901"
        return httpx.Response(409, json={"code": "session_not_active", "detail": "Session is ended"})

    client = BackendClient(
        "http://backend", "tok-0123456789012345678901", transport=httpx.MockTransport(handler)
    )
    with pytest.raises(BackendError) as ei:
        await client.post_events("s1", [], [])
    assert ei.value.status == 409 and ei.value.code == "session_not_active"
    await client.aclose()


# ---------------- prompt & usage ----------------


def test_repo_prompt_loads_with_version_and_name() -> None:
    p = load_prompt(REPO / "ai" / "prompts" / "sales_agent.md")
    assert p.version == "s4.0"
    from datetime import datetime
    from zoneinfo import ZoneInfo

    rendered = p.render(
        first_name="Priya", now_ist=datetime(2026, 12, 21, 14, 5, tzinfo=ZoneInfo("Asia/Kolkata"))
    )
    assert "Priya" in rendered and "{first_name}" not in rendered and "---" not in rendered.splitlines()[0]
    assert "Monday 21 December 2026, 14:05 IST" in rendered and "{now_ist}" not in rendered


def test_prompt_mentions_every_registered_tool() -> None:
    """Guards against a tool the prompt never tells the model to use (or a prompt naming a missing tool)."""
    rendered = load_prompt(REPO / "ai" / "prompts" / "sales_agent.md").render(first_name="X")
    agent = NivaraSalesAgent(
        instructions="x",
        session_id="s",
        backend=None,  # type: ignore[arg-type]
        recorder=EventRecorder(None, "s"),
        on_end_call=None,
    )  # type: ignore[arg-type]
    tool_names = {t.info.name for t in agent.tools}  # type: ignore[union-attr]
    assert tool_names == {
        "search_knowledge_base",
        "update_customer_profile",
        "recommend_cards",
        "get_card_details",
        "check_eligibility",
        "create_lead",
        "end_call",
    }
    for name in tool_names:
        assert f"`{name}`" in rendered, name
    result_fields = {"reference_spoken", "next_steps", "updated", "found", "missing", "alternatives"}
    named = set(__import__("re").findall(r"`([a-z_]+)`", rendered))
    assert named <= tool_names | result_fields, named - tool_names - result_fields


def test_summarize_usage_sums_model_usage() -> None:
    usage = SimpleNamespace(
        model_usage=[
            SimpleNamespace(
                input_audio_tokens=100, output_audio_tokens=50, input_text_tokens=10, output_text_tokens=5
            ),
            SimpleNamespace(input_audio_tokens=1),  # partial objects tolerated
        ]
    )
    out = summarize_usage(SimpleNamespace(usage=usage), 42)  # type: ignore[arg-type]
    assert out == {
        "input_audio_tokens": 101,
        "output_audio_tokens": 50,
        "input_text_tokens": 10,
        "output_text_tokens": 5,
        "duration_seconds": 42,
    }
    assert json.dumps(out)


# ---------------- S2 tools ----------------

CATALOG = [
    {
        "slug": "voyager",
        "name": "Nivara Voyager",
        "tier": "travel",
        "joining_fee_inr": 2999,
        "annual_fee_inr": 2999,
        "fee_waiver_spend_inr": 400000,
        "fees_exclude_gst": True,
        "finance_charge_monthly_pct": 3.75,
        "rewards": [{"category": "all_spends", "description": "4 air miles per ₹100"}],
        "benefits": ["8 domestic lounge visits"],
        "eligibility": {
            "min_age": 23,
            "max_age": 60,
            "min_annual_income_inr": 900000,
            "min_cibil_band": "750_plus",
            "allowed_employment": ["salaried"],
            "fd_backed_option": False,
        },
        "best_for": ["travel_international"],
    }
]


class S2Backend(FakeBackend):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, Any]] = []

    async def update_profile(self, session_id: str, fields: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("profile", (session_id, fields)))
        return {**{k: None for k in ("age", "city")}, **fields, "updated_at": "now"}

    async def list_cards(self) -> list[dict[str, Any]]:
        self.calls.append(("list_cards", None))
        return CATALOG

    async def recommend(self, session_id: str, priority: str | None = None) -> dict[str, Any]:
        return {
            "items": [
                {
                    "slug": "voyager",
                    "name": "Nivara Voyager",
                    "score": 0.8,
                    "reasons": ["x"],
                    "eligibility_status": "likely_eligible",
                }
            ],
            "missing_profile_fields": ["age"],
        }

    async def check_eligibility(self, session_id: str, card_slug: str) -> dict[str, Any]:
        if self.fail_with:
            raise self.fail_with
        return {
            "card_slug": card_slug,
            "status": "likely_ineligible",
            "unmet": [{"criterion": "annual_income", "required": "x", "actual": "y"}],
            "missing": [],
            "alternatives": ["spark"],
            "disclaimer": "Indicative only",
        }


def _s2_agent() -> tuple[NivaraSalesAgent, EventRecorder, S2Backend]:
    fb = S2Backend()
    agent, rec = _agent(fb)
    return agent, rec, fb


async def test_profile_tool_sends_only_stated_fields_for_this_session() -> None:
    agent, _, fb = _s2_agent()
    out = await agent.update_customer_profile(  # type: ignore[call-arg]
        SimpleNamespace(),
        employment_type="salaried",
        annual_income_inr=1_200_000,
        age=None,
        city=None,
        spend_categories=["travel_international"],
        travel_frequency=None,
        existing_cards_count=None,
        cibil_band=None,
        primary_goal=None,
    )
    assert fb.calls == [
        (
            "profile",
            (
                "s1",
                {
                    "employment_type": "salaried",
                    "annual_income_inr": 1_200_000,
                    "spend_categories": ["travel_international"],
                },
            ),
        )
    ]
    assert out["saved"] is True and "age" not in out["profile"] and "updated_at" not in out["profile"]


async def test_profile_tool_rejects_empty_call() -> None:
    agent, _, _ = _s2_agent()
    with pytest.raises(ToolError, match="No fields"):
        await agent.update_customer_profile(SimpleNamespace())  # type: ignore[call-arg, arg-type]


async def test_card_details_cached_and_shaped_for_quoting() -> None:
    agent, rec, fb = _s2_agent()
    facts = await agent.get_card_details(SimpleNamespace(), card_slug="voyager")  # type: ignore[call-arg, arg-type]
    await agent.get_card_details(SimpleNamespace(), card_slug="voyager")  # type: ignore[call-arg, arg-type]
    assert [c for c in fb.calls if c[0] == "list_cards"] == [("list_cards", None)]  # fetched once
    assert facts["annual_fee_inr"] == 2999 and facts["annual_fee_waived_on_yearly_spend_inr"] == 400000
    assert facts["fees_note"] == "All fees exclude 18% GST."
    assert facts["finance_charge"] == "3.75% per month on unpaid balances"
    assert facts["rewards"] == ["4 air miles per ₹100"] and "best_for" not in facts


async def test_card_details_unknown_slug_is_recoverable_tool_error() -> None:
    agent, rec, fb = _s2_agent()
    with pytest.raises(ToolError, match="unknown_card"):
        await agent.get_card_details(SimpleNamespace(), card_slug="signature")  # type: ignore[call-arg, arg-type]


async def test_eligibility_and_recommendation_traced() -> None:
    agent, rec, fb = _s2_agent()
    elig = await agent.check_eligibility(SimpleNamespace(), card_slug="voyager")  # type: ignore[call-arg, arg-type]
    assert elig["status"] == "likely_ineligible" and elig["alternatives"] == ["spark"]
    rec_out = await agent.recommend_cards(SimpleNamespace(), priority=None)  # type: ignore[call-arg, arg-type]
    assert rec_out["items"][0]["slug"] == "voyager"
    await rec.flush()
    results = [e for e in fb.batches[0]["trace"] if e["type"] == "tool_result"]
    assert results[0]["payload"] == {"status": "likely_ineligible", "unmet": ["annual_income"], "missing": []}
    assert results[1]["payload"] == {
        "ranking": [{"slug": "voyager", "score": 0.8}],
        "missing_profile_fields": ["age"],
    }


# ---------------- S3: create_lead ----------------


class LeadBackend(FakeBackend):
    def __init__(self) -> None:
        super().__init__()
        self.leads: list[dict[str, Any]] = []

    async def create_lead(self, session_id: str, lead: dict[str, Any]) -> dict[str, Any]:
        if self.fail_with:
            raise self.fail_with
        self.leads.append(lead)
        return {
            "id": "x",
            "reference": "NB-7F3K2Q",
            "outcome": "created",
            "status": "new",
            "next_steps": "A Nivara advisor will call +91 ******3210 within 2 working days.",
        }


def _lead_args(**over: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "lead_type": "application",
        "full_name": "Priya Sharma",
        "phone": "9876543210",
        "city": "Pune",
        "consent_confirmed": True,
        "summary": "Wants Cashback+ for online shopping.",
        "card_slug": "cashback-plus",
        "callback_date": None,
        "callback_time": None,
        "callback_duration_minutes": None,
    }
    args.update(over)
    return args


async def test_create_lead_application_speaks_reference_and_masks_phone_in_trace() -> None:
    fb = LeadBackend()
    agent, rec = _agent(fb)
    out = await agent.create_lead(SimpleNamespace(), **_lead_args())  # type: ignore[call-arg, arg-type]
    assert out["reference"] == "NB-7F3K2Q" and out["reference_spoken"] == "N B, 7 F 3 K 2 Q"
    assert "callback_window" not in fb.leads[0] and fb.leads[0]["phone"] == "9876543210"
    await rec.flush()
    call = fb.batches[0]["trace"][0]
    assert call["name"] == "create_lead" and call["payload"]["args"]["phone"] == "******3210"


async def test_create_lead_callback_builds_ist_window() -> None:
    fb = LeadBackend()
    agent, _ = _agent(fb)
    await agent.create_lead(  # type: ignore[call-arg]
        SimpleNamespace(),
        **_lead_args(
            lead_type="callback",
            card_slug=None,
            callback_date="2026-12-22",
            callback_time="16:30",
            callback_duration_minutes=30,
        ),
    )
    assert fb.leads[0]["callback_window"] == {
        "start": "2026-12-22T16:30:00+05:30",
        "end": "2026-12-22T17:00:00+05:30",
    }


@pytest.mark.parametrize(
    ("date", "time"),
    [
        (None, "16:00"),
        ("2026-12-22", None),
        ("22/12/2026", "16:00"),
        ("2026-02-30", "10:00"),
        ("2026-12-22", "4 pm"),
    ],
)
async def test_create_lead_callback_bad_date_or_time_is_tool_error(
    date: str | None, time: str | None
) -> None:
    agent, _ = _agent(LeadBackend())
    with pytest.raises(ToolError):
        await agent.create_lead(  # type: ignore[call-arg]
            SimpleNamespace(), **_lead_args(lead_type="callback", callback_date=date, callback_time=time)
        )


async def test_invalid_window_error_lists_spoken_suggestions() -> None:
    fb = LeadBackend()
    agent, _ = _agent(fb)
    fb.fail_with = BackendError(
        422,
        "invalid_callback_window",
        "That time doesn't work: advisors don't call on Sundays.",
        {"suggested_windows": [{"start": "2026-12-28T10:00:00+05:30", "end": "2026-12-28T11:00:00+05:30"}]},
    )
    with pytest.raises(ToolError) as ei:
        await agent.create_lead(  # type: ignore[call-arg]
            SimpleNamespace(),
            **_lead_args(lead_type="callback", callback_date="2026-12-27", callback_time="22:00"),
        )
    assert "Sundays" in str(ei.value) and "Monday 28 December, 10:00 to 11:00 IST" in str(ei.value)


async def test_backend_client_keeps_problem_body() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"code": "invalid_callback_window", "suggested_windows": [1]})

    client = BackendClient("http://b", "tok-0123456789012345678901", transport=httpx.MockTransport(handler))
    with pytest.raises(BackendError) as ei:
        await client.create_lead("s1", {})
    assert ei.value.body["suggested_windows"] == [1]
    await client.aclose()
