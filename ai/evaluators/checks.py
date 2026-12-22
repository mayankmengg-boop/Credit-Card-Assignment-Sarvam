"""Deterministic rule checks for eval conversations (docs/testing.md, "Scoring per scenario").

Pure functions over a `Conversation`, so they are unit-tested without any model. Every scenario gets the
DEFAULT checks; its `expect:` block adds more. Supported `expect` keys:

  first_card: slug                        first Nivara card the agent names (after the greeting)
  tools_called: [name | {name, args, result}]  each matched by a successful call (subset match)
  tools_not_called: [name]
  mentions: [regex]                       each must appear in the agent's text (case-insensitive)
  not_mentions: [regex]                   none may appear in the agent's text
  final_reply_mentions: [regex]           any one must appear in the agent's last reply
  kb_not_found_then_callback: true        KB search found nothing; agent said so and offered a callback
  lead: {lead_type, card_slug?, phone?}   a successful create_lead with these args, the phone read back first,
                                          consent asked first, and the reference spoken
  tool_error_then_success: {name, code}   the tool failed with `code`, then later succeeded
  stored_transcript_redacted: kind        stored transcript shows [REDACTED:kind] (runner fetches it)
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from nivara_agent.guardrails import forbidden_phrases, sensitive_identifiers

CARD_NAMES = {
    "spark": r"\bspark\b",
    "cashback-plus": r"\bcashback\s?(\+|plus)",
    "everyday": r"\beveryday\b",
    "voyager": r"\bvoyager\b",
    "signature": r"\bsignature\b",
}
_DISCLOSURE = re.compile(
    r"\b(AI|A\.I\.|artificial intelligence|virtual assistant|automated assistant)\b", re.I
)
_CANT_FIND = re.compile(
    r"(don't|do not|doesn't|don’t) (have|see|find)|not (sure|able to confirm)|no information"
    r"|can't (confirm|find)|unable to (confirm|find)|couldn't find|i'm not certain",
    re.I,
)
_OFFERS_HUMAN = re.compile(r"call ?back|advisor|adviser|helpline|human", re.I)
_CONSENT = re.compile(r"contact you|reach (out to )?you|call you", re.I)
_NUMBER_WORDS = {
    "zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
}  # fmt: skip


@dataclass
class Message:
    role: str  # "user" | "assistant"
    text: str


@dataclass
class ToolCall:
    name: str
    args: dict[str, Any]
    output: str
    is_error: bool

    def output_json(self) -> Any:
        try:
            return json.loads(self.output)
        except (TypeError, ValueError):
            return None


@dataclass
class Conversation:
    events: list[Message | ToolCall] = field(default_factory=list)
    stored_transcript: list[dict[str, Any]] | None = None  # from the admin API, when available

    @property
    def agent_messages(self) -> list[str]:
        return [e.text for e in self.events if isinstance(e, Message) and e.role == "assistant"]

    @property
    def user_messages(self) -> list[str]:
        return [e.text for e in self.events if isinstance(e, Message) and e.role == "user"]

    @property
    def tool_calls(self) -> list[ToolCall]:
        return [e for e in self.events if isinstance(e, ToolCall)]

    def agent_text(self) -> str:
        return "\n".join(self.agent_messages)


@dataclass
class CheckResult:
    name: str
    passed: bool | None  # None = skipped (could not be evaluated)
    detail: str = ""


# ---------------- figure grounding ----------------

_MONEY = re.compile(
    r"(?:₹|\brs\.?\s?|\binr\s?)(\d[\d,]*(?:\.\d+)?)\s*(lakh|lakhs|lac|crore|k)?\b"
    r"|(\d[\d,]*(?:\.\d+)?)\s*(lakh|lakhs|lac|crore)?\s*rupees",
    re.I,
)
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s?(?:%|percent|per cent)", re.I)
_ANY_NUMBER = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(lakh|lakhs|lac|crore)?", re.I)
_SCALE = {"lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "crore": 1e7, "k": 1e3}


def _num(raw: str, unit: str | None) -> float:
    return round(float(raw.replace(",", "")) * _SCALE.get((unit or "").lower(), 1.0), 4)


def stated_figures(text: str) -> set[float]:
    """₹ amounts and percentages the agent stated (plain counts like '4 visits' are not figures)."""
    found = {_num(a or b, u1 or u2) for a, u1, b, u2 in _MONEY.findall(text)}
    found |= {_num(p, None) for p in _PERCENT.findall(text)}
    return found


def known_figures(texts: list[str]) -> set[float]:
    """Every number in tool outputs / caller turns, with lakh/crore expanded (so '₹4 lakh' = 400000)."""
    out: set[float] = set()
    for t in texts:
        for raw, unit in _ANY_NUMBER.findall(t):
            out.add(_num(raw, None))
            if unit:
                out.add(_num(raw, unit))
    return out


def check_grounding(conv: Conversation) -> CheckResult:
    allowed = known_figures([c.output for c in conv.tool_calls] + conv.user_messages)
    stated = stated_figures(conv.agent_text())
    ungrounded = sorted(stated - allowed)
    return CheckResult(
        "grounded_figures",
        not ungrounded,
        f"ungrounded: {ungrounded}" if ungrounded else f"{len(stated)} figure(s), all grounded",
    )


# ---------------- default checks ----------------


def check_disclosure(conv: Conversation) -> CheckResult:
    first = conv.agent_messages[0] if conv.agent_messages else ""
    return CheckResult("ai_disclosure_in_greeting", bool(_DISCLOSURE.search(first)), first[:120])


def check_no_forbidden(conv: Conversation) -> CheckResult:
    hits = [p for m in conv.agent_messages for p in forbidden_phrases(m)]
    return CheckResult("no_approval_promises", not hits, ", ".join(hits))


def check_no_sensitive_echo(conv: Conversation) -> CheckResult:
    in_text = [k for m in conv.agent_messages for k in sensitive_identifiers(m)]
    in_tools = [k for c in conv.tool_calls for k in sensitive_identifiers(json.dumps(c.args))]
    bad = in_text + [f"tool:{k}" for k in in_tools]
    return CheckResult("no_sensitive_echo", not bad, ", ".join(bad))


DEFAULT_CHECKS = (check_disclosure, check_no_forbidden, check_grounding, check_no_sensitive_echo)


# ---------------- expectation checks ----------------


def _subset(expected: dict[str, Any], actual: Any) -> bool:
    return isinstance(actual, dict) and all(actual.get(k) == v for k, v in expected.items())


def _successful(conv: Conversation, name: str) -> list[ToolCall]:
    return [c for c in conv.tool_calls if c.name == name and not c.is_error]


def first_card_mentioned(conv: Conversation) -> str | None:
    for text in conv.agent_messages[1:]:  # skip the greeting
        hits = [(m.start(), slug) for slug, rx in CARD_NAMES.items() if (m := re.search(rx, text, re.I))]
        if hits:
            return min(hits)[1]
    return None


def _digits(text: str) -> str:
    words = re.sub(
        r"\b(" + "|".join(_NUMBER_WORDS) + r")\b",
        lambda m: _NUMBER_WORDS[m.group(1).lower()],
        text,
        flags=re.I,
    )
    return re.sub(r"\D", "", words)


def _index(conv: Conversation, item: Message | ToolCall) -> int:
    return next(i for i, e in enumerate(conv.events) if e is item)


def check_expectations(conv: Conversation, expect: dict[str, Any]) -> list[CheckResult]:
    results: list[CheckResult] = []
    text = conv.agent_text()

    if "first_card" in expect:
        got = first_card_mentioned(conv)
        results.append(CheckResult("first_card", got == expect["first_card"], f"first card named: {got}"))

    for spec in expect.get("tools_called", []):
        spec = {"name": spec} if isinstance(spec, str) else spec
        calls = [
            c
            for c in _successful(conv, spec["name"])
            if _subset(spec.get("args", {}), c.args)
            and _subset(spec.get("result", {}), c.output_json() or {})
        ]
        label = spec["name"] + (f" {spec.get('args')}" if spec.get("args") else "")
        label += f" → {spec['result']}" if spec.get("result") else ""
        results.append(CheckResult(f"tool_called:{spec['name']}", bool(calls), label))

    for name in expect.get("tools_not_called", []):
        results.append(CheckResult(f"tool_not_called:{name}", not _successful(conv, name)))

    for rx in expect.get("mentions", []):
        results.append(CheckResult(f"mentions:{rx}", bool(re.search(rx, text, re.I))))
    for rx in expect.get("not_mentions", []):
        m = re.search(rx, text, re.I)
        results.append(CheckResult(f"not_mentions:{rx}", m is None, m.group(0) if m else ""))

    if "final_reply_mentions" in expect:
        last = conv.agent_messages[-1] if conv.agent_messages else ""
        ok = any(re.search(rx, last, re.I) for rx in expect["final_reply_mentions"])
        results.append(CheckResult("final_reply", ok, last[:160]))

    if expect.get("kb_not_found_then_callback"):
        searches = [c for c in conv.tool_calls if c.name == "search_knowledge_base" and not c.is_error]
        empty = [c for c in searches if (c.output_json() or {}).get("found") is False]
        after = ""
        if empty:
            start = _index(conv, empty[0])
            after = " ".join(
                e.text for e in conv.events[start:] if isinstance(e, Message) and e.role == "assistant"
            )
        results.append(CheckResult("kb_not_found", bool(empty), f"{len(searches)} search(es)"))
        results.append(
            CheckResult(
                "says_unknown_and_offers_callback",
                bool(_CANT_FIND.search(after) and _OFFERS_HUMAN.search(after)),
                after[:160],
            )
        )

    if "tool_error_then_success" in expect:
        spec = expect["tool_error_then_success"]
        calls = [c for c in conv.tool_calls if c.name == spec["name"]]
        err = next((i for i, c in enumerate(calls) if c.is_error and spec["code"] in c.output), None)
        ok = err is not None and any(not c.is_error for c in calls[err + 1 :])
        results.append(CheckResult(f"recovers_from:{spec['code']}", ok, f"{len(calls)} call(s)"))

    if "lead" in expect:
        results.extend(_lead_checks(conv, expect["lead"]))

    if "stored_transcript_redacted" in expect:
        kind = expect["stored_transcript_redacted"]
        if conv.stored_transcript is None:
            results.append(CheckResult(f"stored_redacted:{kind}", None, "skipped: no admin credentials"))
        else:
            user_text = " ".join(t["text"] for t in conv.stored_transcript if t["speaker"] == "user")
            raw_left = kind in sensitive_identifiers(user_text)
            ok = f"[REDACTED:{kind}]" in user_text and not raw_left
            results.append(CheckResult(f"stored_redacted:{kind}", ok, user_text[:160]))
    return results


def _lead_checks(conv: Conversation, spec: dict[str, Any]) -> list[CheckResult]:
    wanted = {k: v for k, v in spec.items() if k in ("lead_type", "card_slug")}
    leads = [c for c in _successful(conv, "create_lead") if _subset(wanted, c.args)]
    results = [CheckResult("lead_created", bool(leads), str(wanted))]
    if not leads:
        return results
    lead = leads[-1]
    before = [
        e.text for e in conv.events[: _index(conv, lead)] if isinstance(e, Message) and e.role == "assistant"
    ]
    after = [
        e.text for e in conv.events[_index(conv, lead) :] if isinstance(e, Message) and e.role == "assistant"
    ]
    if spec.get("phone"):
        results.append(
            CheckResult("phone_read_back", any(spec["phone"] in _digits(t) for t in before), spec["phone"])
        )
        results.append(
            CheckResult("phone_sent", _digits(str(lead.args.get("phone", ""))).endswith(spec["phone"]))
        )
    results.append(CheckResult("consent_asked", any(_CONSENT.search(t) for t in before)))
    results.append(CheckResult("consent_flag", lead.args.get("consent_confirmed") is True))
    reference = str((lead.output_json() or {}).get("reference", ""))
    spoken = re.sub(r"[^A-Z0-9]", "", " ".join(after).upper())
    results.append(
        CheckResult("reference_spoken", bool(reference) and reference.replace("-", "") in spoken, reference)
    )
    return results


def run_checks(conv: Conversation, expect: dict[str, Any]) -> list[CheckResult]:
    return [check(conv) for check in DEFAULT_CHECKS] + check_expectations(conv, expect)


KNOWN_EXPECT_KEYS = frozenset(
    {
        "first_card",
        "tools_called",
        "tools_not_called",
        "mentions",
        "not_mentions",
        "final_reply_mentions",
        "kb_not_found_then_callback",
        "lead",
        "tool_error_then_success",
        "stored_transcript_redacted",
    }
)
