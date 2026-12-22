"""Rules over the real seed catalog (ai/datasets/cards.yaml), so these also guard the seed data."""

from pathlib import Path
from typing import Any

import pytest
import yaml

from app.schemas import CardOut, NeedsProfileOut
from app.services.eligibility import evaluate, evaluate_with_alternatives
from app.services.recommendation import interest_tags, recommend

CARDS_YAML = Path(__file__).resolve().parents[3] / "ai" / "datasets" / "cards.yaml"


@pytest.fixture(scope="module")
def catalog() -> list[CardOut]:
    data = yaml.safe_load(CARDS_YAML.read_text(encoding="utf-8"))
    return [CardOut.model_validate(c) for c in data["cards"]]


def card(catalog: list[CardOut], slug: str) -> CardOut:
    return next(c for c in catalog if c.slug == slug)


def profile(**kw: Any) -> NeedsProfileOut:
    return NeedsProfileOut(**kw)


SALARIED_6L = dict(employment_type="salaried", annual_income_inr=600_000, age=30, cibil_band="750_plus")


# ---------------- eligibility ----------------


def test_eligible_when_all_criteria_met(catalog: list[CardOut]) -> None:
    r = evaluate(card(catalog, "cashback-plus"), profile(**SALARIED_6L))
    assert r.status == "likely_eligible" and not r.unmet and not r.missing
    assert "Indicative only" in r.disclaimer


def test_missing_fields_give_insufficient_info(catalog: list[CardOut]) -> None:
    r = evaluate(card(catalog, "voyager"), profile(employment_type="salaried"))
    assert r.status == "insufficient_info"
    assert set(r.missing) == {"age", "annual_income_inr", "cibil_band"}


def test_unknown_cibil_counts_as_missing(catalog: list[CardOut]) -> None:
    r = evaluate(
        card(catalog, "voyager"),
        profile(**{**SALARIED_6L, "annual_income_inr": 1_800_000, "cibil_band": "unknown"}),
    )
    assert r.status == "insufficient_info" and r.missing == ["cibil_band"]


def test_signature_ineligible_on_income_and_cibil_with_alternatives(catalog: list[CardOut]) -> None:
    p = profile(employment_type="salaried", annual_income_inr=250_000, age=30, cibil_band="lt_650")
    r = evaluate_with_alternatives(card(catalog, "signature"), catalog, p)
    assert r.status == "likely_ineligible"
    assert {u.criterion for u in r.unmet} == {"annual_income", "cibil_score"}
    income = next(u for u in r.unmet if u.criterion == "annual_income")
    assert income.required == "at least ₹24 lakh a year" and income.actual == "₹2.5 lakh a year"
    assert r.alternatives == ["spark"]  # only the FD-backed card fits


def test_spark_fd_backed_path_for_student_without_income(catalog: list[CardOut]) -> None:
    r = evaluate(card(catalog, "spark"), profile(employment_type="student", age=20, cibil_band="no_history"))
    assert r.status == "likely_eligible"
    assert any("FD-backed" in n for n in r.notes)


@pytest.mark.parametrize(("age", "ok"), [(20, False), (21, True), (60, True), (61, False)])
def test_age_bounds_inclusive(catalog: list[CardOut], age: int, ok: bool) -> None:
    r = evaluate(card(catalog, "cashback-plus"), profile(**{**SALARIED_6L, "age": age}))
    assert (r.status == "likely_eligible") is ok


def test_employment_not_allowed(catalog: list[CardOut]) -> None:
    r = evaluate(card(catalog, "everyday"), profile(**{**SALARIED_6L, "employment_type": "student"}))
    assert r.status == "likely_ineligible" and r.unmet[0].criterion == "employment_type"


def test_signature_band_note_for_780(catalog: list[CardOut]) -> None:
    r = evaluate(
        card(catalog, "signature"),
        profile(employment_type="self_employed", annual_income_inr=4_000_000, age=45, cibil_band="750_plus"),
    )
    assert r.status == "likely_eligible" and any("780" in n for n in r.notes)


# ---------------- recommendation (eval personas 1-5) ----------------


@pytest.mark.parametrize(
    ("persona", "expected_top"),
    [
        (
            dict(
                employment_type="student",
                age=20,
                existing_cards_count=0,
                cibil_band="no_history",
                primary_goal="my first credit card",
            ),
            "spark",
        ),
        (
            dict(
                employment_type="salaried",
                annual_income_inr=1_800_000,
                age=34,
                cibil_band="750_plus",
                spend_categories=["travel_international", "dining"],
                travel_frequency="few_times_year",
            ),
            "voyager",
        ),
        (
            dict(
                employment_type="salaried",
                annual_income_inr=600_000,
                age=28,
                cibil_band="750_plus",
                spend_categories=["online_shopping", "entertainment"],
            ),
            "cashback-plus",
        ),
        (
            dict(
                employment_type="salaried",
                annual_income_inr=500_000,
                age=38,
                cibil_band="700_749",
                spend_categories=["groceries", "fuel", "utilities"],
                primary_goal="save on family expenses",
            ),
            "everyday",
        ),
        (
            dict(
                employment_type="self_employed",
                annual_income_inr=4_000_000,
                age=45,
                cibil_band="750_plus",
                spend_categories=["travel_international", "dining"],
                travel_frequency="monthly_plus",
                primary_goal="concierge and lounge access",
            ),
            "signature",
        ),
    ],
    ids=["student", "traveller", "online-shopper", "family-spender", "premium"],
)
def test_persona_recommendations(catalog: list[CardOut], persona: dict[str, Any], expected_top: str) -> None:
    result = recommend(catalog, profile(**persona))
    assert result.items[0].slug == expected_top, [(i.slug, i.score) for i in result.items]
    assert result.items[0].eligibility_status == "likely_eligible"
    assert result.items[0].reasons
    assert len(result.items) == 3


def test_ineligible_premium_does_not_win_for_modest_income(catalog: list[CardOut]) -> None:
    p = profile(
        employment_type="salaried",
        annual_income_inr=1_200_000,
        age=30,
        cibil_band="750_plus",
        primary_goal="premium card with concierge and unlimited lounges",
    )
    top = recommend(catalog, p).items[0]
    assert top.slug != "signature" and top.eligibility_status == "likely_eligible"


def test_priority_lowest_fees_prefers_free_card(catalog: list[CardOut]) -> None:
    p = profile(employment_type="salaried", annual_income_inr=400_000, age=26, cibil_band="700_749")
    assert recommend(catalog, p, priority="lowest fees possible").items[0].slug == "spark"


def test_empty_profile_lists_missing_fields_and_still_ranks(catalog: list[CardOut]) -> None:
    result = recommend(catalog, profile())
    assert result.missing_profile_fields == [
        "employment_type",
        "annual_income_inr",
        "spend_categories",
        "age",
    ]
    assert len(result.items) == 3 and all(0 <= i.score <= 1 for i in result.items)


def test_interest_tags_from_profile_and_text() -> None:
    tags = interest_tags(
        profile(
            spend_categories=["travel_international"],
            travel_frequency="few_times_year",
            primary_goal="Cashback on Amazon",
        )
    )
    assert {"travel_international", "lounge", "forex", "cashback", "online_shopping"} <= tags
