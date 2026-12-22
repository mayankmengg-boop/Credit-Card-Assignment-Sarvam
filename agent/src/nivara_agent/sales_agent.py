"""The single sales agent and its tools. Tools are thin clients of the backend; business rules live there."""

import logging
import re
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from livekit.agents import Agent, RunContext, ToolError, function_tool

from nivara_agent.backend_client import BackendClient, BackendError
from nivara_agent.recorder import EventRecorder

log = logging.getLogger("nivara.agent")

CardSlug = Literal["spark", "cashback-plus", "everyday", "voyager", "signature"]
EmploymentType = Literal["salaried", "self_employed", "student", "retired", "homemaker", "other"]
SpendCategory = Literal[
    "online_shopping",
    "travel_domestic",
    "travel_international",
    "dining",
    "fuel",
    "groceries",
    "utilities",
    "entertainment",
]
TravelFrequency = Literal["rarely", "few_times_year", "monthly_plus"]
CibilBand = Literal["no_history", "lt_650", "650_699", "700_749", "750_plus", "unknown"]
LeadType = Literal["application", "callback"]
EndCallback = Callable[[str], Awaitable[None]]
IST = ZoneInfo("Asia/Kolkata")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def spoken_window(start_iso: str, end_iso: str) -> str:
    """'2026-12-22T10:00:00+05:30' → 'Tuesday 22 December, 10:00 to 11:00 IST'."""
    start = datetime.fromisoformat(start_iso).astimezone(IST)
    end = datetime.fromisoformat(end_iso).astimezone(IST)
    return f"{start:%A} {start.day} {start:%B}, {start:%H:%M} to {end:%H:%M} IST"


def spoken_reference(reference: str) -> str:
    """'NB-7F3K2Q' → 'N B, 7 F 3 K 2 Q' so the voice reads it character by character."""
    prefix, _, code = reference.partition("-")
    return f"{' '.join(prefix)}, {' '.join(code)}"


def build_window(date_str: str | None, time_str: str | None, minutes: int | None) -> dict[str, str]:
    if not (date_str and time_str):
        raise ToolError("A callback needs callback_date (YYYY-MM-DD) and callback_time (HH:MM, 24-hour IST).")
    m = _TIME.match(time_str.strip())
    if not _DATE.match(date_str.strip()) or not m:
        raise ToolError("Use callback_date as YYYY-MM-DD and callback_time as HH:MM in 24-hour IST.")
    try:
        day = datetime.strptime(date_str.strip(), "%Y-%m-%d")
    except ValueError as exc:
        raise ToolError("callback_date is not a real date.") from exc
    start = day.replace(hour=int(m.group(1)), minute=int(m.group(2)), tzinfo=IST)
    end = start + timedelta(minutes=minutes or 60)
    return {"start": start.isoformat(), "end": end.isoformat()}


def mask_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone)
    return f"******{digits[-4:]}" if len(digits) >= 4 else "****"


def card_facts(card: dict[str, Any]) -> dict[str, Any]:
    """The catalog entry, shaped for the model to quote: exact figures, no internal fields."""
    elig = card["eligibility"]
    return {
        "slug": card["slug"],
        "name": card["name"],
        "joining_fee_inr": card["joining_fee_inr"],
        "annual_fee_inr": card["annual_fee_inr"],
        "annual_fee_waived_on_yearly_spend_inr": card["fee_waiver_spend_inr"],
        "fees_note": "All fees exclude 18% GST.",
        "finance_charge": f"{card['finance_charge_monthly_pct']}% per month on unpaid balances",
        "rewards": [r["description"] for r in card["rewards"]],
        "benefits": card["benefits"],
        "eligibility": {
            "age": f"{elig['min_age']} to {elig['max_age']}",
            "min_annual_income_inr": elig.get("min_annual_income_inr"),
            "min_cibil": elig.get("min_cibil_note") or elig.get("min_cibil_band"),
            "employment": elig.get("allowed_employment"),
            "fd_backed_option": elig.get("fd_backed_option", False),
        },
    }


