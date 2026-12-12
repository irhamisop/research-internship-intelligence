"""Geographic and work-arrangement compatibility matcher (Milestone 4)."""

from __future__ import annotations

from dataclasses import dataclass

from src.database.models import Opportunity, UserProfile, WorkArrangement


@dataclass
class GeographyMatchResult:
    """Geographic and work-arrangement compatibility scores and explanation."""

    geographic_score: float
    work_arrangement_score: float
    confidence: float
    explanation: str


def match_geography(user: UserProfile, opportunity: Opportunity) -> GeographyMatchResult:
    """Evaluate location, international eligibility, relocation, visa support, and work mode."""
    pref_regions = [r.strip().lower() for r in (user.preferred_regions or []) if r.strip()]
    pref_countries = [c.strip().lower() for c in (user.preferred_countries or []) if c.strip()]
    pref_modes = [m.strip().lower() for m in (user.preferred_work_arrangements or []) if m.strip()]
    user_country = (user.country_of_residence or user.study_country or "").strip().lower()

    opp_country = (opportunity.country or "").strip().lower()
    opp_region = (opportunity.region or "").strip().lower()
    opp_mode = (
        opportunity.work_arrangement.value
        if isinstance(opportunity.work_arrangement, WorkArrangement)
        else str(opportunity.work_arrangement or "unknown")
    ).lower()

    # 1. Geographic score
    geo_reasons: list[str] = []
    missing_geo = 0
    if opp_mode == "fully_remote":
        geo_score = 95.0
        geo_reasons.append("Fully remote opportunity eliminates geographic relocation barriers.")
    elif not opp_country and not opp_region:
        geo_score = 55.0
        missing_geo += 1
        geo_reasons.append("Opportunity location is unspecified (reduced confidence).")
    else:
        country_match = bool(opp_country and opp_country in pref_countries)
        region_match = bool(opp_region and opp_region in pref_regions)
        domestic = bool(user_country and opp_country and user_country == opp_country)

        if country_match or domestic:
            geo_score = 95.0
            geo_reasons.append(f"Location ({opportunity.country}) directly matches user preference/residence.")
        elif region_match:
            geo_score = 85.0
            geo_reasons.append(f"Region ({opportunity.region}) matches user's preferred regions.")
        elif not pref_countries and not pref_regions:
            geo_score = 75.0
            geo_reasons.append(f"Located in {opportunity.country or opportunity.region}; user has no strict geographic filter.")
        else:
            geo_score = 40.0
            geo_reasons.append(
                f"Located in {opportunity.country or opportunity.region}, outside stated preferred regions/countries."
            )

        if opportunity.open_to_international is True:
            geo_score = min(100.0, geo_score + 5.0)
            geo_reasons.append("Open to international applicants.")
        if opportunity.visa_assistance is True and not domestic:
            geo_score = min(100.0, geo_score + 5.0)
            geo_reasons.append("Visa assistance noted.")

    # 2. Work arrangement score
    if opp_mode == "unknown":
        mode_score = 60.0
        missing_geo += 1
        geo_reasons.append("Work arrangement is currently unverified.")
    elif not pref_modes or opp_mode in pref_modes or opp_mode == "flexible":
        mode_score = 95.0
        geo_reasons.append(f"Work arrangement ({opp_mode}) aligns with user preference.")
    elif opp_mode == "hybrid" and ("on_site" in pref_modes or "fully_remote" in pref_modes):
        mode_score = 70.0
        geo_reasons.append("Hybrid work arrangement partially aligns with user preference.")
    else:
        mode_score = 35.0
        geo_reasons.append(f"Work arrangement ({opp_mode}) differs from preferred ({', '.join(pref_modes)}).")

    confidence = round(max(0.35, 0.9 - 0.25 * missing_geo), 2)
    return GeographyMatchResult(
        geographic_score=round(geo_score, 1),
        work_arrangement_score=round(mode_score, 1),
        confidence=confidence,
        explanation=(
            f"Geographic compatibility: {int(round(geo_score))}/100, "
            f"Work mode: {int(round(mode_score))}/100. " + " ".join(geo_reasons)
        ),
    )
