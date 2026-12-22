"""Indicative eligibility rules (FR-AGENT-5). Pure functions: card rules + needs profile → result.

Never an approval: the result only says whether the self-reported profile *appears* to meet the
published criteria. The disclaimer travels with every result.
"""

from app.schemas import CardOut, EligibilityResult, NeedsProfileOut, UnmetCriterion

# Ordered weakest → strongest. "unknown" is treated as missing, not as a band.
CIBIL_ORDER = ["no_history", "lt_650", "650_699", "700_749", "750_plus"]
CIBIL_LABEL = {
    "no_history": "no credit history",
    "lt_650": "below 650",
    "650_699": "650 to 699",
    "700_749": "700 to 749",
    "750_plus": "750 or above",
}
FD_NOTE = (
    "Eligible through the FD-backed option: a Nivara fixed deposit of ₹20,000 or more, "
    "with no income proof or credit history needed."
)


def _inr_lakh(amount: int) -> str:
    return f"₹{amount / 100_000:g} lakh a year"


def evaluate(card: CardOut, profile: NeedsProfileOut) -> EligibilityResult:
    rules = card.eligibility
    unmet: list[UnmetCriterion] = []
    missing: list[str] = []
    notes: list[str] = []
    fd_path = False

    # Age
    if profile.age is None:
        missing.append("age")
    elif not rules.min_age <= profile.age <= rules.max_age:
        unmet.append(
            UnmetCriterion(
                criterion="age", required=f"{rules.min_age} to {rules.max_age}", actual=str(profile.age)
            )
        )

    # Employment
    if rules.allowed_employment:
        if profile.employment_type is None:
            missing.append("employment_type")
        elif profile.employment_type not in rules.allowed_employment:
            unmet.append(
                UnmetCriterion(
                    criterion="employment_type",
                    required=" or ".join(rules.allowed_employment),
                    actual=profile.employment_type,
                )
            )

    # Income (an FD-backed card waives the income requirement)
    if rules.min_annual_income_inr:
        income_short = profile.annual_income_inr is not None and (
            profile.annual_income_inr < rules.min_annual_income_inr
        )
        if rules.fd_backed_option and (profile.annual_income_inr is None or income_short):
            fd_path = True
        elif profile.annual_income_inr is None:
            missing.append("annual_income_inr")
        elif income_short:
            unmet.append(
                UnmetCriterion(
                    criterion="annual_income",
                    required=f"at least {_inr_lakh(rules.min_annual_income_inr)}",
                    actual=_inr_lakh(profile.annual_income_inr),
                )
            )

    # Credit score band
    if rules.min_cibil_band and not fd_path:
        band = profile.cibil_band
        if band is None or band == "unknown":
            missing.append("cibil_band")
        elif CIBIL_ORDER.index(band) < CIBIL_ORDER.index(rules.min_cibil_band):
            unmet.append(
                UnmetCriterion(
                    criterion="cibil_score",
                    required=CIBIL_LABEL[rules.min_cibil_band],
                    actual=CIBIL_LABEL[band],
                )
            )
        note = (rules.model_extra or {}).get("min_cibil_note")
        if note and band == rules.min_cibil_band:
            notes.append(f"This card generally needs a CIBIL score of {note}.")

    if fd_path:
        notes.append(FD_NOTE)

    if unmet:
        status = "likely_ineligible"
    elif missing:
        status = "insufficient_info"
    else:
        status = "likely_eligible"
    return EligibilityResult(card_slug=card.slug, status=status, unmet=unmet, missing=missing, notes=notes)


def evaluate_with_alternatives(
    card: CardOut, catalog: list[CardOut], profile: NeedsProfileOut
) -> EligibilityResult:
    result = evaluate(card, profile)
    if result.status != "likely_eligible":
        result.alternatives = [
            c.slug
            for c in catalog
            if c.slug != card.slug and evaluate(c, profile).status == "likely_eligible"
        ]
    return result
