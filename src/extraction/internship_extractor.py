"""Institution, laboratory, and research opportunity extraction."""

from __future__ import annotations

import re

from src.collectors.base import CollectedArtifact
from src.database.models import (
    ClaimStatus,
    ConfidenceLevel,
    Institution,
    Laboratory,
    Opportunity,
    Professor,
    WorkArrangement,
)
from src.extraction.evidence_extractor import extract_structured_evidence_fields
from src.extraction.funding_extractor import extract_funding
from src.extraction.profile_extractor import detect_pathway, extract_skills


def extract_institutions(artifact: CollectedArtifact) -> list[Institution]:
    """Extract Institution records from OpenAlex metadata or university/lab seed pages."""
    institutions: list[Institution] = []

    if artifact.platform == "openalex":
        for inst in artifact.raw_data.get("institutions") or []:
            name = (inst.get("name") or "").strip()
            if not name:
                continue
            institutions.append(
                Institution(
                    name=name,
                    institution_type=inst.get("type") or "university",
                    country=inst.get("country_code"),
                    specialisations=[artifact.discipline] if artifact.discipline else [],
                )
            )

    elif artifact.platform in ("university_sites", "lab_sites"):
        seed = artifact.raw_data.get("seed_metadata") or {}
        name = (seed.get("title") or artifact.title or "").strip()
        if name:
            institutions.append(
                Institution(
                    name=name,
                    institution_type="laboratory" if artifact.platform == "lab_sites" else "university",
                    country=seed.get("country"),
                    region=seed.get("region"),
                    specialisations=[artifact.discipline] if artifact.discipline else [],
                    official_website=artifact.source_url,
                )
            )

    return institutions


def extract_opportunity(
    artifact: CollectedArtifact,
    *,
    institution_id: int | None = None,
) -> Opportunity | None:
    """Extract a structured Opportunity from university/lab programme pages."""
    if artifact.platform not in ("university_sites", "lab_sites"):
        return None

    seed = artifact.raw_data.get("seed_metadata") or {}
    text = f"{artifact.title} {artifact.raw_data.get('text_excerpt') or artifact.supporting_text}"
    lower = text.lower()
    funding = extract_funding(text)
    fields = extract_structured_evidence_fields(text)
    langs, tools = extract_skills(text)
    pathway = detect_pathway(text)

    if "remote" in lower and ("on-site" in lower or "in-person" in lower):
        work_mode = WorkArrangement.HYBRID
    elif "fully remote" in lower or "remote internship" in lower:
        work_mode = WorkArrangement.FULLY_REMOTE
    elif "on-site" in lower or "in person" in lower or "campus" in lower or "visiting" in lower:
        work_mode = WorkArrangement.ON_SITE
    else:
        work_mode = WorkArrangement.UNKNOWN

    open_intl: bool | None = None
    if any(kw in lower for kw in ("international students", "worldwide", "all nationalities", "open to students from")):
        open_intl = True

    ug_elig: bool | None = None
    if re.search(r"\b(undergraduate|bachelor(?:'s)?)\b", lower):
        ug_elig = True
    grad_elig: bool | None = None
    if re.search(r"\b(master(?:'s)?|graduate students?|phd)\b", lower):
        grad_elig = True

    deadline_match = re.search(
        r"(?:deadline|apply by|closing date|applications? due)[:\s]+"
        r"(\d{4}-\d{2}-\d{2}|[A-Za-z0-9,\-\s]{4,32}\d{4})",
        text,
        re.IGNORECASE,
    )
    app_deadline = deadline_match.group(1).strip() if deadline_match else None

    return Opportunity(
        institution_id=institution_id,
        title=seed.get("title") or artifact.title,
        programme_name=seed.get("title") or artifact.title,
        discipline=artifact.discipline or seed.get("discipline") or "Interdisciplinary Research",
        research_areas=artifact.raw_data.get("headings", [])[:5],
        description=artifact.supporting_text[:1000],
        official_url=artifact.source_url,
        application_deadline=app_deadline,
        region=seed.get("region"),
        country=seed.get("country"),
        work_arrangement=work_mode,
        open_to_international=open_intl,
        undergraduate_eligible=ug_elig,
        graduate_eligible=grad_elig,
        funding_category=funding.funding_category,
        monthly_stipend=funding.monthly_stipend,
        currency=funding.currency,
        accommodation_covered=funding.accommodation_covered,
        meals_covered=funding.meals_covered,
        international_flights_covered=funding.international_flights_covered,
        insurance_covered=funding.insurance_covered,
        visa_assistance=funding.visa_assistance,
        programme_fees_covered=funding.programme_fees_covered,
        duration_text=fields.duration_text,
        laboratory_name=fields.laboratory_name,
        supervisor_name=fields.supervisor_name,
        research_topic=fields.research_topic,
        application_pathway=pathway if pathway != "unknown" else "official_programme",
        selection_process=fields.selection_process,
        academic_requirements=fields.academic_requirements,
        required_skills=list(dict.fromkeys([*langs, *tools])),
        application_instructions=(
            "See official programme page for application portal and required documents."
            if artifact.source_url
            else None
        ),
        source_type="official",
        last_verified_at=artifact.retrieved_at,
        claim_status=ClaimStatus.CONFIRMED.value,
        confidence_score=0.88,
        confidence_level=ConfidenceLevel.HIGH,
    )


def extract_laboratory_and_professor(
    artifact: CollectedArtifact,
    *,
    institution_id: int | None = None,
) -> tuple[Laboratory | None, Professor | None]:
    """Extract Laboratory and Professor records only when explicit evidence exists."""
    text = f"{artifact.title} {artifact.raw_data.get('text_excerpt') or artifact.supporting_text}"
    fields = extract_structured_evidence_fields(text)
    lower = text.lower()

    lab: Laboratory | None = None
    if fields.laboratory_name and institution_id is not None:
        lab = Laboratory(
            institution_id=institution_id,
            name=fields.laboratory_name,
            research_areas=artifact.raw_data.get("headings", [])[:5],
            website=artifact.source_url,
            accepts_undergraduates_evidence=(
                artifact.supporting_text[:400]
                if any(k in lower for k in ("undergraduate", "summer research", "visiting student", "research intern"))
                else None
            ),
        )

    prof: Professor | None = None
    if fields.supervisor_name:
        accepting = "unknown"
        undergrad_ev: str | None = None
        if any(k in lower for k in ("accepting", "looking for intern", "open position", "call for interns")):
            accepting = "accepting_documented"
            undergrad_ev = artifact.supporting_text[:400]
        prof = Professor(
            institution_id=institution_id,
            full_name=fields.supervisor_name,
            research_areas=[fields.research_topic] if fields.research_topic else ([artifact.discipline] if artifact.discipline else []),
            lab_website=artifact.source_url,
            undergrad_supervision_evidence=undergrad_ev,
            accepting_status=accepting,
        )

    return lab, prof
