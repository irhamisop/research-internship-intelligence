"""Financial and funding compatibility matcher across Categories A-G (Milestone 4)."""

from __future__ import annotations

from dataclasses import dataclass

from src.database.models import FundingCategory, Opportunity, UserProfile

_CATEGORY_BASE_SCORES: dict[str, float] = {
    "A": 100.0,  # Fully Funded
    "B": 88.0,   # Funded Research
    "C": 68.0,   # Partially Funded
    "D": 74.0,   # Paid Internship
    "E": 52.0,   # Unpaid but Supported
    "F": 15.0,   # Unpaid
    "G": 50.0,   # Unknown (reduces confidence, not an automatic 0)
}


@dataclass
class FundingMatchResult:
    """Financial compatibility score, confidence, and evidence explanation."""

    score: float
    confidence: float
    funding_category: str
    explanation: str


def match_funding(user: UserProfile, opportunity: Opportunity) -> FundingMatchResult:
    """Compare opportunity funding coverage (A-G) against the user's funding requirement."""
    cat = (
        opportunity.funding_category.value
        if isinstance(opportunity.funding_category, FundingCategory)
        else str(opportunity.funding_category or "G")
    )
    req = (user.funding_requirement or "any").strip().lower()

    base = _CATEGORY_BASE_SCORES.get(cat, 50.0)
    confidence = 0.35 if cat == "G" else 0.85
    reasons: list[str] = []

    if cat == "G":
        reasons.append("Funding details are currently unknown/unverified (reduced confidence).")
    else:
        reasons.append(f"Classified as Funding Category {cat}.")

    if opportunity.monthly_stipend is not None:
        reasons.append(f"Stipend: {opportunity.monthly_stipend} {opportunity.currency or ''}".strip() + "/month.")
    if opportunity.accommodation_covered:
        reasons.append("Accommodation covered.")
    if opportunity.international_flights_covered:
        reasons.append("International travel covered.")
    if opportunity.meals_covered:
        reasons.append("Meals covered.")
    if opportunity.insurance_covered:
        reasons.append("Insurance covered.")
    if opportunity.visa_assistance:
        reasons.append("Visa assistance provided.")

    if req == "fully_funded":
        if cat == "A":
            score = 100.0
        elif cat == "B":
            score = 82.0
            reasons.append("Provides stipend and accommodation, though full travel/fees may need verification.")
        elif cat in ("C", "D"):
            score = 55.0
            reasons.append("User prefers fully funded support; partial/stipend-only coverage may leave relocation costs.")
        elif cat in ("E", "F"):
            score = 15.0
            reasons.append("Does not meet user's fully funded requirement.")
        else:
            score = 45.0
    elif req in ("funded", "paid", "stipend"):
        if cat in ("A", "B", "D"):
            score = max(base, 80.0)
        elif cat == "C":
            score = 65.0
        elif cat in ("E", "F"):
            score = 20.0
            reasons.append("Lacks cash stipend required by user.")
        else:
            score = 48.0
    elif req in ("unpaid_ok", "flexible"):
        score = max(base, 60.0) if cat != "F" else 55.0
    else:
        # "any"
        score = base

    return FundingMatchResult(
        score=round(score, 1),
        confidence=confidence,
        funding_category=cat,
        explanation=f"Funding compatibility: {int(round(score))}/100. " + " ".join(reasons),
    )
