"""Redact prohibited identifiers before anything is persisted (FR-DATA-2, docs/security.md).

Order matters: card numbers first (13–19 digits), so a 16-digit card is not half-matched as Aadhaar.
Phone numbers are intentionally NOT redacted (they are needed for leads).
"""

import re
from typing import Any

# Boundaries reject digits continuing across a single separator, so "4111 1111 1111 1112" is one number.
_NOT_AFTER_DIGITS = r"(?<![\d+])(?<!\d[ \-])"
_NOT_BEFORE_DIGITS = r"(?![ \-]?\d)"
_CARD_CANDIDATE = re.compile(_NOT_AFTER_DIGITS + r"\d(?:[ \-]?\d){12,18}" + _NOT_BEFORE_DIGITS)
# 12 digits, first 2-9, optionally grouped 4-4-4. Excludes an unseparated +91/91 mobile number.
_AADHAAR = re.compile(
    _NOT_AFTER_DIGITS + r"(?!91[6-9]\d{9}(?!\d))[2-9]\d{3}[ \-]?\d{4}[ \-]?\d{4}" + _NOT_BEFORE_DIGITS
)
_PAN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{5}\d{4}[A-Za-z](?![A-Za-z0-9])")
_OTP_KEYWORD = re.compile(r"^(otp|cvv|cvc|pin|one-time)$", re.IGNORECASE)
_SHORT_CODE = re.compile(r"^\d{3,6}$")
_TOKEN = re.compile(r"\S+")
_OTP_WINDOW = 5


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _redact_cards(text: str) -> str:
    def repl(m: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", m.group(0))
        return "[REDACTED:card]" if 13 <= len(digits) <= 19 and _luhn_ok(digits) else m.group(0)

    return _CARD_CANDIDATE.sub(repl, text)


def _redact_otps(text: str) -> str:
    tokens = list(_TOKEN.finditer(text))
    words = [t.group(0).strip(".,;:!?()\"'").lower() for t in tokens]
    keyword_idx = [i for i, w in enumerate(words) if _OTP_KEYWORD.match(w)]
    if not keyword_idx:
        return text
    spans: list[tuple[int, int]] = []
    for i, w in enumerate(words):
        if _SHORT_CODE.match(w) and any(abs(i - k) <= _OTP_WINDOW for k in keyword_idx):
            tok = tokens[i]
            start = tok.start() + tok.group(0).find(w)
            spans.append((start, start + len(w)))
    for start, end in reversed(spans):
        text = text[:start] + "[REDACTED:otp]" + text[end:]
    return text


def redact_text(text: str) -> str:
    if not text:
        return text
    text = _redact_cards(text)
    text = _AADHAAR.sub("[REDACTED:aadhaar]", text)
    text = _PAN.sub("[REDACTED:pan]", text)
    return _redact_otps(text)


def redact_json(value: Any) -> Any:
    """Recursively redact every string in a JSON-like structure (trace payloads)."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {k: redact_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_json(v) for v in value]
    return value
