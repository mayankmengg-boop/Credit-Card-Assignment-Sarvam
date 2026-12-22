from datetime import datetime, timedelta

import pytest

from app.services import lead_rules as r

IST = r.IST
NOW = datetime(2026, 12, 21, 14, 0, tzinfo=IST)  # Monday


def at(day: int, hh: int, mm: int = 0, month: int = 12, year: int = 2026) -> datetime:
    return datetime(year, month, day, hh, mm, tzinfo=IST)


# ---------------- phone ----------------


@pytest.mark.parametrize(
    "raw",
    [
        "9876543210",
        "98765 43210",
        "098765-43210",
        "+91 98765 43210",
        "919876543210",
        "+91-98765-43210",
        "0091 9876543210",
        "(+91) 98765.43210",
    ],
)
def test_phone_normalises(raw: str) -> None:
    assert r.normalize_phone(raw) == "+919876543210"


@pytest.mark.parametrize(
    "raw", ["", "12345", "5876543210", "98765432100", "+1 9876543210", "abcdefghij", "+91 0876543210"]
)
def test_phone_rejects(raw: str) -> None:
    assert r.normalize_phone(raw) is None


def test_mask_phone() -> None:
    assert r.mask_phone("+919876543210") == "+91 ******3210"


# ---------------- callback windows ----------------


def test_valid_window() -> None:
    assert r.window_problems(at(22, 11), at(22, 12), NOW) == []
    assert r.window_problems(at(21, 15), at(21, 15, 30), NOW) == []  # exactly 1 h ahead, 30 min
    assert r.window_problems(at(26, 17), at(26, 19), NOW) == []  # Saturday, ends at 19:00, 2 h


def test_utc_input_is_converted_to_ist() -> None:
    from datetime import UTC

    start = at(22, 11).astimezone(UTC)
    assert r.window_problems(start, start + timedelta(hours=1), NOW) == []


def test_naive_input_is_taken_as_ist() -> None:
    assert r.window_problems(datetime(2026, 12, 22, 11), datetime(2026, 12, 22, 12), NOW) == []


@pytest.mark.parametrize(
    ("start", "end", "fragment"),
    [
        (at(27, 11), at(27, 12), "Sundays"),
        (at(27, 22), at(27, 23), "10 am and 7 pm"),
        (at(25, 11), at(25, 12), "holiday"),
        (at(21, 14, 30), at(21, 15, 30), "at least 1 hour"),
        (at(6, 11, month=1, year=2027), at(6, 12, month=1, year=2027), "14 days"),
        (at(22, 9, 30), at(22, 10, 30), "10 am and 7 pm"),
        (at(22, 18, 30), at(22, 19, 30), "10 am and 7 pm"),
        (at(22, 11), at(22, 11, 15), "30 minutes and 2 hours"),
        (at(22, 11), at(22, 14), "30 minutes and 2 hours"),
        (at(22, 12), at(22, 11), "30 minutes and 2 hours"),
    ],
)
def test_invalid_windows(start: datetime, end: datetime, fragment: str) -> None:
    problems = r.window_problems(start, end, NOW)
    assert any(fragment in p for p in problems), problems


def test_suggestions_for_sunday_night_are_valid_and_nearest() -> None:
    sugg = r.suggest_windows(at(27, 22), timedelta(hours=1), NOW)
    assert len(sugg) == 3
    assert sugg[0].start == at(28, 10)  # Monday 10:00 is closest to Sunday 22:00
    for w in sugg:
        assert r.window_problems(w.start, w.end, NOW) == []
    assert all(b.start - a.start >= timedelta(hours=1) for a, b in zip(sugg, sugg[1:], strict=False))


def test_suggestions_respect_lead_time_and_clamp_duration() -> None:
    sugg = r.suggest_windows(at(21, 14, 30), timedelta(minutes=10), NOW)
    assert [w.start for w in sugg] == [at(21, 15), at(21, 16), at(21, 17)]
    assert all(w.end - w.start == timedelta(minutes=30) for w in sugg)


def test_suggestions_skip_holidays() -> None:
    sugg = r.suggest_windows(at(25, 12), timedelta(hours=1), NOW)
    assert all(w.start.date() != at(25, 12).date() for w in sugg)


def test_valid_slots_stay_inside_horizon() -> None:
    slots = r.valid_slots(NOW, timedelta(hours=1))
    assert slots[0].start == at(21, 15)
    assert slots[-1].start <= NOW + timedelta(days=14)
    assert not any(s.start.weekday() == 6 for s in slots)


# ---------------- reference & status ----------------


def test_reference_format_and_randomness() -> None:
    refs = {r.new_reference() for _ in range(500)}
    assert len(refs) == 500
    assert all(r.REFERENCE_PATTERN.match(x) for x in refs)
    assert not any(ch in x[3:] for x in refs for ch in "ILOU")


@pytest.mark.parametrize(
    ("cur", "tgt", "ok"),
    [
        ("new", "contacted", True),
        ("new", "closed", True),
        ("new", "converted", False),
        ("contacted", "converted", True),
        ("contacted", "closed", True),
        ("contacted", "new", False),
        ("converted", "closed", False),
        ("closed", "new", False),
    ],
)
def test_transitions(cur: str, tgt: str, ok: bool) -> None:
    assert r.can_transition(cur, tgt) is ok
