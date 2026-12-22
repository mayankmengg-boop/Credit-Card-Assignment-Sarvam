"""Rules-based card ranking (FR-AGENT-3). Pure functions: catalog + needs profile → ranked cards.

The model decides *how* to pitch; this decides *what* fits, so recommendations are explainable and
can't drift to cards the caller is clearly not eligible for.
"""

import re

from app.schemas import CardOut, NeedsProfileOut, RecommendationItem, RecommendationResult
from app.services.eligibility import evaluate

# Free-text cues (primary_goal / priority) → catalog `best_for` tags.
_KEYWORD_TAGS: list[tuple[str, tuple[str, ...]]] = [
    (r"cash ?back", ("cashback",)),
    (r"lounge", ("lounge",)),
    (r"abroad|international|overseas|forex|foreign", ("travel_international", "forex")),
    (r"travel|flight|trip|holiday|vacation|miles", ("travel_international", "travel_domestic")),
    (r"no (annual )?fee|free|low(est)? fee|cheap|zero fee|don'?t want to pay", ("low_fees",)),
    (r"first (credit )?card|new to credit|no credit|build (my )?credit", ("first_card", "new_to_credit")),
    (r"student|college", ("students",)),
    (r"online|shopping|amazon|flipkart|e-?commerce", ("online_shopping",)),
    (r"grocer", ("groceries",)),
    (r"fuel|petrol|diesel", ("fuel",)),
    (r"bill|utilit|electricity", ("utilities",)),
    (r"concierge", ("concierge",)),
    (r"premium|luxury|exclusive|golf", ("premium",)),
    (r"dining|restaurant|food", ("dining",)),
    (r"family|add-?on", ("family",)),
    (r"movie|entertainment|ott|stream", ("entertainment",)),
]

_TAG_PHRASES = {
    "travel_international": "international travel",
    "travel_domestic": "domestic travel",
    "lounge": "airport lounge access",
    "forex": "a low forex markup",
    "online_shopping": "online shopping",
    "cashback": "simple cashback",
    "groceries": "groceries",
    "fuel": "fuel",
    "utilities": "utility bills",
    "low_fees": "no fees",
    "first_card": "a first credit card",
    "new_to_credit": "building credit history",
    "students": "students",
    "premium": "premium benefits",
    "concierge": "concierge service",
    "dining": "dining",
    "family": "family add-on cards",
    "entertainment": "entertainment",
}

_ELIGIBILITY_FACTOR = {"likely_eligible": 1.0, "insufficient_info": 0.85, "likely_ineligible": 0.3}
_KEY_FIELDS = ("employment_type", "annual_income_inr", "spend_categories", "age")


def interest_tags(profile: NeedsProfileOut, priority: str | None = None) -> set[str]:
    tags: set[str] = set(profile.spend_categories or [])
    if profile.travel_frequency in ("few_times_year", "monthly_plus"):
        tags.add("lounge")
        if "travel_international" in tags:
            tags.add("forex")
    if (
        profile.existing_cards_count == 0
        or profile.cibil_band == "no_history"
        or profile.employment_type == "student"
    ):
        tags.update({"first_card", "new_to_credit"})
    if profile.employment_type == "student":
        tags.add("students")
    text = " ".join(t for t in (profile.primary_goal, priority) if t).lower()
    for pattern, mapped in _KEYWORD_TAGS:
        if re.search(pattern, text):
            tags.update(mapped)
    return tags


def _score(card: CardOut, profile: NeedsProfileOut, interests: set[str]) -> tuple[float, list[str], str]:
    eligibility = evaluate(card, profile)
    matched = [t for t in card.best_for if t in interests]
    need = min(1.0, len(matched) / max(1, min(3, len(interests)))) if interests else 0.3

    bonus = penalty = 0.0
    income = profile.annual_income_inr
    if income:
        min_income = card.eligibility.min_annual_income_inr or 0
        if card.tier == "premium" and min_income and income >= 1.5 * min_income:
            bonus += 0.1
        if card.annual_fee_inr > 0.02 * income:
            penalty += 0.15  # fee is large relative to income
    if "low_fees" in interests and card.annual_fee_inr == 0:
        bonus += 0.1

    raw = max(0.0, min(1.0, 0.2 + 0.6 * need + bonus - penalty))
    score = round(raw * _ELIGIBILITY_FACTOR[eligibility.status], 3)

    reasons = [f"Matches your interest in {_TAG_PHRASES.get(t, t.replace('_', ' '))}." for t in matched[:3]]
    if card.annual_fee_inr == 0:
        reasons.append("Lifetime free: no joining or annual fee.")
    elif card.fee_waiver_spend_inr:
        reasons.append(f"Annual fee waived on ₹{card.fee_waiver_spend_inr:,} yearly spend.")
    reasons.extend(eligibility.notes)
    if eligibility.status == "likely_ineligible":
        reasons.append("Caller may not meet: " + ", ".join(u.criterion for u in eligibility.unmet) + ".")
    return score, reasons, eligibility.status


def recommend(
    catalog: list[CardOut], profile: NeedsProfileOut, priority: str | None = None, limit: int = 3
) -> RecommendationResult:
    interests = interest_tags(profile, priority)
    scored = []
    for card in catalog:
        score, reasons, status = _score(card, profile, interests)
        scored.append((score, -card.annual_fee_inr, card, reasons, status))
    scored.sort(key=lambda s: (s[0], s[1]), reverse=True)  # higher score, then lower fee
    items = [
        RecommendationItem(slug=c.slug, name=c.name, score=score, reasons=reasons, eligibility_status=status)
        for score, _, c, reasons, status in scored[:limit]
    ]
    missing = [f for f in _KEY_FIELDS if getattr(profile, f) in (None, [])]
    return RecommendationResult(items=items, missing_profile_fields=missing)
