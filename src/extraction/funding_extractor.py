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

_NEGATIVE_PREFIX = r"(?:no|not|without|excluding|except|zero)\s+(?:\w+\s+){0,2}"


def _has_positive_benefit(lower: str, keywords: tuple[str, ...]) -> bool:
    """Return True if any keyword appears without an immediately preceding negation or trailing 'not covered/provided'."""
    for kw in keywords:
        for m in re.finditer(re.escape(kw), lower):
            start, end = m.start(), m.end()
            before = lower[max(0, start - 32) : start]
            after = lower[end : min(len(lower), end + 24)]
            if re.search(rf"{_NEGATIVE_PREFIX}$", before):
                continue
            if re.match(r"^\s*(?:is|are)?\s*(?:not\s+(?:covered|provided|included|available)|unavailable)", after):
                continue
            return True
    return False


@dataclass
class ExtractedFunding:
    """Structured funding details inferred strictly from verified text."""

    funding_category: FundingCategory
    monthly_stipend: float | None = None
    currency: str | None = None
    original_amount: float | None = None
    original_frequency: str | None = None
    stipend_assumption: str | None = None
    accommodation_covered: bool | None = None
    meals_covered: bool | None = None
    international_flights_covered: bool | None = None
    insurance_covered: bool | None = None
    visa_assistance: bool | None = None
    programme_fees_covered: bool | None = None


def extract_funding(text: str) -> ExtractedFunding:
    """Classify funding strictly from explicit textual evidence without prestige assumptions."""
    lower = text.lower()

    accommodation = _has_positive_benefit(
        lower, ("accommodation", "housing provided", "housing covered", "lodging", "dormitory")
    )
    meals = _has_positive_benefit(lower, ("meals provided", "meal allowance", "board covered"))
    flights = _has_positive_benefit(
        lower,
        (
            "travel covered",
            "travel allowance",
            "travel grant",
            "airfare",
            "international flights",
            "round-trip",
            "flight reimbursement",
        ),
    )
    insurance = _has_positive_benefit(
        lower, ("health insurance", "medical insurance", "insurance covered", "insurance provided")
    )
    visa = _has_positive_benefit(
        lower, ("visa support", "visa assistance", "visa sponsorship")
    )
    fees = _has_positive_benefit(
        lower, ("no programme fee", "no tuition", "fees covered", "fee waiver", "free of charge")
    )
    explicitly_unpaid = bool(
        re.search(
            r"\b(unpaid|without stipend|no stipend|no financial support|no salary|volunteer)\b",
            lower,
        )
    )
    cleaned_for_stipend = re.sub(
        r"\b(without stipend|no stipend|no salary|unpaid)\b", "", lower
    )
    has_stipend = bool(
        re.search(r"\b(stipend|living allowance|monthly allowance|salary|paid)\b", cleaned_for_stipend)
    )

    monthly_stipend: float | None = None
    currency: str | None = None
    original_amount: float | None = None
    original_frequency: str | None = None
    stipend_assumption: str | None = None

    match = _MONEY_PATTERN.search(text) or _TRAILING_MONEY_PATTERN.search(text)
    if match:
        raw_cur = match.group("currency").upper()
        currency = _CURRENCY_SYMBOLS.get(raw_cur, raw_cur)
        raw_amount = float(match.group("amount").replace(",", ""))
        raw_period = (match.group("period") or "month").lower()

        # Check if the matched monetary figure is a one-off travel/relocation grant on an unpaid role
        context_around = lower[max(0, match.start() - 30) : min(len(lower), match.end() + 30)]
        is_non_stipend_grant = explicitly_unpaid and any(
            kw in context_around for kw in ("travel", "flight", "airfare", "relocation", "grant")
        )

        if not is_non_stipend_grant:
            original_amount = raw_amount
            if raw_period in ("week", "wk"):
                original_frequency = "week"
                monthly_stipend = round(raw_amount * 4.33, 2)
                stipend_assumption = "Estimated monthly stipend from weekly rate (* 4.33 weeks/month)."
            elif raw_period in ("year", "yr"):
                original_frequency = "year"
                monthly_stipend = round(raw_amount / 12.0, 2)
                stipend_assumption = "Estimated monthly stipend from annual rate (/ 12 months)."
            elif raw_period in ("hour", "hr"):
                original_frequency = "hour"
                monthly_stipend = round(raw_amount * 160.0, 2)
                stipend_assumption = "Estimated monthly stipend from hourly rate (* 160 hours/month)."
            else:
                original_frequency = "month" if match.group("period") else "unspecified"
                monthly_stipend = raw_amount
                if original_frequency == "unspecified":
                    stipend_assumption = "Payment frequency not explicitly stated; treated as monthly."
            has_stipend = True

    if explicitly_unpaid and not has_stipend:
        if accommodation or meals or flights or insurance:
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
    elif meals or insurance:
        category = FundingCategory.E
    else:
        category = FundingCategory.G

    return ExtractedFunding(
        funding_category=category,
        monthly_stipend=monthly_stipend,
        currency=currency,
        original_amount=original_amount,
        original_frequency=original_frequency,
        stipend_assumption=stipend_assumption,
        accommodation_covered=True if accommodation else None,
        meals_covered=True if meals else None,
        international_flights_covered=True if flights else None,
        insurance_covered=True if insurance else None,
        visa_assistance=True if visa else None,
        programme_fees_covered=True if fees else None,
    )
