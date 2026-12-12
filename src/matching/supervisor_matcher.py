"""Professor and research laboratory alignment matcher (Milestone 4, Part G)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from src.database.models import Institution, Laboratory, Opportunity, Professor, UserProfile


@dataclass
class SupervisorAlignmentResult:
    """Explainable alignment between a user profile and a Professor or Laboratory."""

    entity_type: str  # "professor" | "laboratory"
    professor_id: int | None
    laboratory_id: int | None
    name: str
    institution_name: str | None
    alignment_score: float
    confidence_score: float
    accepting_evidence_status: str  # "accepting_documented" | "unverified_acceptance"
    matched_topics: list[str] = field(default_factory=list)
    matched_methods: list[str] = field(default_factory=list)
    relevant_publications: list[str] = field(default_factory=list)
    documented_programmes: list[str] = field(default_factory=list)
    explanation: str = ""
    outreach_context: dict[str, Any] = field(default_factory=dict)


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]{3,}", text.lower()) if t not in {"research", "laboratory", "lab", "group", "department", "university", "and", "the", "for"}}


def match_supervisor_or_lab(
    user: UserProfile,
    *,
    professor: Professor | None = None,
    laboratory: Laboratory | None = None,
    institution: Institution | None = None,
    linked_opportunities: list[Opportunity] | None = None,
) -> SupervisorAlignmentResult:
    """Evaluate topic, publication, method, institution, and programme alignment.

    Never infers that a professor is accepting interns without explicit evidence.
    """
    user_topics = _tokens(" ".join([*(user.research_topics or []), *(user.disciplines_of_interest or [])]))
    user_skills = _tokens(" ".join([*(user.standardized_skills or []), *(user.research_methodologies or [])]))

    if professor is not None:
        areas_text = " ".join(professor.research_areas or [])
        pubs = professor.recent_publications or []
        pub_titles = [str(p.get("title") or p) for p in pubs if p]
        projects_text = " ".join(professor.current_projects or [])
        blob = f"{professor.department or ''} {areas_text} {' '.join(pub_titles)} {projects_text}"
        target_tokens = _tokens(blob)

        matched_topics = sorted(user_topics & target_tokens)
        matched_methods = sorted(user_skills & target_tokens)

        topic_score = 45.0 if not user_topics else min(100.0, 35.0 + 20.0 * len(matched_topics))
        method_score = 50.0 if not user_skills else min(100.0, 40.0 + 18.0 * len(matched_methods))
        pub_bonus = min(15.0, 5.0 * len(pub_titles))
        score = round(min(100.0, 0.55 * topic_score + 0.30 * method_score + pub_bonus), 1)

        has_accept_ev = (
            professor.accepting_status == "accepting_documented"
            or bool(professor.undergrad_supervision_evidence)
            or bool(linked_opportunities)
        )
        accept_status = "accepting_documented" if has_accept_ev else "unverified_acceptance"
        conf = round(0.85 if (areas_text or pub_titles) else 0.4, 2)

        prog_names = [o.title for o in (linked_opportunities or [])]
        expl_parts = [f"Supervisor alignment: {int(round(score))}/100 with {professor.full_name}."]
        if matched_topics:
            expl_parts.append(f"Shared research topics: {', '.join(matched_topics[:5])}.")
        if matched_methods:
            expl_parts.append(f"Shared technical methods: {', '.join(matched_methods[:5])}.")
        if not has_accept_ev:
            expl_parts.append("Note: No verified evidence that this professor is currently accepting interns.")
        else:
            expl_parts.append("Public supervision/internship programme evidence found.")

        return SupervisorAlignmentResult(
            entity_type="professor",
            professor_id=professor.id,
            laboratory_id=professor.laboratory_id,
            name=professor.full_name,
            institution_name=institution.name if institution else None,
            alignment_score=score,
            confidence_score=conf,
            accepting_evidence_status=accept_status,
            matched_topics=matched_topics,
            matched_methods=matched_methods,
            relevant_publications=pub_titles[:5],
            documented_programmes=prog_names,
            explanation=" ".join(expl_parts),
            outreach_context={
                "professor_id": professor.id,
                "professor_name": professor.full_name,
                "official_contact_url": professor.official_contact_url or professor.lab_website,
                "shared_topics": matched_topics,
                "referenced_publications": pub_titles[:3],
                "auto_contact_allowed": False,
            },
        )

    assert laboratory is not None
    areas_text = " ".join(laboratory.research_areas or [])
    target_tokens = _tokens(f"{laboratory.name} {laboratory.research_group or ''} {areas_text}")
    matched_topics = sorted(user_topics & target_tokens)
    matched_methods = sorted(user_skills & target_tokens)
    score = round(
        min(100.0, 40.0 + 20.0 * len(matched_topics) + 15.0 * len(matched_methods)),
        1,
    )
    has_accept_ev = bool(laboratory.accepts_undergraduates_evidence) or bool(linked_opportunities)
    accept_status = "accepting_documented" if has_accept_ev else "unverified_acceptance"
    conf = round(0.8 if areas_text else 0.45, 2)
    prog_names = [o.title for o in (linked_opportunities or [])]
    expl = f"Laboratory alignment: {int(round(score))}/100 with {laboratory.name}."
    if matched_topics:
        expl += f" Shared topics: {', '.join(matched_topics[:5])}."
    if not has_accept_ev:
        expl += " Note: Undergraduate/intern acceptance not explicitly verified from public records."

    return SupervisorAlignmentResult(
        entity_type="laboratory",
        professor_id=None,
        laboratory_id=laboratory.id,
        name=laboratory.name,
        institution_name=institution.name if institution else None,
        alignment_score=score,
        confidence_score=conf,
        accepting_evidence_status=accept_status,
        matched_topics=matched_topics,
        matched_methods=matched_methods,
        documented_programmes=prog_names,
        explanation=expl,
        outreach_context={
            "laboratory_id": laboratory.id,
            "laboratory_name": laboratory.name,
            "lab_website": laboratory.website,
            "shared_topics": matched_topics,
            "auto_contact_allowed": False,
        },
    )


def score_opportunity_supervisor_alignment(
    user: UserProfile,
    opportunity: Opportunity,
    *,
    professor: Professor | None = None,
    laboratory: Laboratory | None = None,
    institution: Institution | None = None,
) -> tuple[float, float, str]:
    """Return (supervisor_alignment_score, confidence, explanation) for an Opportunity."""
    if professor is not None:
        res = match_supervisor_or_lab(
            user, professor=professor, institution=institution, linked_opportunities=[opportunity]
        )
        return res.alignment_score, res.confidence_score, res.explanation
    if laboratory is not None:
        res = match_supervisor_or_lab(
            user, laboratory=laboratory, institution=institution, linked_opportunities=[opportunity]
        )
        return res.alignment_score, res.confidence_score, res.explanation

    if opportunity.supervisor_name or opportunity.laboratory_name:
        user_tokens = _tokens(" ".join([*(user.research_topics or []), *(user.disciplines_of_interest or [])]))
        opp_tokens = _tokens(
            f"{opportunity.laboratory_name or ''} {opportunity.research_topic or ''} {' '.join(opportunity.research_areas or [])}"
        )
        overlap = sorted(user_tokens & opp_tokens)
        score = min(100.0, 55.0 + 15.0 * len(overlap))
        return (
            round(score, 1),
            0.55,
            f"Supervisor/lab alignment: {int(round(score))}/100 ({opportunity.laboratory_name or opportunity.supervisor_name}).",
        )

    return (
        50.0,
        0.35,
        "Supervisor alignment: 50/100 (low confidence — no specific professor or laboratory named on opportunity).",
    )
