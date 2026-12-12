"""Evidence-backed 7-tier candidate verification classification (Milestone 2.5)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from src.collectors.base import CollectedArtifact
from src.database.models import CandidateVerificationTier, ClaimStatus, ConfidenceLevel


@dataclass
class VerificationClassification:
    """Result of classifying a candidate profile with explicit supporting evidence."""

    tier: CandidateVerificationTier
    claim_status: ClaimStatus
    confidence_score: float
    confidence_level: ConfidenceLevel
    evidence_reason: str
    signals: list[str] = field(default_factory=list)


_CONFIRMED_PATTERNS = (
    "awarded fellowship",
    "selected for",
    "summer research fellow",
    "visiting research student at",
    "recipient of",
    "alumni spotlight",
    "fellows cohort",
)

_CURRENT_INTERN_PATTERNS = (
    "currently interning",
    "currently a research intern",
    "currently working as a research intern",
    "incoming research intern",
    "this summer i am interning",
    "present research intern",
)

_REPORTED_INTERN_PATTERNS = (
    "completed my research internship",
    "completed a research internship",
    "finished my summer research",
    "last summer i interned",
    "i interned at",
    "research intern at",
    "undergraduate research intern",
    "summer research intern",
    "visiting student researcher",
    "research assistantship",
)

_APPLICANT_PATTERNS = (
    "applying to",
    "applying for",
    "my application",
    "rejected from",
    "waitlisted",
    "looking for a research internship",
    "seeking research internship",
    "cold emailing",
    "interviewing for",
)

_PROJECT_PATTERNS = (
    "research project",
    "capstone",
    "thesis",
    "implementation of",
    "benchmark",
    "simulation",
    "prototype",
)


def classify_candidate_verification(
    artifact: CollectedArtifact,
    text: str,
    *,
    has_publications: bool = False,
    has_projects: bool = False,
    has_internship_experience: bool = False,
) -> VerificationClassification:
    """Classify a candidate into one of the 7 Milestone 2.5 tiers using explicit evidence.

    Crucially, publication authors from OpenAlex/Crossref are NEVER assumed to have
    secured a research internship unless explicit internship/visiting evidence is present.
    """
    lower = text.lower()
    signals: list[str] = []

    # 1. Confirmed research internship recipients (institutional/official source + internship signal)
    is_official_source = artifact.platform in ("university_sites", "lab_sites") or (
        artifact.verification_status == "directly_verified"
    )
    if is_official_source and (
        has_internship_experience
        or any(p in lower for p in _CONFIRMED_PATTERNS)
        or any(p in lower for p in _REPORTED_INTERN_PATTERNS)
    ):
        signals.append(f"official_source:{artifact.platform}")
        return VerificationClassification(
            tier=CandidateVerificationTier.CONFIRMED_INTERNSHIP_RECIPIENT,
            claim_status=ClaimStatus.CONFIRMED,
            confidence_score=0.9,
            confidence_level=ConfidenceLevel.HIGH,
            evidence_reason=f"Verified by official/institutional source ({artifact.platform}).",
            signals=signals,
        )

    # 2. Current research interns
    if any(p in lower for p in _CURRENT_INTERN_PATTERNS):
        signals.append("current_intern_phrase")
        status = ClaimStatus.CONFIRMED if is_official_source else ClaimStatus.REPORTED
        return VerificationClassification(
            tier=CandidateVerificationTier.CURRENT_RESEARCH_INTERN,
            claim_status=status,
            confidence_score=0.75 if is_official_source else 0.65,
            confidence_level=ConfidenceLevel.HIGH if is_official_source else ConfidenceLevel.MEDIUM,
            evidence_reason="Ongoing research internship indicated in source text.",
            signals=signals,
        )

    # 3. Internship applicants (check before reported internship so "applying for summer research internship" isn't misclassified)
    if any(p in lower for p in _APPLICANT_PATTERNS):
        signals.append("applicant_phrase")
        return VerificationClassification(
            tier=CandidateVerificationTier.INTERNSHIP_APPLICANT,
            claim_status=ClaimStatus.REPORTED,
            confidence_score=0.6,
            confidence_level=ConfidenceLevel.MEDIUM,
            evidence_reason="Candidate describes applying/interviewing for research internships.",
            signals=signals,
        )

    # 4. Reported internship experiences (self-reported or secondary public sources)
    if has_internship_experience or any(p in lower for p in _REPORTED_INTERN_PATTERNS):
        signals.append(f"reported_internship:{artifact.platform}")
        return VerificationClassification(
            tier=CandidateVerificationTier.REPORTED_INTERNSHIP_EXPERIENCE,
            claim_status=ClaimStatus.REPORTED,
            confidence_score=0.65,
            confidence_level=ConfidenceLevel.MEDIUM,
            evidence_reason=f"Self-reported internship experience on {artifact.platform}.",
            signals=signals,
        )

    # 5. Researchers with publications (never assume they secured an internship)
    if artifact.platform in ("openalex", "crossref", "google_scholar") or has_publications:
        signals.append(f"publication_record:{artifact.platform}")
        return VerificationClassification(
            tier=CandidateVerificationTier.RESEARCHER_WITH_PUBLICATIONS,
            claim_status=ClaimStatus.CONFIRMED if artifact.platform in ("openalex", "crossref") else ClaimStatus.REPORTED,
            confidence_score=0.85 if artifact.platform in ("openalex", "crossref") else 0.6,
            confidence_level=ConfidenceLevel.HIGH if artifact.platform in ("openalex", "crossref") else ConfidenceLevel.MEDIUM,
            evidence_reason=(
                "Authored/co-authored scholarly publication; no verified research internship "
                "placement claimed or assumed."
            ),
            signals=signals,
        )

    # 6. Students with research projects (e.g. GitHub / portfolio research code)
    if has_projects or artifact.platform == "github" or any(p in lower for p in _PROJECT_PATTERNS):
        signals.append(f"research_project:{artifact.platform}")
        return VerificationClassification(
            tier=CandidateVerificationTier.STUDENT_WITH_RESEARCH_PROJECTS,
            claim_status=ClaimStatus.REPORTED,
            confidence_score=0.6,
            confidence_level=ConfidenceLevel.MEDIUM,
            evidence_reason=f"Public research/engineering project found on {artifact.platform}; no internship placement verified.",
            signals=signals,
        )

    # 7. General academic profile
    return VerificationClassification(
        tier=CandidateVerificationTier.GENERAL_ACADEMIC_PROFILE,
        claim_status=ClaimStatus.INFERRED if re.search(r"\b(university|student|research)\b", lower) else ClaimStatus.UNKNOWN,
        confidence_score=0.4,
        confidence_level=ConfidenceLevel.LOW,
        evidence_reason="General academic or portfolio profile without specific internship evidence.",
        signals=signals,
    )
