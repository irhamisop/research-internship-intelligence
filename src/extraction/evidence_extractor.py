"""Evidence provenance builder and structured evidence intelligence extractor."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from src.collectors.base import CollectedArtifact
from src.database.models import ClaimStatus, ConfidenceLevel, EvidenceRecord, VerificationStatus

_CONFIDENCE_MAP = {
    "high": ConfidenceLevel.HIGH,
    "medium": ConfidenceLevel.MEDIUM,
    "low": ConfidenceLevel.LOW,
}

_VERIFICATION_MAP = {
    "directly_verified": VerificationStatus.DIRECTLY_VERIFIED,
    "self_reported": VerificationStatus.SELF_REPORTED,
    "inferred": VerificationStatus.INFERRED,
    "unknown": VerificationStatus.UNKNOWN,
}

_DEFAULT_CONFIDENCE_SCORES = {
    ConfidenceLevel.HIGH: 0.85,
    ConfidenceLevel.MEDIUM: 0.6,
    ConfidenceLevel.LOW: 0.35,
}

_DURATION_RE = re.compile(
    r"\b(\d{1,2}\s*(?:-|to)?\s*\d{0,2}\s*(?:week|weeks|month|months|wk|wks|mo|mos))\b",
    re.IGNORECASE,
)
_SUPERVISOR_RE = re.compile(
    r"(?i:supervised by|advised by|mentored by|lab of|PI[:\s]+|director[:\s]+|head[:\s]+|faculty[:\s]+|led by|under)\s*"
    r"(?i:Prof\.?|Professor|Dr\.?)\s+([A-Z][a-z\-]{1,20}(?:\s+[A-Z]\.?)?(?:\s+[A-Z][a-z\-]{1,24}){1,2})"
)
_LAB_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9&\- ]{2,48}(?:Lab|Laboratory|Research Group|Institute|Centre|Center))\b"
)
_LAB_NOISE_WORDS = {
    "directions",
    "maps",
    "printing",
    "computing services",
    "virtual",
    "privacy",
    "cookie",
    "copyright",
    "login",
    "an internship",
    "why intern",
    "us visit",
    "search",
    "menu",
}
_LAB_BAD_STARTS = ("why ", "an ", "a ", "the ", "how ", "join ", "full ", "visit ", "us ")
_PERSON_NOISE_WORDS = {
    "university",
    "univerity",
    "institute",
    "department",
    "laboratory",
    "research",
    "program",
    "programme",
    "summer",
    "student",
    "fellowship",
    "internship",
    "center",
    "centre",
    "graduate",
    "school",
    "college",
    "faculty",
    "professor",
    "prof",
    "executive",
    "director",
    "website",
    "email",
    "e-mail",
    "the",
    "and",
    "for",
}
_GPA_RE = re.compile(
    r"\b(?:GPA|CGPA)\s*(?:of|>=|>|:)?\s*(\d\.\d{1,2}(?:\s*/\s*\d\.\d)?)\b",
    re.IGNORECASE,
)
_TOPIC_RE = re.compile(
    r"(?:research(?:ing)? on|research topic[:\s]+|working on|focus(?:ing)? on)\s+([A-Za-z0-9,\-\s]{5,80})",
    re.IGNORECASE,
)


@dataclass
class StructuredEvidenceFields:
    """Milestone 2.5 structured evidence fields extracted from public text."""

    duration_text: str | None = None
    supervisor_name: str | None = None
    laboratory_name: str | None = None
    research_topic: str | None = None
    selection_process: str | None = None
    academic_requirements: str | None = None
    project_experience: list[str] = field(default_factory=list)
    publications: list[str] = field(default_factory=list)


def extract_structured_evidence_fields(text: str) -> StructuredEvidenceFields:
    """Extract duration, supervisor, lab, research topic, selection, and academic requirements."""
    if not text:
        return StructuredEvidenceFields()

    dur_match = _DURATION_RE.search(text)
    sup_match = None
    for m in _SUPERVISOR_RE.finditer(text):
        cand = m.group(1).strip()
        if not any(w in cand.lower().split() for w in _PERSON_NOISE_WORDS):
            sup_match = cand
            break

    lab_match = None
    for m in _LAB_RE.finditer(text):
        cand = " ".join(m.group(1).split())
        low_cand = cand.lower()
        if (
            len(cand) < 6
            or any(noise in low_cand for noise in _LAB_NOISE_WORDS)
            or low_cand.startswith(_LAB_BAD_STARTS)
        ):
            continue
        words = cand.split()
        if len(words) >= 3 and words[0].lower() == words[-1].lower():
            cand = " ".join(words[:-1])
        lab_match = cand
        break

    topic_match = _TOPIC_RE.search(text)
    gpa_match = _GPA_RE.search(text)

    lower = text.lower()
    selection_parts: list[str] = []
    if "interview" in lower:
        selection_parts.append("interview")
    if "statement of purpose" in lower or "sop" in lower or "motivation letter" in lower:
        selection_parts.append("statement of purpose")
    if "recommendation" in lower or "reference letter" in lower:
        selection_parts.append("recommendation letters")
    if "transcript" in lower:
        selection_parts.append("academic transcript")
    if "shortlisted" in lower or "selection committee" in lower:
        selection_parts.append("committee review")

    req_parts: list[str] = []
    if gpa_match:
        req_parts.append(f"GPA {gpa_match.group(1).replace(' ', '')}")
    if "undergraduate" in lower or "bachelor" in lower:
        req_parts.append("undergraduate")
    if "master" in lower or "graduate" in lower or "phd" in lower:
        req_parts.append("graduate")
    if "enrol" in lower or "currently enrolled" in lower:
        req_parts.append("enrolled student")

    pub_urls = re.findall(r"https?://(?:doi\.org|arxiv\.org)/[^\s\)\],]+", text)

    return StructuredEvidenceFields(
        duration_text=dur_match.group(1).strip() if dur_match else None,
        supervisor_name=sup_match,
        laboratory_name=lab_match,
        research_topic=topic_match.group(1).strip(" .,;") if topic_match else None,
        selection_process=", ".join(selection_parts) if selection_parts else None,
        academic_requirements=", ".join(req_parts) if req_parts else None,
        publications=list(dict.fromkeys(pub_urls)),
    )


def build_evidence(
    *,
    entity_type: str,
    entity_id: int,
    field_name: str,
    artifact: CollectedArtifact,
    supporting_text: str | None = None,
    confidence_override: str | None = None,
    verification_override: str | None = None,
    claim_status_override: str | None = None,
    confidence_score_override: float | None = None,
    source_timestamp: str | None = None,
) -> EvidenceRecord:
    """Create a validated EvidenceRecord from a CollectedArtifact."""
    conf_key = (confidence_override or artifact.confidence_level).lower()
    ver_key = (verification_override or artifact.verification_status).lower()
    conf_enum = _CONFIDENCE_MAP.get(conf_key, ConfidenceLevel.MEDIUM)
    ver_enum = _VERIFICATION_MAP.get(ver_key, VerificationStatus.UNKNOWN)

    if claim_status_override:
        claim_status = claim_status_override
    elif ver_enum == VerificationStatus.DIRECTLY_VERIFIED:
        claim_status = ClaimStatus.CONFIRMED.value
    elif ver_enum == VerificationStatus.SELF_REPORTED:
        claim_status = ClaimStatus.REPORTED.value
    elif ver_enum == VerificationStatus.INFERRED:
        claim_status = ClaimStatus.INFERRED.value
    else:
        claim_status = ClaimStatus.UNKNOWN.value

    score = (
        confidence_score_override
        if confidence_score_override is not None
        else _DEFAULT_CONFIDENCE_SCORES.get(conf_enum, 0.5)
    )
    ts = source_timestamp or (
        str(artifact.raw_data.get("timestamp"))
        if artifact.raw_data.get("timestamp")
        else artifact.retrieved_at.isoformat()
    )

    return EvidenceRecord(
        entity_type=entity_type,
        entity_id=entity_id,
        field_name=field_name,
        source_url=artifact.source_url,
        platform=artifact.platform,
        retrieved_at=artifact.retrieved_at,
        supporting_text=(supporting_text or artifact.supporting_text)[:1500],
        confidence_level=conf_enum,
        verification_status=ver_enum,
        claim_status=claim_status,
        confidence_score=round(score, 2),
        source_timestamp=ts,
    )
