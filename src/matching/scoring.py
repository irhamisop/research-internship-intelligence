"""Configurable, explainable scoring methodology driven by config/scoring.yaml."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from src.config import ProjectConfig, ScoringWeights
from src.database.models import Opportunity, UserProfile
from src.matching.discipline_matcher import DisciplineAlignmentResult
from src.matching.eligibility import EligibilityResult
from src.matching.funding_matcher import FundingMatchResult
from src.matching.geography_matcher import GeographyMatchResult
from src.matching.skill_matcher import SkillMatchResult


@dataclass
class DimensionScores:
    """All independent compatibility dimensions plus configurable overall weighted score."""

    overall_score: float
    confidence_score: float
    match_classification: str
    academic_compatibility_score: float
    research_alignment_score: float
    technical_skills_score: float
    research_experience_score: float
    geographic_compatibility_score: float
    work_arrangement_score: float
    funding_compatibility_score: float
    supervisor_alignment_score: float
    application_feasibility_score: float
    weights_used: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "overall_score": self.overall_score,
            "confidence_score": self.confidence_score,
            "match_classification": self.match_classification,
            "academic_compatibility": self.academic_compatibility_score,
            "research_alignment": self.research_alignment_score,
            "technical_skills": self.technical_skills_score,
            "research_experience": self.research_experience_score,
            "geographic_compatibility": self.geographic_compatibility_score,
            "work_arrangement": self.work_arrangement_score,
            "funding_compatibility": self.funding_compatibility_score,
            "supervisor_alignment": self.supervisor_alignment_score,
            "application_feasibility": self.application_feasibility_score,
            "weights_used": self.weights_used,
        }


def resolve_weights(user: UserProfile, config: ProjectConfig) -> dict[str, float]:
    """Load weights from config/scoring.yaml and normalize optional user overrides."""
    base: ScoringWeights = config.scoring.weights
    raw: dict[str, float] = {k: float(v) for k, v in base.model_dump().items()}
    if user.custom_scoring_weights:
        for k, v in user.custom_scoring_weights.items():
            if k in raw and isinstance(v, (int, float)) and v >= 0:
                raw[k] = float(v)
    total = sum(raw.values())
    if total <= 0:
        return {k: float(v) for k, v in base.model_dump().items()}
    return {k: round((v / total) * 100.0, 2) for k, v in raw.items()}


def compute_scores(
    *,
    user: UserProfile,
    opportunity: Opportunity,
    config: ProjectConfig,
    eligibility: EligibilityResult,
    discipline_res: DisciplineAlignmentResult,
    skill_res: SkillMatchResult,
    geo_res: GeographyMatchResult,
    funding_res: FundingMatchResult,
    supervisor_score: float,
    supervisor_conf: float,
) -> DimensionScores:
    """Compute explainable dimension scores and weighted overall compatibility score.

    Eligibility is strictly separated from compatibility: an ineligible opportunity still
    receives an accurate compatibility score, while eligibility_status flags disqualification.
    Missing information reduces confidence_score rather than artificially zeroing compatibility.
    """
    weights = resolve_weights(user, config)

    # Application feasibility considers clarity of instructions/deadline & user research readiness
    feasibility = 55.0
    if opportunity.official_url:
        feasibility += 15.0
    if opportunity.application_deadline and not eligibility.is_expired:
        feasibility += 15.0
    if discipline_res.research_experience_score >= 60.0:
        feasibility += 15.0
    if eligibility.is_expired:
        feasibility = 10.0
    feasibility = round(min(100.0, feasibility), 1)

    # Research alignment blends topic match & supervisor/lab alignment
    research_alignment = round(
        0.75 * discipline_res.research_alignment_score + 0.25 * supervisor_score, 1
    )
    # Academic compatibility blends discipline/coursework alignment & research experience readiness
    academic_compat = round(
        0.75 * discipline_res.academic_score + 0.25 * discipline_res.research_experience_score, 1
    )

    overall = (
        (weights["research_interest_alignment"] / 100.0) * research_alignment
        + (weights["academic_eligibility"] / 100.0) * academic_compat
        + (weights["technical_skills_match"] / 100.0) * skill_res.score
        + (weights["funding_suitability"] / 100.0) * funding_res.score
        + (weights["geographic_suitability"] / 100.0) * geo_res.geographic_score
        + (weights["work_arrangement_suitability"] / 100.0) * geo_res.work_arrangement_score
        + (weights["application_feasibility"] / 100.0) * feasibility
    )
    overall = round(overall, 1)

    confidence = round(
        (
            discipline_res.confidence
            + skill_res.confidence
            + geo_res.confidence
            + funding_res.confidence
            + supervisor_conf
            + eligibility.confidence
        )
        / 6.0,
        2,
    )

    thresholds = config.scoring.thresholds
    if overall >= thresholds.excellent_match:
        classification = "excellent_match"
    elif overall >= thresholds.strong_match:
        classification = "strong_match"
    elif overall >= thresholds.possible_match:
        classification = "possible_match"
    elif overall >= thresholds.stretch_opportunity:
        classification = "stretch_opportunity"
    else:
        classification = "low_compatibility"

    return DimensionScores(
        overall_score=overall,
        confidence_score=confidence,
        match_classification=classification,
        academic_compatibility_score=academic_compat,
        research_alignment_score=research_alignment,
        technical_skills_score=skill_res.score,
        research_experience_score=discipline_res.research_experience_score,
        geographic_compatibility_score=geo_res.geographic_score,
        work_arrangement_score=geo_res.work_arrangement_score,
        funding_compatibility_score=funding_res.score,
        supervisor_alignment_score=supervisor_score,
        application_feasibility_score=feasibility,
        weights_used=weights,
    )
