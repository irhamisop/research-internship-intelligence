"""Instagram post & Reel intelligence extraction, 6-tier classification, and cross-referencing."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.collectors.base import CollectedArtifact
from src.database.models import (
    CandidateProfile,
    ConfidenceLevel,
    Institution,
    Opportunity,
    WorkArrangement,
)
from src.extraction.funding_extractor import ExtractedFunding, extract_funding
from src.extraction.profile_extractor import detect_pathway, extract_skills

_INSTITUTION_ALIASES: dict[str, tuple[str, ...]] = {
    "MIT": ("massachusetts institute of technology", "mit csail", "mit "),
    "ETH Zurich": ("eth zurich", "eth zürich", "ethz"),
    "EPFL": ("epfl", "école polytechnique fédérale de lausanne"),
    "CERN": ("cern",),
    "Max Planck Institute": ("max planck", "mpi "),
    "Stanford University": ("stanford",),
    "Caltech": ("caltech", "california institute of technology"),
    "University of Oxford": ("oxford",),
    "University of Cambridge": ("cambridge",),
    "Harvard University": ("harvard",),
}

_DURATION_RE = re.compile(
    r"\b(\d{1,2}\s*(?:week|weeks|month|months|wk|wks|mo|mos))\b", re.IGNORECASE
)
_DEADLINE_RE = re.compile(
    r"(?:deadline|apply by|due|closes?)\s*[:\-]?\s*([A-Za-z]+\s+\d{1,2}(?:,\s*\d{4})?|\d{1,2}\s+[A-Za-z]+(?:\s+\d{4})?|\d{4}-\d{2}-\d{2})",
    re.IGNORECASE,
)
_SUPERVISOR_RE = re.compile(
    r"(?:supervised by|under|with|lab of)\s+(?:Prof\.?|Professor|Dr\.?)\s+([A-Z][A-Za-z\-]+(?:\s+[A-Z][A-Za-z\-]+){0,2})"
)
_LAB_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9&\-\s]{2,45}(?:Lab|Laboratory|Research Group|Institute|Centre|Center))\b"
)


@dataclass
class InstagramIntelligence:
    """Structured intelligence extracted from an Instagram post or Reel."""

    classification: str  # 6 classes
    experience_stage: str  # completed | ongoing | announcement | applying | advice | promotional | unknown
    programme_name: str | None = None
    institution: str | None = None
    laboratory: str | None = None
    supervisor: str | None = None
    country: str | None = None
    location: str | None = None
    discipline: str | None = None
    duration: str | None = None
    application_deadline: str | None = None
    eligibility_requirements: str | None = None
    academic_requirements: str | None = None
    required_skills: list[str] = field(default_factory=list)
    funding: ExtractedFunding | None = None
    application_process: str | None = None
    application_experience: str | None = None
    selection_process: str | None = None
    personal_outcome: str | None = None
    evidence_snippets: list[str] = field(default_factory=list)
    video_analyzed: bool = False
    analysis_mode: str = "caption_only"  # "video_and_caption" | "caption_only"
    confidence_score: float = 0.4
    confidence_level: ConfidenceLevel = ConfidenceLevel.MEDIUM
    cross_referenced_institutions: list[str] = field(default_factory=list)
    cross_referenced_candidates: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "classification": self.classification,
            "experience_stage": self.experience_stage,
            "programme_name": self.programme_name,
            "institution": self.institution,
            "laboratory": self.laboratory,
            "supervisor": self.supervisor,
            "country": self.country,
            "location": self.location,
            "discipline": self.discipline,
            "duration": self.duration,
            "application_deadline": self.application_deadline,
            "eligibility_requirements": self.eligibility_requirements,
            "academic_requirements": self.academic_requirements,
            "required_skills": self.required_skills,
            "funding_category": self.funding.funding_category.value if self.funding else "G",
            "stipend_amount": self.funding.monthly_stipend if self.funding else None,
            "currency": self.funding.currency if self.funding else None,
            "accommodation_support": self.funding.accommodation_covered if self.funding else None,
            "travel_support": self.funding.international_flights_covered if self.funding else None,
            "visa_support": self.funding.visa_assistance if self.funding else None,
            "application_process": self.application_process,
            "application_experience": self.application_experience,
            "selection_process": self.selection_process,
            "personal_outcome": self.personal_outcome,
            "evidence_snippets": self.evidence_snippets,
            "video_analyzed": self.video_analyzed,
            "analysis_mode": self.analysis_mode,
            "confidence_score": self.confidence_score,
            "cross_referenced_institutions": self.cross_referenced_institutions,
            "cross_referenced_candidates": self.cross_referenced_candidates,
        }


def _classify_post(text: str) -> tuple[str, str]:
    lower = text.lower()
    research_signal = any(
        kw in lower
        for kw in (
            "research intern",
            "summer research",
            "undergraduate research",
            "research assistant",
            "research fellowship",
            "visiting researcher",
            "lab intern",
            "laboratory intern",
            "research programme",
            "research program",
        )
    )
    if not research_signal:
        return "irrelevant_content", "unknown"

    if any(kw in lower for kw in ("buy my", "dm me for coaching", "paid course", "promo code", "discount")):
        return "irrelevant_content", "promotional"

    if any(
        kw in lower
        for kw in (
            "applications are open",
            "now accepting applications",
            "call for interns",
            "apply now",
            "we are hiring",
            "looking for summer interns",
            "open position",
            "deadline:",
        )
    ):
        return "internship_announcement", "announcement"

    if any(
        kw in lower
        for kw in (
            "i completed my",
            "i completed a",
            "last summer i completed",
            "finished my summer research",
            "last summer i interned",
            "my experience as a",
            "spent the summer researching",
            "completed a research internship",
        )
    ):
        return "reported_internship_experience", "completed"

    if any(
        kw in lower
        for kw in (
            "currently interning",
            "currently working as a research intern",
            "my current research internship",
            "this summer i am interning",
        )
    ):
        return "reported_internship_experience", "ongoing"

    if any(
        kw in lower
        for kw in (
            "how i got",
            "my application",
            "interview process",
            "cold emailed",
            "got accepted",
            "accepted into",
            "rejected from",
            "selection process",
        )
    ):
        return "application_experience", "applying"

    if any(kw in lower for kw in ("tips for", "advice", "how to get", "cv tips", "sop tips")):
        return "general_advice", "advice"

    return "general_advice", "unknown"


def _detect_institution(text: str) -> str | None:
    lower = text.lower()
    for canonical, aliases in _INSTITUTION_ALIASES.items():
        if any(alias in lower for alias in aliases):
            return canonical
    uni_match = re.search(
        r"\b(University of [A-Z][A-Za-z]+|[A-Z][A-Za-z]+ University|[A-Z][A-Za-z]+ Institute of Technology)\b",
        text,
    )
    if uni_match:
        return uni_match.group(1)
    return None


def _collect_snippets(
    caption: str,
    segments: list[dict[str, Any]],
) -> list[str]:
    snippets: list[str] = []
    for seg in segments:
        seg_text = str(seg.get("text") or "").strip()
        if seg_text:
            rng = seg.get("range") or ""
            snippets.append(f"{rng} {seg_text}".strip())
        if len(snippets) >= 4:
            break
    if caption.strip():
        snippets.append(f"[caption] {caption.strip()[:280]}")
    return snippets


def extract_instagram_intelligence(artifact: CollectedArtifact) -> InstagramIntelligence:
    """Extract structured internship, funding, and classification data from an Instagram artifact."""
    caption = str(artifact.raw_data.get("caption") or "")
    transcript = str(artifact.raw_data.get("transcript") or "")
    comments = " ".join(str(c) for c in (artifact.raw_data.get("comments") or []))
    segments = artifact.raw_data.get("transcript_segments") or []

    combined = " ".join(part for part in (caption, transcript, comments) if part).strip()
    classification, stage = _classify_post(combined)

    institution = _detect_institution(combined)
    lab_match = _LAB_RE.search(combined)
    laboratory = lab_match.group(1).strip() if lab_match else None
    sup_match = _SUPERVISOR_RE.search(combined)
    supervisor = sup_match.group(1).strip() if sup_match else None
    dur_match = _DURATION_RE.search(combined)
    duration = dur_match.group(1) if dur_match else None
    dl_match = _DEADLINE_RE.search(combined)
    deadline = dl_match.group(1) if dl_match else None

    langs, tools = extract_skills(combined)
    required_skills = list(dict.fromkeys([*langs, *tools]))
    funding = extract_funding(combined)

    lower = combined.lower()
    eligibility = None
    if "international students" in lower or "all nationalities" in lower:
        eligibility = "Open to international students"
    elif "undergraduate" in lower:
        eligibility = "Undergraduate students mentioned"

    academic_req = None
    gpa_match = re.search(r"\b(?:GPA|CGPA)\s*(?:of|>=|>|:)?\s*(\d\.\d{1,2}(?:/\d\.\d)?)\b", combined, re.IGNORECASE)
    if gpa_match:
        academic_req = f"GPA {gpa_match.group(1)}"

    pathway = detect_pathway(combined)
    app_process = pathway if pathway != "unknown" else None
    selection_process = "Interview mentioned" if "interview" in lower else None
    personal_outcome = None
    if "accepted" in lower or "selected" in lower or "offer" in lower:
        personal_outcome = "accepted"
    elif "rejected" in lower:
        personal_outcome = "rejected"

    snippets = _collect_snippets(caption, segments)
    video_analyzed = bool(
        artifact.raw_data.get("video_analysis_status") == "ok" and transcript.strip()
    )
    analysis_mode = "video_and_caption" if video_analyzed else "caption_only"
    score = 0.35
    if video_analyzed:
        score += 0.2
    if institution:
        score += 0.15
    if funding.funding_category.value != "G":
        score += 0.15
    if classification in ("reported_internship_experience", "internship_announcement", "application_experience"):
        score += 0.1
    score = round(min(score, 0.9), 2)

    conf_level = (
        ConfidenceLevel.HIGH
        if score >= 0.75
        else (ConfidenceLevel.MEDIUM if score >= 0.5 else ConfidenceLevel.LOW)
    )

    return InstagramIntelligence(
        classification=classification,
        experience_stage=stage,
        programme_name=f"{institution} Research Internship" if institution else None,
        institution=institution,
        laboratory=laboratory,
        supervisor=supervisor,
        discipline=artifact.discipline,
        duration=duration,
        application_deadline=deadline,
        eligibility_requirements=eligibility,
        academic_requirements=academic_req,
        required_skills=required_skills,
        funding=funding,
        application_process=app_process,
        application_experience=combined[:300] if classification == "application_experience" else None,
        selection_process=selection_process,
        personal_outcome=personal_outcome,
        evidence_snippets=snippets,
        video_analyzed=video_analyzed,
        analysis_mode=analysis_mode,
        confidence_score=score,
        confidence_level=conf_level,
    )


def cross_reference_instagram_findings(
    session: Session,
    intel: InstagramIntelligence,
    *,
    username: str | None = None,
) -> InstagramIntelligence:
    """Cross-reference Instagram entities with existing DB institutions and candidates without merging."""
    if intel.institution:
        target = intel.institution.lower()
        for inst in session.scalars(select(Institution)).all():
            inst_lower = inst.name.lower()
            if target in inst_lower or inst_lower in target:
                if inst.name not in intel.cross_referenced_institutions:
                    intel.cross_referenced_institutions.append(inst.name)

    if username or intel.institution:
        for cand in session.scalars(select(CandidateProfile)).all():
            links = cand.profile_links or {}
            cand_inst = (cand.current_institution or "").lower()
            matched_reason: str | None = None
            if username and any(username.lower() in str(v).lower() for v in links.values()):
                matched_reason = "matching_handle_in_profile_links"
            elif intel.institution and cand_inst and intel.institution.lower() in cand_inst:
                matched_reason = "shared_institution_only"
            if matched_reason:
                intel.cross_referenced_candidates.append(
                    {
                        "candidate_id": cand.id,
                        "full_name": cand.full_name,
                        "institution": cand.current_institution,
                        "match_basis": matched_reason,
                        "merged": False,
                    }
                )

    return intel


def build_opportunity_from_instagram(
    artifact: CollectedArtifact,
    intel: InstagramIntelligence,
    *,
    institution_id: int | None = None,
) -> Opportunity | None:
    """Create an Opportunity record only when the Instagram post announces an internship."""
    if intel.classification != "internship_announcement":
        return None
    funding = intel.funding or extract_funding(artifact.supporting_text)
    lower = artifact.supporting_text.lower()
    if "remote" in lower:
        work_mode = WorkArrangement.FULLY_REMOTE
    elif "on-site" in lower or "in-person" in lower:
        work_mode = WorkArrangement.ON_SITE
    else:
        work_mode = WorkArrangement.UNKNOWN

    return Opportunity(
        institution_id=institution_id,
        title=intel.programme_name or artifact.title,
        programme_name=intel.programme_name,
        discipline=intel.discipline or "Interdisciplinary Research",
        description=artifact.supporting_text[:1000],
        official_url=artifact.source_url,
        application_deadline=intel.application_deadline,
        country=intel.country,
        work_arrangement=work_mode,
        open_to_international=True if intel.eligibility_requirements and "international" in intel.eligibility_requirements.lower() else None,
        funding_category=funding.funding_category,
        monthly_stipend=funding.monthly_stipend,
        currency=funding.currency,
        accommodation_covered=funding.accommodation_covered,
        international_flights_covered=funding.international_flights_covered,
        visa_assistance=funding.visa_assistance,
        required_skills=intel.required_skills,
        duration_text=intel.duration,
        laboratory_name=intel.laboratory,
        supervisor_name=intel.supervisor,
        application_pathway=intel.application_process,
        selection_process=intel.selection_process,
        academic_requirements=intel.academic_requirements,
        source_type="secondary",
        last_verified_at=artifact.retrieved_at,
        claim_status="reported",
        confidence_score=intel.confidence_score,
        confidence_level=intel.confidence_level,
    )
