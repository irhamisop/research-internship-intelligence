"""Funding & financial arrangement extractor (Categories A-G)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from src.database.models import FundingCategory

_MONEY_PATTERN = re.compile(
    r"(?P<currency>USD|EUR|GBP|CHF|CAD|JPY|AUD|\$|€|£)\s*(?P<amount>[0-9][0-9,]*(?:\.[0-9]+)?)"
    r"(?:\s*(?:per|/)\s*(?P<period>month|mo|week|wk|hour|hr|year|yr))?",
    re.IGNORECASE,
)

_TRAILING_MONEY_PATTERN = re.compile(
    r"(?P<amount>[0-9][0-9,]*(?:\.[0-9]+)?)\s*(?P<currency>USD|EUR|GBP|CHF|CAD|JPY|AUD)"
    r"(?:\s*(?:per|/)\s*(?P<period>month|mo|week|wk|hour|hr|year|yr))?",
    re.IGNORECASE,
)

_CURRENCY_SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP"}


@dataclass
class ExtractedFunding:
    """Structured funding details inferred strictly from verified text."""

    funding_category: FundingCategory
    monthly_stipend: float | None = None
    currency: str | None = None
    accommodation_covered: bool | None = None
    meals_covered: bool | None = None
    international_flights_covered: bool | None = None
    visa_assistance: bool | None = None
    programme_fees_covered: bool | None = None


def extract_funding(text: str) -> ExtractedFunding:
    """Classify funding strictly from explicit textual evidence without prestige assumptions."""
    lower = text.lower()

    accommodation = any(
        kw in lower
        for kw in ("accommodation", "housing provided", "housing covered", "lodging", "dormitory")
    )
    meals = any(kw in lower for kw in ("meals provided", "meal allowance", "board covered"))
    flights = any(
        kw in lower
        for kw in (
            "travel covered",
            "travel allowance",
            "airfare",
            "international flights",
            "round-trip",
            "flight reimbursement",
        )
    )
    visa = any(kw in lower for kw in ("visa support", "visa assistance", "visa sponsorship"))
    fees = any(
        kw in lower
        for kw in ("no programme fee", "no tuition", "fees covered", "fee waiver", "free of charge")
    )
    explicitly_unpaid = bool(
        re.search(r"\b(unpaid|without stipend|no stipend|no financial support|no salary|volunteer)\b", lower)
    )
    # Strip negative stipend phrases before checking for positive stipend indicators
    cleaned_for_stipend = re.sub(
        r"\b(without stipend|no stipend|no salary|unpaid)\b", "", lower
    )
    has_stipend = bool(
        re.search(r"\b(stipend|living allowance|monthly allowance|salary|paid)\b", cleaned_for_stipend)
    )

    monthly_stipend: float | None = None
    currency: str | None = None
    match = _MONEY_PATTERN.search(text) or _TRAILING_MONEY_PATTERN.search(text)
    if match:
        raw_cur = match.group("currency").upper()
        currency = _CURRENCY_SYMBOLS.get(raw_cur, raw_cur)
        raw_amount = float(match.group("amount").replace(",", ""))
        period = (match.group("period") or "month").lower()
        if period in ("week", "wk"):
            monthly_stipend = round(raw_amount * 4.33, 2)
        elif period in ("year", "yr"):
            monthly_stipend = round(raw_amount / 12.0, 2)
        elif period in ("hour", "hr"):
            monthly_stipend = round(raw_amount * 160.0, 2)
        elif period in ("month", "mo"):
            monthly_stipend = raw_amount
        has_stipend = True

    if explicitly_unpaid and not has_stipend:
        if accommodation or meals or flights:
            category = FundingCategory.E
        else:
            category = FundingCategory.F
    elif has_stipend and accommodation and flights and fees:
        category = FundingCategory.A
    elif has_stipend and accommodation:
        category = FundingCategory.B
    elif accommodation or flights or ("partial" in lower and "fund" in lower):
        category = FundingCategory.C
    elif has_stipend:
        category = FundingCategory.D
    elif meals:
        category = FundingCategory.E
    else:
        category = FundingCategory.G

    return ExtractedFunding(
        funding_category=category,
        monthly_stipend=monthly_stipend,
        currency=currency,
        accommodation_covered=True if accommodation else None,
        meals_covered=True if meals else None,
        international_flights_covered=True if flights else None,
        visa_assistance=True if visa else None,
        programme_fees_covered=True if fees else None,
    )
