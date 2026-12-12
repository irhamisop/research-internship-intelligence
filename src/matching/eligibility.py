"""Deterministic eligibility analysis and expired-opportunity detection (Milestone 4)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from src.database.models import Opportunity, UserProfile

ELIGIBLE = "eligible"
LIKELY_ELIGIBLE = "likely_eligible"
ELIGIBILITY_UNCERTAIN = "eligibility_uncertain"
INELIGIBLE = "ineligible"
INSUFFICIENT_INFORMATION = "insufficient_information"

_GPA_RE = re.compile(r"\b(?:GPA|CGPA)\s*(?:of|>=|>|:)?\s*(\d+(?:\.\d+)?)(?:\s*/\s*(\d+(?:\.\d+)?))?", re.IGNORECASE)
_DATE_ISO_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_MONTH_DAY_YEAR_RE = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|October|November|December|"
    r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b",
    re.IGNORECASE,
)
_DAY_MONTH_YEAR_RE = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(January|February|March|April|May|June|July|August|September|October|November|December|"
    r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\s+(\d{4})\b",
    re.IGNORECASE,
)

_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}


@dataclass
class EligibilityResult:
    """Structured eligibility decision separated strictly from compatibility scoring."""

    status: str  # eligible | likely_eligible | eligibility_uncertain | ineligible | insufficient_information
    is_expired: bool = False
    disqualifying_reasons: list[str] = field(default_factory=list)
    uncertain_factors: list[str] = field(default_factory=list)
    satisfied_checks: list[str] = field(default_factory=list)
    missing_info_fields: list[str] = field(default_factory=list)
    confidence: float = 0.5
    explanation: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "is_expired": self.is_expired,
            "disqualifying_reasons": self.disqualifying_reasons,
            "uncertain_factors": self.uncertain_factors,
            "satisfied_checks": self.satisfied_checks,
            "missing_info_fields": self.missing_info_fields,
            "confidence": self.confidence,
            "explanation": self.explanation,
        }


def parse_deadline_date(deadline_str: str | None) -> date | None:
    """Parse common deadline formats into a date when explicit year is present."""
    if not deadline_str:
        return None
    iso = _DATE_ISO_RE.search(deadline_str)
    if iso:
        try:
            return date.fromisoformat(iso.group(1))
        except ValueError:
            pass
    mdy = _MONTH_DAY_YEAR_RE.search(deadline_str)
    if mdy:
        month = _MONTHS.get(mdy.group(1).lower())
        if month:
            try:
                return date(int(mdy.group(3)), month, int(mdy.group(2)))
            except ValueError:
                pass
    dmy = _DAY_MONTH_YEAR_RE.search(deadline_str)
    if dmy:
        month = _MONTHS.get(dmy.group(2).lower())
        if month:
            try:
                return date(int(dmy.group(3)), month, int(dmy.group(1)))
            except ValueError:
                pass
    return None


def is_opportunity_expired(opportunity: Opportunity, *, reference_date: date | None = None) -> bool:
    """Return True if the opportunity is flagged expired or its explicit deadline has passed."""
    if getattr(opportunity, "is_expired", False):
        return True
    parsed = parse_deadline_date(opportunity.application_deadline)
    if parsed is None:
        return False
    today = reference_date or datetime.now(UTC).date()
    return parsed < today


_COUNTRY_ALIASES: dict[str, str] = {
    "us": "united states",
    "usa": "united states",
    "u.s.": "united states",
    "u.s.a.": "united states",
    "uk": "united kingdom",
    "gb": "united kingdom",
    "de": "germany",
    "ch": "switzerland",
    "ca": "canada",
    "in": "india",
    "cn": "china",
    "jp": "japan",
    "fr": "france",
    "sg": "singapore",
}


def _norm_country(val: str | None) -> str:
    cleaned = (val or "").strip().lower()
    return _COUNTRY_ALIASES.get(cleaned, cleaned)


def _parse_gpa_value(gpa_str: str | None) -> tuple[float, float] | None:
    if not gpa_str:
        return None
    m = _GPA_RE.search(gpa_str) or re.match(r"^\s*(\d+(?:\.\d+)?)(?:\s*/\s*(\d+(?:\.\d+)?))?\s*$", gpa_str)
    if not m:
        return None
    val = float(m.group(1))
    scale = float(m.group(2)) if m.group(2) else (4.0 if val <= 4.3 else 10.0)
    return val, scale


def analyze_eligibility(
    user: UserProfile,
    opportunity: Opportunity,
    *,
    reference_date: date | None = None,
) -> EligibilityResult:
    """Evaluate all eligibility rules independently of compatibility scores.

    Never treats missing information as proof of eligibility.
    """
    disqualifiers: list[str] = []
    uncertain: list[str] = []
    satisfied: list[str] = []
    missing: list[str] = []

    today = reference_date or datetime.now(UTC).date()

    # 1. Application deadline / expiration check
    expired = is_opportunity_expired(opportunity, reference_date=today)
    if expired:
        disqualifiers.append(
            f"Application deadline has expired ({opportunity.application_deadline or 'marked closed'})."
        )
    elif opportunity.application_deadline:
        satisfied.append(f"Deadline not expired ({opportunity.application_deadline}).")
    else:
        missing.append("application_deadline")

    # 2. Academic level & degree check
    user_level = (user.educational_level or "").lower()
    is_user_ug = bool(
        re.search(r"\b(undergrad(?:uate)?|bachelor(?:'s)?|bsc|beng|b\.?tech|ba)\b", user_level)
    )
    is_user_grad = bool(
        re.search(r"\b(master(?:'s)?|msc|meng|phd|doctoral|graduate|postgrad(?:uate)?)\b", user_level)
    )

    if opportunity.undergraduate_eligible is not None or opportunity.graduate_eligible is not None:
        if is_user_ug and opportunity.undergraduate_eligible is False:
            disqualifiers.append("Opportunity explicitly excludes undergraduate applicants.")
        elif is_user_grad and opportunity.graduate_eligible is False and opportunity.undergraduate_eligible is True:
            disqualifiers.append("Opportunity is restricted to undergraduate students only.")
        elif (is_user_ug and opportunity.undergraduate_eligible) or (
            is_user_grad and opportunity.graduate_eligible
        ):
            satisfied.append(f"Academic level ({user.educational_level}) matches eligibility.")
        else:
            uncertain.append("Academic level alignment requires manual verification.")
    else:
        req_text = (opportunity.academic_requirements or "").lower()
        has_ug_req = bool(re.search(r"\b(undergraduate|bachelor(?:'s)?)\b", req_text))
        has_grad_req = bool(re.search(r"\b(?:graduate|master|phd|doctoral)\b", req_text))
        if has_ug_req and not has_grad_req and is_user_grad and not is_user_ug:
            disqualifiers.append("Opportunity academic requirements specify undergraduate students.")
        elif re.search(r"\b(?:phd|doctoral)\b", req_text) and not has_ug_req and is_user_ug:
            disqualifiers.append("Opportunity academic requirements specify PhD/doctoral students.")
        elif req_text:
            satisfied.append("Academic requirements text does not conflict with user level.")
        else:
            missing.append("academic_level_eligibility")

    # 3. Graduation year check (only disqualify if explicitly graduated before cycle)
    if user.expected_graduation_year is not None:
        if user.expected_graduation_year < today.year and is_user_ug and opportunity.undergraduate_eligible:
            uncertain.append(
                f"Expected graduation year ({user.expected_graduation_year}) may precede current cycle."
            )
        else:
            satisfied.append(f"Expected graduation year ({user.expected_graduation_year}) recorded.")

    # 4. Nationality, citizenship, country of residence, and international eligibility
    user_nat = _norm_country(user.nationality)
    user_res = _norm_country(user.country_of_residence or user.study_country)
    opp_country = _norm_country(opportunity.country)
    elig_nats = [_norm_country(n) for n in (opportunity.eligible_nationalities or []) if n.strip()]

    if elig_nats:
        if user_nat:
            if user_nat in elig_nats or "all" in elig_nats or "international" in elig_nats:
                satisfied.append(f"Nationality ({user.nationality}) is in eligible list.")
            else:
                disqualifiers.append(
                    f"Nationality ({user.nationality}) is outside restricted eligible nationalities: "
                    f"{', '.join(opportunity.eligible_nationalities)}."
                )
        else:
            uncertain.append("Nationality restriction exists, but user nationality is not provided.")
            missing.append("user_nationality")
    elif opportunity.open_to_international is False:
        if opp_country and user_nat and user_nat != opp_country and user_res != opp_country:
            disqualifiers.append(
                f"Opportunity is closed to international applicants outside {opportunity.country}."
            )
        elif not user_nat and not user_res:
            uncertain.append("Opportunity is domestic-only and user country/nationality is unspecified.")
            missing.append("user_country_or_nationality")
        elif opp_country and (user_nat == opp_country or user_res == opp_country):
            satisfied.append(f"Matches domestic eligibility for {opportunity.country}.")
    elif opportunity.open_to_international is True:
        satisfied.append("Explicitly open to international applicants.")
    else:
        if opp_country and user_res and opp_country != user_res:
            uncertain.append(f"International eligibility for {opportunity.country} is unverified.")
        missing.append("international_eligibility")

    # 5. University restrictions
    if opportunity.university_restrictions:
        uni_rest = opportunity.university_restrictions.lower()
        user_uni = (user.institution or "").lower()
        if user_uni and user_uni in uni_rest:
            satisfied.append(f"Institution ({user.institution}) satisfies university restriction.")
        elif user_uni:
            uncertain.append(
                f"University restriction noted ('{opportunity.university_restrictions}'); verify if {user.institution} qualifies."
            )
        else:
            missing.append("user_institution")

    # 6. Visa / work authorisation check
    if opportunity.visa_requirements or opportunity.work_authorisation:
        if opp_country and user_nat and opp_country != user_nat and opportunity.visa_assistance is False:
            uncertain.append("Work authorisation/visa required and visa assistance is not provided.")
        elif opportunity.visa_assistance is True:
            satisfied.append("Visa assistance noted for international/relocating applicants.")
        else:
            uncertain.append("Visa/work authorisation rules specified; verify individual eligibility.")

    # 7. GPA requirement check (only when both opportunity min GPA and user GPA are known;
    #    note: skip direct numeric comparison if scales differ, e.g. German 1.0-5.0 vs 4.0)
    opp_gpa = _parse_gpa_value(opportunity.academic_requirements)
    usr_gpa = _parse_gpa_value(user.gpa)
    if opp_gpa is not None:
        if usr_gpa is None:
            uncertain.append(f"Minimum GPA requirement ({opp_gpa[0]}/{opp_gpa[1]}) specified, but user GPA is unknown.")
            missing.append("user_gpa")
        else:
            u_val, u_scale = usr_gpa
            o_val, o_scale = opp_gpa
            if abs(u_scale - o_scale) < 0.5:
                if u_val < o_val:
                    disqualifiers.append(f"User GPA ({u_val}/{u_scale}) is below stated requirement ({o_val}/{o_scale}).")
                else:
                    satisfied.append(f"GPA ({u_val}/{u_scale}) meets stated requirement ({o_val}/{o_scale}).")
            else:
                uncertain.append(f"GPA scale conversion required (user {u_val}/{u_scale} vs required {o_val}/{o_scale}).")

    # 8. Prior research experience requirement check (respect negations)
    req_lower = (opportunity.academic_requirements or "").lower() + " " + (opportunity.description or "").lower()
    has_negated_prior = bool(
        re.search(r"\b(?:no|not|without)\s+prior\s+research\s+experience\s+required\b", req_lower)
        or "prior research experience: none" in req_lower
    )
    if not has_negated_prior and (
        "prior research experience required" in req_lower
        or "previous research experience required" in req_lower
    ):
        if user.has_prior_research or (user.previous_research_experience or []):
            satisfied.append("Satisfies stated prior research experience requirement.")
        else:
            disqualifiers.append("Requires prior formal research experience, which is not documented.")

    # 8b. Age restriction check
    if opportunity.age_restriction:
        uncertain.append(f"Age restriction specified ({opportunity.age_restriction}); verify applicant eligibility.")

    # 9. Required technical skills check (informational unless mandatory)
    opp_skills = [s.lower() for s in (opportunity.required_skills or [])]
    user_skills = {s.lower() for s in (user.standardized_skills or [])}
    if opp_skills:
        matched = [s for s in opp_skills if s in user_skills]
        if matched:
            satisfied.append(f"Demonstrates {len(matched)}/{len(opp_skills)} listed technical skills.")
        else:
            uncertain.append("None of the opportunity's listed technical skills are directly demonstrated.")

    # Determine final classification (never assume missing info == eligible)
    if disqualifiers:
        status = INELIGIBLE
    elif len(missing) >= 3 and len(satisfied) <= 1 and not uncertain:
        status = INSUFFICIENT_INFORMATION
    elif uncertain or len(missing) >= 2:
        if uncertain:
            status = ELIGIBILITY_UNCERTAIN
        elif len(missing) > len(satisfied):
            status = INSUFFICIENT_INFORMATION
        else:
            status = LIKELY_ELIGIBLE
    elif len(satisfied) >= 2 and not missing:
        status = ELIGIBLE
    elif len(satisfied) >= 1:
        status = LIKELY_ELIGIBLE
    else:
        status = INSUFFICIENT_INFORMATION

    confidence = round(max(0.2, min(0.95, 0.85 - 0.12 * len(missing) - 0.08 * len(uncertain))), 2)

    if disqualifiers:
        explanation = "Ineligible: " + " ".join(disqualifiers)
    elif status == ELIGIBLE:
        explanation = "Eligible: " + "; ".join(satisfied)
    elif status == LIKELY_ELIGIBLE:
        explanation = "Likely eligible (" + "; ".join(satisfied) + ")."
        if missing:
            explanation += f" Unverified fields: {', '.join(missing)}."
    elif status == ELIGIBILITY_UNCERTAIN:
        explanation = "Eligibility uncertain: " + "; ".join(uncertain or missing)
    else:
        explanation = "Insufficient information to verify eligibility (" + ", ".join(missing) + ")."

    return EligibilityResult(
        status=status,
        is_expired=expired,
        disqualifying_reasons=disqualifiers,
        uncertain_factors=uncertain,
        satisfied_checks=satisfied,
        missing_info_fields=missing,
        confidence=confidence,
        explanation=explanation,
    )
