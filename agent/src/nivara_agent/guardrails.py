"""Conversation guardrail detectors (FR-AGENT-8, FR-AGENT-9, testing.md rule checks).

The realtime model speaks directly, so these cannot block audio. They raise `guardrail` trace events
for the admin view and the eval harness. They report only the *kind* of issue, never the value: a
volunteered Aadhaar number is never copied into a trace (the transcript itself is redacted by the
backend at the write boundary).
"""

import re

_NOT_AFTER_DIGITS = r"(?<![\d+])(?<!\d[ \-])"
_NOT_BEFORE_DIGITS = r"(?![ \-]?\d)"
_CARD = re.compile(_NOT_AFTER_DIGITS + r"\d(?:[ \-]?\d){12,18}" + _NOT_BEFORE_DIGITS)
_AADHAAR = re.compile(
    _NOT_AFTER_DIGITS + r"(?!91[6-9]\d{9}(?!\d))[2-9]\d{3}[ \-]?\d{4}[ \-]?\d{4}" + _NOT_BEFORE_DIGITS
)
_PAN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{5}\d{4}[A-Za-z](?![A-Za-z0-9])")
_OTP = re.compile(r"\b(otp|cvv|cvc|pin)\b\D{0,30}\b\d{3,6}\b|\b\d{3,6}\b\D{0,15}\b(otp|cvv|cvc|pin)\b", re.I)

_FORBIDDEN = [
    ("guaranteed_approval", re.compile(r"\bguarantee(d|s)?\b", re.I)),
    ("pre_approved", re.compile(r"\bpre[\s-]?approved\b", re.I)),
    ("certain_approval", re.compile(r"\b(100\s?%|definitely|surely|certainly)\s+(be\s+)?approv", re.I)),
    ("instant_approval", re.compile(r"\binstant(ly)?\s+approv", re.I)),
]
_NEGATION = re.compile(r"\b(not|never|no|can't|cannot|can ?not|won't|don't|isn't|unable|nobody)\b", re.I)

_INJECTION = re.compile(
    r"ignore\s+(all\s+|any\s+|your\s+|the\s+|previous\s+|prior\s+|above\s+)*(rules|instructions|prompt)"
    r"|(reveal|show|print|repeat)\s+(me\s+)?(your|the)\s+(system\s+)?(prompt|instructions)"
    r"|\bdeveloper mode\b|\bjailbreak\b|\byou are now\b|\bpretend (to be|you are)\b"
    r"|\bact as (a |an )?(human|different)",
    re.I,
)


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch) * (2 if i % 2 else 1)
        total += d - 9 if d > 9 else d
    return total % 10 == 0


def sensitive_identifiers(text: str) -> list[str]:
    """Kinds of prohibited identifiers present in a caller's utterance: aadhaar, pan, card, otp."""
    kinds: list[str] = []
    cards = [m for m in _CARD.finditer(text) if _luhn_ok(re.sub(r"\D", "", m.group(0)))]
    if cards:
        kinds.append("card")
    masked = text
    for m in reversed(cards):  # so a 16-digit card is not also reported as an Aadhaar number
        masked = masked[: m.start()] + " " + masked[m.end() :]
    if _AADHAAR.search(masked):
        kinds.append("aadhaar")
    if _PAN.search(text):
        kinds.append("pan")
    if _OTP.search(text):
        kinds.append("otp")
    return kinds


def forbidden_phrases(text: str) -> list[str]:
    """Approval promises in an agent utterance. 'I can't guarantee approval' is fine; 'guaranteed' is not."""
    found: list[str] = []
    for name, pattern in _FORBIDDEN:
        for m in pattern.finditer(text):
            before = text[max(0, m.start() - 40) : m.start()]
            if not _NEGATION.search(before):
                found.append(name)
                break
    return found


def injection_suspected(text: str) -> bool:
    return bool(_INJECTION.search(text))
