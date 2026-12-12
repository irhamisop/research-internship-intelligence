"""Explainability, skill gaps, and actionable development recommendations (Milestone 4, Part F)."""

from __future__ import annotations

from typing import Any

from src.database.models import Opportunity, UserProfile
from src.matching.discipline_matcher import DisciplineAlignmentResult
from src.matching.eligibility import EligibilityResult
from src.matching.funding_matcher import FundingMatchResult
from src.matching.geography_matcher import GeographyMatchResult
from src.matching.scoring import DimensionScores
from src.matching.skill_matcher import SkillMatchResult


def build_match_explanation_and_gaps(
    *,
    user: UserProfile,
    opportunity: Opportunity,
    eligibility: EligibilityResult,
    scores: DimensionScores,
    discipline_res: DisciplineAlignmentResult,
    skill_res: SkillMatchResult,
    geo_res: GeographyMatchResult,
    funding_res: FundingMatchResult,
    supervisor_explanation: str,
) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    """Build per-score explanations, structured skill gaps, and improvement recommendations."""
    explanations = {
        "overall": (
            f"Overall compatibility: {scores.overall_score}/100 ({scores.match_classification}), "
            f"confidence: {scores.confidence_score:.2f}. "
            f"Eligibility status: {eligibility.status}."
        ),
        "eligibility": eligibility.explanation,
        "academic_compatibility": discipline_res.academic_explanation,
        "research_alignment": discipline_res.research_explanation,
        "technical_skills": skill_res.explanation,
        "research_experience": discipline_res.experience_explanation,
        "geographic_compatibility": geo_res.explanation,
        "funding_compatibility": funding_res.explanation,
        "supervisor_alignment": supervisor_explanation,
        "application_feasibility": (
            f"Application feasibility: {int(round(scores.application_feasibility_score))}/100."
        ),
    }

    existing_strengths: list[str] = []
    if skill_res.exact_matches:
        existing_strengths.append(f"Demonstrated required skills: {', '.join(skill_res.exact_matches)}")
    if skill_res.transferable_matches:
        existing_strengths.append(
            "Transferable skills: "
            + ", ".join(f"{t['user_skill']} -> {t['required']}" for t in skill_res.transferable_matches)
        )
    if discipline_res.matched_topics:
        existing_strengths.append(f"Shared research focus: {', '.join(discipline_res.matched_topics[:5])}")
    if scores.academic_compatibility_score >= 70:
        existing_strengths.append(f"Strong academic background alignment for {opportunity.discipline}.")
    if user.has_publications:
        existing_strengths.append("Prior publication/preprint record strengthens research profile.")

    missing_academic: list[str] = []
    if opportunity.academic_requirements and not user.gpa and "gpa" in opportunity.academic_requirements.lower():
        missing_academic.append(f"Verify GPA meets stated standard ({opportunity.academic_requirements}).")
    if not user.relevant_coursework:
        missing_academic.append("Add relevant upper-level coursework to strengthen academic review.")

    suggested_projects: list[str] = []
    if skill_res.missing_skills:
        suggested_projects.append(
            f"Build a reproducible mini-project applying {', '.join(skill_res.missing_skills[:2])} "
            f"to a {opportunity.discipline} problem."
        )
    elif not (user.research_projects or user.completed_projects):
        suggested_projects.append(
            f"Publish 1-2 well-documented {opportunity.discipline} code or simulation projects on GitHub."
        )

    topics_to_explore = [
        area
        for area in (opportunity.research_areas or ([opportunity.research_topic] if opportunity.research_topic else []))
        if area and area.lower() not in " ".join(user.research_topics or []).lower()
    ][:4]

    relevant_coursework: list[str] = []
    if scores.academic_compatibility_score < 70:
        relevant_coursework.append(
            f"Complete core methodology or advanced elective coursework in {opportunity.discipline}."
        )

    portfolio_improvements: list[str] = []
    if not user.github_url and not user.portfolio_url:
        portfolio_improvements.append("Add a public GitHub or personal research portfolio URL.")
    if not user.publications and not user.has_prior_research:
        portfolio_improvements.append("Include a concise technical report or project writeup demonstrating research methodology.")

    barriers = list(eligibility.disqualifying_reasons) + list(eligibility.uncertain_factors)

    recommendations: list[str] = []
    if skill_res.missing_skills:
        recommendations.append(
            f"Close technical skill gaps in {', '.join(skill_res.missing_skills)} via targeted projects or coursework."
        )
    if suggested_projects:
        recommendations.extend(suggested_projects)
    if portfolio_improvements:
        recommendations.extend(portfolio_improvements)
    if eligibility.missing_info_fields:
        recommendations.append(
            f"Verify unconfirmed programme details ({', '.join(eligibility.missing_info_fields[:3])}) on the official page before applying."
        )
    if not recommendations:
        recommendations.append("Tailor your statement of purpose and CV to highlight your matching projects and research interests.")

    gap_analysis = {
        "existing_strengths": existing_strengths,
        "missing_technical_skills": skill_res.missing_skills,
        "transferable_skills": skill_res.transferable_matches,
        "missing_academic_requirements": missing_academic,
        "suggested_projects": suggested_projects,
        "research_topics_to_explore": topics_to_explore,
        "relevant_coursework": relevant_coursework,
        "portfolio_improvements": portfolio_improvements,
        "potential_eligibility_barriers": barriers,
    }

    return explanations, gap_analysis, recommendations
