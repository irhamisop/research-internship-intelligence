"""Academic background and research alignment matcher (Milestone 4)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from src.config import ProjectConfig
from src.database.models import Opportunity, UserProfile

# Related discipline clusters for interdisciplinary alignment
_DISCIPLINE_NEIGHBORS: dict[str, set[str]] = {
    "mechanical_engineering": {"robotics", "aerospace_engineering", "materials_science", "interdisciplinary"},
    "robotics": {"mechanical_engineering", "artificial_intelligence", "computer_science", "electrical_engineering"},
    "artificial_intelligence": {"computer_science", "robotics", "mathematics", "biomedical_engineering"},
    "computer_science": {"artificial_intelligence", "robotics", "mathematics", "interdisciplinary"},
    "electrical_engineering": {"robotics", "physics", "computer_science", "aerospace_engineering"},
    "biomedical_engineering": {"biology", "biotechnology", "mechanical_engineering", "artificial_intelligence"},
    "biology": {"biotechnology", "biomedical_engineering", "chemistry", "environmental_science"},
    "biotechnology": {"biology", "chemistry", "biomedical_engineering"},
    "chemistry": {"materials_science", "biotechnology", "biology", "physics"},
    "physics": {"materials_science", "mathematics", "electrical_engineering", "aerospace_engineering"},
    "materials_science": {"chemistry", "mechanical_engineering", "physics"},
    "economics": {"mathematics", "interdisciplinary", "environmental_science"},
}


@dataclass
class DisciplineAlignmentResult:
    """Academic compatibility and research alignment scores with explanations."""

    academic_score: float
    research_alignment_score: float
    research_experience_score: float
    confidence: float
    matched_topics: list[str] = field(default_factory=list)
    academic_explanation: str = ""
    research_explanation: str = ""
    experience_explanation: str = ""


def _tokenize(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]{3,}", text.lower()) if t not in {"research", "internship", "summer", "program", "programme", "and", "the", "for", "with"}}


def match_discipline_and_research(
    user: UserProfile,
    opportunity: Opportunity,
    config: ProjectConfig | None = None,
) -> DisciplineAlignmentResult:
    """Evaluate academic compatibility, research topic alignment, and research experience."""
    opp_disc_names = list(
        dict.fromkeys(
            [
                d.strip()
                for d in ([opportunity.discipline] + list(opportunity.disciplines or []))
                if d and str(d).strip()
            ]
        )
    ) or ["Interdisciplinary Research"]
    opp_disc_name = opp_disc_names[0]
    opp_disc_keys = {
        (
            config.resolve_discipline(name).key
            if config is not None
            else "_".join(name.lower().split())
        )
        for name in opp_disc_names
    }
    opp_disc_key = (
        config.resolve_discipline(opp_disc_name).key
        if config is not None
        else "_".join(opp_disc_name.lower().split())
    )

    user_disc_names = list(user.disciplines_of_interest or [])
    if user.major_specialisation:
        user_disc_names.append(user.major_specialisation)
    user_disc_keys = set(user.discipline_keys or [])
    for d in user_disc_names:
        if config is not None:
            user_disc_keys.add(config.resolve_discipline(d).key)
        else:
            user_disc_keys.add("_".join(d.lower().split()))

    # 1. Academic compatibility (multi-discipline aware)
    acad_score = 35.0
    acad_reasons: list[str] = []
    direct_overlap = opp_disc_keys & user_disc_keys
    if direct_overlap:
        acad_score = 90.0
        matched_names = [
            n
            for n in opp_disc_names
            if (config.resolve_discipline(n).key if config else "_".join(n.lower().split())) in direct_overlap
        ]
        acad_reasons.append(f"Direct discipline match ({', '.join(matched_names)}).")
    elif "interdisciplinary" in opp_disc_keys:
        acad_score = 78.0
        acad_reasons.append("Interdisciplinary programme open across user's academic background.")
    elif any(ok in _DISCIPLINE_NEIGHBORS.get(uk, set()) for uk in user_disc_keys for ok in opp_disc_keys):
        acad_score = 72.0
        acad_reasons.append(f"Closely related academic discipline ({', '.join(opp_disc_names[:3])}).")
    elif not user_disc_keys:
        acad_score = 50.0
        acad_reasons.append("User disciplines not specified.")
    else:
        acad_score = 30.0
        acad_reasons.append(f"Opportunity discipline ({opp_disc_name}) differs from user's stated disciplines.")

    # Bonus for relevant coursework matching opportunity text
    opp_blob = " ".join(
        [
            opportunity.title or "",
            opportunity.research_topic or "",
            opportunity.description or "",
            " ".join(opp_disc_names),
            " ".join(opportunity.research_areas or []),
        ]
    )
    opp_tokens = _tokenize(opp_blob)
    coursework_tokens = _tokenize(" ".join(user.relevant_coursework or []))
    cw_overlap = coursework_tokens & opp_tokens
    if cw_overlap:
        acad_score = min(100.0, acad_score + min(10.0, 3.0 * len(cw_overlap)))
        acad_reasons.append(f"Relevant coursework alignment ({', '.join(sorted(cw_overlap)[:3])}).")

    # 2. Research interest & topic alignment
    user_topic_tokens = _tokenize(" ".join([*(user.research_topics or []), *(user.disciplines_of_interest or [])]))
    if config is not None:
        for d_name in opp_disc_names:
            opp_disc_cfg = config.get_discipline(d_name)
            if opp_disc_cfg:
                opp_tokens |= _tokenize(" ".join(opp_disc_cfg.keywords))

    matched_tokens = sorted(user_topic_tokens & opp_tokens)
    if not user_topic_tokens or not opp_tokens:
        res_score = 60.0 if direct_overlap or "interdisciplinary" in opp_disc_keys else 45.0
        res_conf = 0.4
        res_expl = (
            f"Research alignment: {int(res_score)}/100 (partial information). "
            "Limited topic metadata available for fine-grained keyword matching."
        )
    else:
        jaccard_like = len(matched_tokens) / max(1, min(len(user_topic_tokens), 5))
        base_align = 55.0 if direct_overlap else (48.0 if "interdisciplinary" in opp_disc_keys else 40.0)
        res_score = round(min(100.0, base_align + 45.0 * min(1.0, jaccard_like)), 1)
        res_conf = 0.85
        if matched_tokens:
            res_expl = (
                f"Research alignment: {int(round(res_score))}/100. "
                f"Shared focus terms: {', '.join(matched_tokens[:5])}."
            )
        else:
            res_expl = (
                f"Research alignment: {int(round(res_score))}/100. "
                f"Broad {opp_disc_name} alignment without exact topic keyword overlap."
            )

    # 3. Research experience evaluation
    exp_score = 25.0
    exp_reasons: list[str] = []
    if user.has_publications or (user.publications or []):
        exp_score += 30.0
        exp_reasons.append("Has publication/preprint record.")
    if user.has_prior_research or (user.previous_research_experience or []):
        exp_score += 25.0
        exp_reasons.append("Has prior research experience.")
    if user.worked_with_labs or (user.lab_experience or []):
        exp_score += 10.0
        exp_reasons.append("Has laboratory experience.")
    if (user.research_projects or []) or (user.completed_projects or []):
        exp_score += 15.0
        exp_reasons.append("Has documented research/technical projects.")
    exp_score = min(100.0, exp_score)
    if not exp_reasons:
        exp_reasons.append("No prior research experience or projects documented yet.")

    return DisciplineAlignmentResult(
        academic_score=round(acad_score, 1),
        research_alignment_score=round(res_score, 1),
        research_experience_score=round(exp_score, 1),
        confidence=res_conf,
        matched_topics=matched_tokens,
        academic_explanation=f"Academic compatibility: {int(round(acad_score))}/100. " + " ".join(acad_reasons),
        research_explanation=res_expl,
        experience_explanation=f"Research experience: {int(round(exp_score))}/100. " + " ".join(exp_reasons),
    )
