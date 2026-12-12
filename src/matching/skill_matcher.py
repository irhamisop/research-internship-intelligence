"""Technical skills matcher distinguishing exact, transferable, and missing skills."""

from __future__ import annotations

from dataclasses import dataclass, field

from src.database.models import Opportunity, UserProfile
from src.extraction.profile_extractor import extract_skills
from src.profiles.taxonomy import normalize_skills

# Bidirectional transferable/related skill clusters
_RELATED_CLUSTERS: list[set[str]] = [
    {"PyTorch", "TensorFlow", "CUDA"},
    {"SolidWorks", "AutoCAD", "Fusion 360", "ANSYS", "COMSOL"},
    {"ANSYS", "COMSOL", "OpenFOAM"},
    {"ROS", "ROS2", "Gazebo", "MuJoCo"},
    {"Python", "Julia", "MATLAB", "R"},
    {"C", "C++", "Rust"},
    {"JavaScript", "TypeScript"},
    {"PCR", "CRISPR", "Western Blot", "Flow Cytometry"},
    {"SEM/TEM", "NMR", "XRD"},
]


@dataclass
class SkillMatchResult:
    """Outcome of comparing opportunity required skills against demonstrated user skills."""

    score: float
    confidence: float
    exact_matches: list[str] = field(default_factory=list)
    transferable_matches: list[dict[str, str]] = field(default_factory=list)
    missing_skills: list[str] = field(default_factory=list)
    required_skills: list[str] = field(default_factory=list)
    explanation: str = ""


def _are_related(skill_a: str, skill_b: str) -> bool:
    for cluster in _RELATED_CLUSTERS:
        if skill_a in cluster and skill_b in cluster and skill_a != skill_b:
            return True
    return False


def match_skills(user: UserProfile, opportunity: Opportunity) -> SkillMatchResult:
    """Compare required opportunity skills with user's standardized technical skills."""
    raw_opp_skills = list(opportunity.required_skills or [])
    if not raw_opp_skills:
        desc_text = f"{opportunity.title} {opportunity.description or ''} {' '.join(opportunity.research_areas or [])}"
        langs, tools = extract_skills(desc_text)
        raw_opp_skills = [*langs, *tools]

    req_skills = normalize_skills(raw_opp_skills)
    raw_user_skills = [
        *(user.standardized_skills or []),
        *(user.programming_languages or []),
        *(user.engineering_software or []),
        *(user.simulation_tools or []),
        *(user.lab_experience or []),
        *(user.data_analysis_skills or []),
        *(user.research_methodologies or []),
        *(user.other_capabilities or []),
    ]
    user_skills = normalize_skills(raw_user_skills)
    user_lower_map = {s.lower(): s for s in user_skills}

    if not req_skills:
        # Missing opportunity skill list reduces confidence without giving an unfair 0
        base = 65.0 if user_skills else 50.0
        return SkillMatchResult(
            score=base,
            confidence=0.35,
            required_skills=[],
            explanation=(
                f"Technical compatibility: {int(base)}/100 (low confidence). "
                "The opportunity does not explicitly specify required technical skills; "
                f"user demonstrates {len(user_skills)} technical skills."
            ),
        )

    exact: list[str] = []
    transferable: list[dict[str, str]] = []
    missing: list[str] = []
    earned_points = 0.0

    for req in req_skills:
        if req.lower() in user_lower_map:
            exact.append(req)
            earned_points += 1.0
        else:
            related_user = next((u for u in user_skills if _are_related(req, u)), None)
            if related_user:
                transferable.append({"required": req, "user_skill": related_user})
                earned_points += 0.6
            else:
                missing.append(req)

    score = round((earned_points / len(req_skills)) * 100.0, 1)
    confidence = round(min(0.95, 0.55 + 0.08 * len(req_skills)), 2)

    parts = [f"Technical compatibility: {int(round(score))}/100."]
    parts.append(f"The opportunity requires {', '.join(req_skills)}.")
    if exact:
        parts.append(f"The user demonstrates exact matches in {', '.join(exact)}.")
    if transferable:
        trans_desc = ", ".join(f"{t['user_skill']} (transferable to {t['required']})" for t in transferable)
        parts.append(f"Transferable skills identified: {trans_desc}.")
    if missing:
        parts.append(f"Identified skill gaps: {', '.join(missing)}.")

    return SkillMatchResult(
        score=score,
        confidence=confidence,
        exact_matches=exact,
        transferable_matches=transferable,
        missing_skills=missing,
        required_skills=req_skills,
        explanation=" ".join(parts),
    )
