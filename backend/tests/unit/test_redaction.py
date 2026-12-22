import pytest

from app.services.redaction import redact_json, redact_text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("my aadhaar is 2345 6789 0123", "my aadhaar is [REDACTED:aadhaar]"),
        ("aadhaar 234567890123.", "aadhaar [REDACTED:aadhaar]."),
        ("PAN is ABCDE1234F ok", "PAN is [REDACTED:pan] ok"),
        ("pan abcde1234f", "pan [REDACTED:pan]"),
        ("card 4111 1111 1111 1111 thanks", "card [REDACTED:card] thanks"),
        ("card 4111-1111-1111-1111", "card [REDACTED:card]"),
        ("the OTP is 482913", "the OTP is [REDACTED:otp]"),
        ("my cvv: 123.", "my cvv: [REDACTED:otp]."),
    ],
)
def test_redacts_prohibited_identifiers(text: str, expected: str) -> None:
    assert redact_text(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "call me on 9876543210",
        "my number is +91 98765 43210",
        "number 919876543210",
        "I earn about 2000 a month and spend 4500 on fuel",
        "the annual fee is ₹2,999 waived at 4 lakh",
        "4111 1111 1111 1112",  # fails Luhn: not a card, and 16 digits: not aadhaar
    ],
)
def test_keeps_ordinary_text(text: str) -> None:
    assert redact_text(text) == text


def test_redacts_nested_json() -> None:
    payload = {"args": {"query": "my PAN ABCDE1234F"}, "list": ["2345 6789 0123", 5]}
    assert redact_json(payload) == {
        "args": {"query": "my PAN [REDACTED:pan]"},
        "list": ["[REDACTED:aadhaar]", 5],
    }


async def test_kb_query_is_redacted_before_embedding() -> None:
    import contextlib

    from app.schemas import KbSearchRequest
    from app.services import kb_service

    seen: list[str] = []

    class SpyEmbedder:
        model_name = "spy"

        async def embed(self, texts: list[str]) -> list[list[float]]:
            seen.extend(texts)
            raise RuntimeError("stop before the DB")

    with contextlib.suppress(RuntimeError):
        await kb_service.search(None, SpyEmbedder(), KbSearchRequest(query="Aadhaar 2345 6789 0123 card?"))  # type: ignore[arg-type]
    assert seen == ["Aadhaar [REDACTED:aadhaar] card?"]
