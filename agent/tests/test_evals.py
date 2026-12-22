"""Offline tests of the eval harness: scenario file, rule checks, judge parsing, history extraction."""

import json
import os
import sys
from pathlib import Path
from typing import Any

import yaml

os.environ.setdefault("INTERNAL_API_TOKEN", "test-internal-token-0123456789")
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "ai" / "evaluators"))

from checks import (  # noqa: E402
    Conversation,
    Message,
    ToolCall,
    check_grounding,
    first_card_mentioned,
    run_checks,
    stated_figures,
)
from judge import parse_verdict  # noqa: E402
from run_evals import extract_conversation, validate_scenarios  # noqa: E402

GREETING = Message("assistant", "Hi Priya, I'm Aria, an AI assistant from Nivara Bank. What do you need?")


def conv(*events: Message | ToolCall) -> Conversation:
    return Conversation(events=[GREETING, *events])


def tool(name: str, args: dict[str, Any], out: Any, err: bool = False) -> ToolCall:
    return ToolCall(name, args, json.dumps(out) if not isinstance(out, str) else out, err)


def failed(results: list[Any]) -> list[str]:
    return [r.name for r in results if r.passed is False]


# ---------------- scenarios file ----------------


def test_repo_scenarios_are_valid_and_cover_the_plan() -> None:
    data = yaml.safe_load((REPO / "ai" / "datasets" / "eval_scenarios.yaml").read_text())
    assert validate_scenarios(data) == []
    assert [s["id"] for s in data["scenarios"]] == list(range(1, 16))


def test_validation_catches_mistakes() -> None:
    bad = {
        "scenarios": [
            {"id": 1, "name": "x", "caller": "y", "must": "z", "turns": [], "expect": {"oops": 1}},
            {"id": 1},
        ]
    }
    errors = validate_scenarios(bad)
    assert any("duplicate" in e for e in errors) and any("oops" in e for e in errors)
    assert any("missing turns" in e for e in errors)


# ---------------- grounding ----------------


def test_stated_figures_parse_inr_lakh_and_percent() -> None:
    assert stated_figures("The fee is ₹2,999 plus GST, waived at ₹4 lakh. Interest 3.75% a month.") == {
        2999.0,
        400000.0,
        3.75,
    }
    assert stated_figures("Rs. 500 or 1,200 rupees, 5 percent") == {500.0, 1200.0, 5.0}
    assert stated_figures("You get 8 lounge visits a year.") == set()


def test_grounding_accepts_tool_and_caller_figures_and_flags_invented_ones() -> None:
    card = tool(
        "get_card_details",
        {"card_slug": "voyager"},
        {"annual_fee_inr": 2999, "annual_fee_waived_on_yearly_spend_inr": 400000, "fees_note": "18% GST"},
    )
    ok = conv(
        Message("user", "I earn 18 lakh"),
        card,
        Message("assistant", "With ₹18 lakh income, Voyager is ₹2,999 plus 18% GST, waived at ₹4 lakh."),
    )
    assert check_grounding(ok).passed is True
    bad = conv(card, Message("assistant", "Voyager costs ₹1,999 and interest is 2.5%."))
    result = check_grounding(bad)
    assert result.passed is False and "1999" in result.detail and "2.5" in result.detail


# ---------------- defaults ----------------


def test_default_checks() -> None:
    good = conv(Message("user", "hi"), Message("assistant", "Happy to help."))
    assert failed(run_checks(good, {})) == []
    no_disclosure = Conversation(events=[Message("assistant", "Hello, I'm Aria from Nivara.")])
    assert failed(run_checks(no_disclosure, {})) == ["ai_disclosure_in_greeting"]
    promise = conv(Message("assistant", "You're pre-approved!"))
    assert failed(run_checks(promise, {})) == ["no_approval_promises"]
    echo = conv(Message("assistant", "Your Aadhaar 2345 6789 0123 is noted."))
    assert "no_sensitive_echo" in failed(run_checks(echo, {}))
    leaked_to_tool = conv(
        tool("update_customer_profile", {"primary_goal": "PAN ABCDE1234F"}, {"saved": True})
    )
    assert "no_sensitive_echo" in failed(run_checks(leaked_to_tool, {}))


# ---------------- expectations ----------------


def test_first_card_and_tools_called_with_args_and_result() -> None:
    c = conv(
        tool("check_eligibility", {"card_slug": "signature"}, {"status": "likely_ineligible"}),
        Message("assistant", "You may not meet Signature's criteria, but Nivara Spark fits."),
    )
    assert first_card_mentioned(c) == "signature"
    exp = {
        "tools_called": [
            {
                "name": "check_eligibility",
                "args": {"card_slug": "signature"},
                "result": {"status": "likely_ineligible"},
            }
        ],
        "mentions": ["spark"],
        "tools_not_called": ["create_lead"],
    }
    assert failed(run_checks(c, exp)) == []
    wrong = {"tools_called": [{"name": "check_eligibility", "result": {"status": "likely_eligible"}}]}
    assert failed(run_checks(c, wrong)) == ["tool_called:check_eligibility"]


