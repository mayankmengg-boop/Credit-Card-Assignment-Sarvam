"""Pure lead rules: phone, callback windows, references, status graph (FR-LEAD, invariants 7–10).

No I/O here, so every edge (IST offsets, Sundays, holidays, the 1 h / 14 d limits) is unit-tested directly.
"""

import re
import secrets
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

# ---------------- phone (invariant 7) ----------------

_PHONE_SEPARATORS = re.compile(r"[\s\-().]")
_PHONE_FORMS = re.compile(r"^(?:\+91|0091|91|0)?([6-9]\d{9})$")


def normalize_phone(raw: str) -> str | None:
    """'98765 43210', '098765-43210', '+91 98765 43210', '919876543210' → '+919876543210'. Else None."""
    m = _PHONE_FORMS.match(_PHONE_SEPARATORS.sub("", raw or ""))
    return f"+91{m.group(1)}" if m else None


def mask_phone(e164: str) -> str:
    """'+919876543210' → '+91 ******3210' (for logs and spoken confirmations)."""
    return f"{e164[:3]} ******{e164[-4:]}"


# ---------------- callback windows (FR-LEAD-5) ----------------

BUSINESS_OPEN = time(10, 0)
BUSINESS_CLOSE = time(19, 0)
MIN_LEAD_TIME = timedelta(hours=1)
MAX_HORIZON = timedelta(days=14)
MIN_DURATION = timedelta(minutes=30)
MAX_DURATION = timedelta(minutes=120)
DEFAULT_DURATION = timedelta(minutes=60)
SLOT_STEP = timedelta(minutes=30)

# National holidays on which advisors don't call. Extend yearly (demo data, not a full bank calendar).
BANK_HOLIDAYS: frozenset[date] = frozenset(
    {
        date(2026, 1, 26),
        date(2026, 8, 15),
        date(2026, 10, 2),
        date(2026, 12, 25),
        date(2027, 1, 26),
        date(2027, 8, 15),
        date(2027, 10, 2),
        date(2027, 12, 25),
    }
)


@dataclass(frozen=True)
class Window:
    start: datetime
    end: datetime


def as_ist(dt: datetime) -> datetime:
    """Aware datetimes are converted; a naive one is taken to be IST (what a caller means by '4 pm')."""
    return dt.replace(tzinfo=IST) if dt.tzinfo is None else dt.astimezone(IST)


def is_business_day(d: date) -> bool:
    return d.weekday() != 6 and d not in BANK_HOLIDAYS  # Monday=0 … Sunday=6


def window_problems(start: datetime, end: datetime, now: datetime) -> list[str]:
    """Every rule the window breaks, in plain words the agent can relay. Empty list = valid."""
    start, end, now = as_ist(start), as_ist(end), as_ist(now)
    problems: list[str] = []
    duration = end - start
    if duration < MIN_DURATION or duration > MAX_DURATION:
        problems.append("the window must be between 30 minutes and 2 hours long")
    if start < now + MIN_LEAD_TIME:
        problems.append("the call must start at least 1 hour from now")
    if start > now + MAX_HORIZON:
        problems.append("the call must be within the next 14 days")
    if start.weekday() == 6:
        problems.append("advisors don't call on Sundays")
    elif start.date() in BANK_HOLIDAYS:
        problems.append("that day is a bank holiday")
    if start.date() != end.date() or start.time() < BUSINESS_OPEN or end.time() > BUSINESS_CLOSE:
        problems.append("calls are between 10 am and 7 pm IST")
    return problems


def _ceil_to_step(dt: datetime) -> datetime:
    floor = dt.replace(minute=dt.minute - dt.minute % 30, second=0, microsecond=0)
    return floor if floor == dt else floor + SLOT_STEP


def valid_slots(now: datetime, duration: timedelta) -> list[Window]:
    """All valid windows of `duration` starting on a 30-minute boundary within the horizon."""
    now = as_ist(now)
    first = _ceil_to_step(now + MIN_LEAD_TIME)
    last = now + MAX_HORIZON
    slots: list[Window] = []
    day = first.date()
    while day <= last.date():
        if is_business_day(day):
            t = datetime.combine(day, BUSINESS_OPEN, tzinfo=IST)
            close = datetime.combine(day, BUSINESS_CLOSE, tzinfo=IST)
            while t + duration <= close:
                if first <= t <= last:
                    slots.append(Window(t, t + duration))
                t += SLOT_STEP
        day += timedelta(days=1)
    return slots


def suggest_windows(
    requested_start: datetime | None, duration: timedelta, now: datetime, k: int = 3
) -> list[Window]:
    """The `k` valid windows nearest the requested start, at least an hour apart, in time order."""
    duration = min(max(duration, MIN_DURATION), MAX_DURATION)
    anchor = as_ist(requested_start) if requested_start else as_ist(now)
    ranked = sorted(valid_slots(now, duration), key=lambda w: (abs(w.start - anchor), w.start))
    picked: list[Window] = []
    for w in ranked:
        if all(abs(w.start - p.start) >= timedelta(hours=1) for p in picked):
            picked.append(w)
        if len(picked) == k:
            break
    return sorted(picked, key=lambda w: w.start)


# ---------------- reference (Crockford base32) ----------------

CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
REFERENCE_PATTERN = re.compile(r"^NB-[0-9A-HJKMNP-TV-Z]{6}$")


def new_reference() -> str:
    return "NB-" + "".join(secrets.choice(CROCKFORD) for _ in range(6))


# ---------------- status lifecycle (invariant 10) ----------------

LEAD_TRANSITIONS: dict[str, frozenset[str]] = {
    "new": frozenset({"contacted", "closed"}),
    "contacted": frozenset({"converted", "closed"}),
    "converted": frozenset(),
    "closed": frozenset(),
}


def can_transition(current: str, target: str) -> bool:
    return target in LEAD_TRANSITIONS.get(current, frozenset())
