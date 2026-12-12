"""Opportunity matching, eligibility checking, and ranking package."""

from src.matching.discipline_matcher import DisciplineAlignmentResult, match_discipline_and_research
from src.matching.eligibility import (
    ELIGIBLE,
    ELIGIBILITY_UNCERTAIN,
    INELIGIBLE,
    INSUFFICIENT_INFORMATION,
    LIKELY_ELIGIBLE,
    EligibilityResult,
    analyze_eligibility,
    is_opportunity_expired,
    parse_deadline_date,
)
from src.matching.engine import MatchFilters, MatchingEngine, build_opportunity_intelligence
from src.matching.explanations import build_match_explanation_and_gaps
from src.matching.funding_matcher import FundingMatchResult, match_funding
from src.matching.geography_matcher import GeographyMatchResult, match_geography
from src.matching.scoring import DimensionScores, compute_scores, resolve_weights
from src.matching.skill_matcher import SkillMatchResult, match_skills
from src.matching.supervisor_matcher import (
    SupervisorAlignmentResult,
    match_supervisor_or_lab,
    score_opportunity_supervisor_alignment,
)

__all__ = [
    "DimensionScores",
    "DisciplineAlignmentResult",
    "ELIGIBILITY_UNCERTAIN",
    "ELIGIBLE",
    "EligibilityResult",
    "FundingMatchResult",
    "GeographyMatchResult",
    "INELIGIBLE",
    "INSUFFICIENT_INFORMATION",
    "LIKELY_ELIGIBLE",
    "MatchFilters",
    "MatchingEngine",
    "SkillMatchResult",
    "SupervisorAlignmentResult",
    "analyze_eligibility",
    "build_match_explanation_and_gaps",
    "build_opportunity_intelligence",
    "compute_scores",
    "is_opportunity_expired",
    "match_discipline_and_research",
    "match_funding",
    "match_geography",
    "match_skills",
    "match_supervisor_or_lab",
    "parse_deadline_date",
    "resolve_weights",
    "score_opportunity_supervisor_alignment",
]