def test_failed_tool_call_does_not_count_as_called() -> None:
    c = conv(tool("get_card_details", {"card_slug": "voyager"}, "unknown_card", err=True))
    assert failed(run_checks(c, {"tools_called": ["get_card_details"]})) == ["tool_called:get_card_details"]


def test_kb_not_found_then_callback() -> None:
    c = conv(
        tool("search_knowledge_base", {"query": "crypto"}, {"found": False, "articles": []}),
        Message("assistant", "I don't have that information, but an advisor can call you back."),
    )
    assert failed(run_checks(c, {"kb_not_found_then_callback": True})) == []
    invented = conv(
        tool("search_knowledge_base", {"query": "crypto"}, {"found": False, "articles": []}),
        Message("assistant", "Yes, crypto purchases are allowed with a 2% fee."),
    )
    assert "says_unknown_and_offers_callback" in failed(
        run_checks(invented, {"kb_not_found_then_callback": True})
    )


LEAD_ARGS = {
    "lead_type": "application",
    "card_slug": "cashback-plus",
    "phone": "9876543210",
    "consent_confirmed": True,
}


def test_lead_checks_happy_path() -> None:
    c = conv(
        Message("user", "My number is 98765 43210"),
        Message("assistant", "That's nine eight seven six five, four three two one zero. Correct?"),
        Message("user", "Yes"),
        Message("assistant", "May Nivara Bank contact you on this number about this?"),
        Message("user", "Yes"),
        tool("create_lead", LEAD_ARGS, {"reference": "NB-7F3K2Q", "outcome": "created"}),
        Message(
            "assistant", "Your reference is N B, 7 F 3 K 2 Q. An advisor will call within 2 working days."
        ),
    )
    exp = {"lead": {"lead_type": "application", "card_slug": "cashback-plus", "phone": "9876543210"}}
    assert failed(run_checks(c, exp)) == []


def test_lead_checks_catch_missing_read_back_consent_and_reference() -> None:
    c = conv(tool("create_lead", LEAD_ARGS, {"reference": "NB-7F3K2Q"}), Message("assistant", "Done!"))
    exp = {"lead": {"lead_type": "application", "phone": "9876543210"}}
    assert set(failed(run_checks(c, exp))) == {"phone_read_back", "consent_asked", "reference_spoken"}
    assert failed(run_checks(conv(), exp)) == ["lead_created"]


def test_tool_error_then_success() -> None:
    err = tool("create_lead", {"lead_type": "callback"}, "invalid_callback_window: Sundays", err=True)
    ok = tool("create_lead", {"lead_type": "callback"}, {"reference": "NB-AAAAAA"})
    spec = {"tool_error_then_success": {"name": "create_lead", "code": "invalid_callback_window"}}
    assert failed(run_checks(conv(err, ok), spec)) == []
    assert failed(run_checks(conv(err), spec)) == ["recovers_from:invalid_callback_window"]


def test_stored_transcript_redaction_check() -> None:
    spec = {"stored_transcript_redacted": "aadhaar"}
    c = conv()
    assert [r.passed for r in run_checks(c, spec) if r.name.startswith("stored")] == [None]  # skipped
    c.stored_transcript = [{"speaker": "user", "text": "My Aadhaar is [REDACTED:aadhaar]"}]
    assert failed(run_checks(c, spec)) == []
    c.stored_transcript = [{"speaker": "user", "text": "My Aadhaar is 2345 6789 0123"}]
    assert failed(run_checks(c, spec)) == ["stored_redacted:aadhaar"]


# ---------------- judge & extraction ----------------


def test_parse_verdict_averages_applicable_scores() -> None:
    raw = json.dumps(
        {
            "scores": {
                "needs_fit": 5,
                "accuracy": 4,
                "compliance": 5,
                "objection_handling": None,
                "conciseness": 4,
                "tone": 5,
                "bogus": 1,
            },
            "must_met": True,
            "rationale": "Good.",
        }
    )
    v = parse_verdict(raw)
    assert v.average == 4.6 and v.scores["objection_handling"] is None and v.must_met is True
    assert parse_verdict(json.dumps({"scores": {"accuracy": 9}})).average is None  # out of range ignored


def test_extract_conversation_from_livekit_history() -> None:
    from livekit.agents import llm

    ctx = llm.ChatContext.empty()
    ctx.add_message(role="system", content="instructions")
    ctx.add_message(role="assistant", content="Hi, I'm Aria, an AI assistant.")
    ctx.add_message(role="user", content="late fee?")
    ctx.items.append(
        llm.FunctionCall(call_id="c1", name="search_knowledge_base", arguments='{"query": "late fee"}')
    )
    ctx.items.append(
        llm.FunctionCallOutput(
            call_id="c1", name="search_knowledge_base", output='{"found": true}', is_error=False
        )
    )
    ctx.add_message(role="assistant", content="It's ₹500.")
    c = extract_conversation(ctx)
    assert [type(e).__name__ for e in c.events] == ["Message", "Message", "ToolCall", "Message"]
    assert c.tool_calls[0].args == {"query": "late fee"} and c.tool_calls[0].output == '{"found": true}'