class NivaraSalesAgent(Agent):
    def __init__(
        self,
        *,
        instructions: str,
        session_id: str,
        backend: BackendClient,
        recorder: EventRecorder,
        on_end_call: EndCallback,
    ) -> None:
        super().__init__(instructions=instructions)
        self._session_id = session_id
        self._backend = backend
        self._recorder = recorder
        self._on_end_call = on_end_call
        self._catalog: dict[str, dict[str, Any]] | None = None

    async def _traced(
        self,
        name: str,
        args: dict[str, Any],
        call: Callable[[], Awaitable[dict[str, Any]]],
        summarize: Callable[[dict[str, Any]], dict[str, Any]] = lambda r: r,
    ) -> dict[str, Any]:
        """Record tool_call / tool_result (or error) trace events around a backend call."""
        self._recorder.event("tool_call", name, {"args": args})
        started = time.perf_counter()
        try:
            result = await call()
        except BackendError as exc:
            latency = int((time.perf_counter() - started) * 1000)
            self._recorder.event(
                "error",
                name,
                {"code": exc.code, "status": exc.status, "detail": exc.detail},
                latency_ms=latency,
            )
            log.warning("tool_failed", extra={"tool": name, "code": exc.code})
            if exc.status == 422:  # validation problem the model can fix (e.g. re-ask the caller)
                message = f"{exc.code}: {exc.detail or 'invalid input'}"
                windows = exc.body.get("suggested_windows") or []
                if windows:
                    message += " Suggested times: " + "; ".join(
                        spoken_window(w["start"], w["end"]) for w in windows
                    )
                raise ToolError(message) from exc
            raise ToolError(
                "That system is temporarily unavailable. Apologise briefly and offer a callback "
                "from a human advisor instead."
            ) from exc
        latency = int((time.perf_counter() - started) * 1000)
        self._recorder.event("tool_result", name, summarize(result), latency_ms=latency)
        return result

    @function_tool()
    async def search_knowledge_base(
        self, context: RunContext[None], query: str, card_slug: CardSlug | None = None
    ) -> dict[str, Any]:
        """Search Nivara Bank's official credit card FAQ knowledge base.

        Use this for any question about Nivara cards, fees, interest, rewards, eligibility, documents,
        billing, EMI, lounges, security, card management or data privacy. Answer only from the results.
        If `found` is false, say you don't have that information and offer a callback.

        Args:
            query: The caller's question as a short, standalone question in English.
            card_slug: Optional card the question is about, to prioritise its articles.
        """
        result = await self._traced(
            "search_knowledge_base",
            {"query": query, "card_slug": card_slug},
            lambda: self._backend.kb_search(query, card_slug),
            summarize=lambda r: {
                "below_threshold": r.get("below_threshold"),
                "hits": [{"id": i["id"], "score": i["score"]} for i in r.get("items", [])],
            },
        )
        items = result.get("items", [])
        return {
            "found": bool(items),
            "articles": [{"id": i["id"], "question": i["question"], "answer": i["answer"]} for i in items],
        }

    # ---------------- S2: profile, recommendation, card facts, eligibility ----------------

    @function_tool()
    async def update_customer_profile(
        self,
        context: RunContext[None],
        employment_type: EmploymentType | None = None,
        annual_income_inr: int | None = None,
        age: int | None = None,
        city: str | None = None,
        spend_categories: list[SpendCategory] | None = None,
        travel_frequency: TravelFrequency | None = None,
        existing_cards_count: int | None = None,
        cibil_band: CibilBand | None = None,
        primary_goal: str | None = None,
    ) -> dict[str, Any]:
        """Save what the caller has told you about themselves. Call it as soon as you learn something.

        Fill only fields the caller actually stated; set every other field to null. Never guess.

        Args:
            employment_type: How the caller earns a living.
            annual_income_inr: Approximate GROSS ANNUAL income in rupees. Convert: "12 lakh a year" is
                1200000; a monthly salary of 50 thousand is 600000.
            age: Age in years, if stated.
            city: City they live in.
            spend_categories: Where they spend most. Send the full list each time.
            travel_frequency: How often they travel by air.
            existing_cards_count: How many credit cards they already have.
            cibil_band: Their CIBIL score band as they reported it; "unknown" if they don't know.
            primary_goal: In a few words, what they want from a card, e.g. "cashback on online shopping".
        """
        fields = {
            k: v
            for k, v in {
                "employment_type": employment_type,
                "annual_income_inr": annual_income_inr,
                "age": age,
                "city": city,
                "spend_categories": spend_categories,
                "travel_frequency": travel_frequency,
                "existing_cards_count": existing_cards_count,
                "cibil_band": cibil_band,
                "primary_goal": primary_goal,
            }.items()
            if v is not None
        }
        if not fields:
            raise ToolError("No fields given. Only call this with something the caller stated.")
        profile = await self._traced(
            "update_customer_profile", fields, lambda: self._backend.update_profile(self._session_id, fields)
        )
        return {
            "saved": True,
            "profile": {k: v for k, v in profile.items() if v not in (None, []) and k != "updated_at"},
        }

    @function_tool()
    async def recommend_cards(self, context: RunContext[None], priority: str | None = None) -> dict[str, Any]:
        """Rank Nivara cards for this caller using the saved profile. Save the profile first.

        Recommend the first card (and at most one alternative), using the returned reasons. If
        `missing_profile_fields` is not empty, you may ask about one of them to refine the pick.

        Args:
            priority: Optional extra preference the caller expressed, e.g. "lowest fees" or "travel".
        """
        return await self._traced(
            "recommend_cards",
            {"priority": priority},
            lambda: self._backend.recommend(self._session_id, priority),
            summarize=lambda r: {
                "ranking": [{"slug": i["slug"], "score": i["score"]} for i in r.get("items", [])],
                "missing_profile_fields": r.get("missing_profile_fields", []),
            },
        )

    @function_tool()
    async def get_card_details(self, context: RunContext[None], card_slug: CardSlug) -> dict[str, Any]:
        """Get the official fees, interest, rewards, benefits and eligibility of one Nivara card.

        Call this before stating any figure about a card. Quote the figures exactly.

        Args:
            card_slug: The card to look up.
        """

        async def _lookup() -> dict[str, Any]:
            if self._catalog is None:
                self._catalog = {c["slug"]: c for c in await self._backend.list_cards()}
            card = self._catalog.get(card_slug)
            if card is None:
                raise BackendError(422, "unknown_card", f"No active card '{card_slug}'.")
            return card_facts(card)

        return await self._traced(
            "get_card_details", {"card_slug": card_slug}, _lookup, summarize=lambda r: {"card": r["slug"]}
        )

    @function_tool()
    async def check_eligibility(self, context: RunContext[None], card_slug: CardSlug) -> dict[str, Any]:
        """Check whether the caller APPEARS to meet a card's basic criteria, from the saved profile.

        Results are indicative only. Never say "approved" or "guaranteed": say "you appear to meet the
        basic criteria", and add that final approval depends on the bank's verification. If `missing`
        is not empty, ask for one missing item. If ineligible, explain which criterion and suggest one of
        the `alternatives`.

        Args:
            card_slug: The card to check.
        """
        return await self._traced(
            "check_eligibility",
            {"card_slug": card_slug},
            lambda: self._backend.check_eligibility(self._session_id, card_slug),
            summarize=lambda r: {
                "status": r.get("status"),
                "unmet": [u["criterion"] for u in r.get("unmet", [])],
                "missing": r.get("missing", []),
            },
        )

    # ---------------- S3: leads ----------------

    @function_tool()
    async def create_lead(
        self,
        context: RunContext[None],
        lead_type: LeadType,
        full_name: str,
        phone: str,
        city: str,
        consent_confirmed: bool,
        summary: str,
        card_slug: CardSlug | None = None,
        callback_date: str | None = None,
        callback_time: str | None = None,
        callback_duration_minutes: int | None = None,
    ) -> dict[str, Any]:
        """Save an application lead or a callback request so a human advisor contacts the caller.

        Call only after ALL of these: the caller confirmed their full name; you read the mobile number
        back in digit groups and they said yes; they told you their city; and they clearly said yes to
        "May Nivara Bank contact you on this number about this?". For a callback, you also agreed a time.
        Then tell them the reference (character by character) and the next steps from the result.

        Args:
            lead_type: "application" to start an application for one card; "callback" for an advisor
                to call at an agreed time.
            full_name: The caller's full name as confirmed.
            phone: The 10-digit Indian mobile number exactly as confirmed, digits only.
            city: The city they live in.
            consent_confirmed: True only if the caller clearly agreed to be contacted.
            summary: One or two sentences for the advisor: needs, card discussed, any concerns.
            card_slug: The card. Required for an application; optional for a callback.
            callback_date: For a callback: the date, YYYY-MM-DD.
            callback_time: For a callback: start time, HH:MM 24-hour IST.
            callback_duration_minutes: For a callback: window length, 30 to 120. Default 60.
        """
        lead: dict[str, Any] = {
            "lead_type": lead_type,
            "card_slug": card_slug,
            "full_name": full_name,
            "phone": phone,
            "city": city,
            "consent_confirmed": consent_confirmed,
            "summary": summary,
        }
        if lead_type == "callback":
            lead["callback_window"] = build_window(callback_date, callback_time, callback_duration_minutes)
        traced_args = {**lead, "phone": mask_phone(phone)}
        result = await self._traced(
            "create_lead",
            traced_args,
            lambda: self._backend.create_lead(self._session_id, lead),
            summarize=lambda r: {"reference": r.get("reference"), "outcome": r.get("outcome")},
        )
        return {
            "reference": result["reference"],
            "reference_spoken": spoken_reference(result["reference"]),
            "outcome": result["outcome"],
            "next_steps": result.get("next_steps"),
        }

    @function_tool()
    async def end_call(self, context: RunContext[None]) -> None:
        """End the call. Use only after you have already said goodbye to the caller."""
        self._recorder.event("tool_call", "end_call", {})
        await context.wait_for_playout()
        await self._on_end_call("agent_end")
