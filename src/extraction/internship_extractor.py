"""Institution, laboratory, and research opportunity extraction."""

from __future__ import annotations

from datetime import UTC, datetime
import re

from src.collectors.base import CollectedArtifact
from src.config import ProjectConfig
from src.database.models import (
    ClaimStatus,
    ConfidenceLevel,
    Institution,
    Laboratory,
    Opportunity,
    Professor,
    WorkArrangement,
)
from src.discovery.source_manager import canonicalize_url
from src.extraction.evidence_extractor import (
    _PERSON_NOISE_WORDS,
    extract_structured_evidence_fields,
)
from src.extraction.funding_extractor import extract_funding
from src.extraction.profile_extractor import detect_pathway, extract_skills
from src.matching.eligibility import parse_deadline_date

_DISCIPLINE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "Mechanical Engineering": (
        "mechanical engineering",
        "thermodynamics",
        "fluid mechanics",
        "solid mechanics",
        "mechatronics",
        "heat transfer",
    ),
    "Aerospace Engineering": (
        "aerospace",
        "aeronautics",
        "astronautics",
        "propulsion",
        "aerodynamics",
        "orbital mechanics",
        "spacecraft",
    ),
    "Electrical and Computer Engineering": (
        "electrical engineering",
        "computer engineering",
        "vlsi",
        "semiconductor",
        "embedded systems",
        "signal processing",
        "photonics",
        "microelectronics",
    ),
    "Computer Science": (
        "computer science",
        "distributed systems",
        "algorithms",
        "compilers",
        "software engineering",
        "cybersecurity",
        "operating systems",
    ),
    "Artificial Intelligence": (
        "artificial intelligence",
        "machine learning",
        "deep learning",
        "natural language processing",
        "computer vision",
        "reinforcement learning",
    ),
    "Robotics": (
        "robotics",
        "autonomous systems",
        "slam",
        "legged locomotion",
        "manipulation",
        "control systems",
    ),
    "Energy and Environmental Engineering": (
        "energy",
        "renewable energy",
        "solar",
        "battery",
        "climate",
        "sustainability",
        "environmental engineering",
        "hydrology",
        "ecology",
    ),
    "Life Sciences": (
        "biology",
        "biomedical",
        "biotechnology",
        "neuroscience",
        "genomics",
        "molecular",
        "life sciences",
        "bioinformatics",
        "biosciences",
    ),
    "Physics": (
        "physics",
        "quantum",
        "particle physics",
        "astrophysics",
        "condensed matter",
        "high energy physics",
    ),
    "Economics and Social Sciences": (
        "economics",
        "econometrics",
        "social science",
        "public policy",
        "political science",
        "behavioral economics",
        "development economics",
    ),
    "Materials Science": (
        "materials science",
        "nanomaterials",
        "polymer",
        "metallurgy",
        "crystallography",
    ),
    "Mathematics": (
        "mathematics",
        "applied mathematics",
        "statistics",
        "stochastic",
        "optimization",
    ),
    "Interdisciplinary Research": (
        "interdisciplinary",
        "multidisciplinary",
        "all sciences",
        "stem fields",
    ),
}


def detect_disciplines(
    text: str,
    *,
    seed_disciplines: list[str] | None = None,
    config: ProjectConfig | None = None,
) -> list[str]:
    """Detect all relevant academic disciplines from text and seed metadata."""
    detected: list[str] = []
    for d in seed_disciplines or []:
        cleaned = str(d).strip()
        if cleaned and cleaned not in detected:
            detected.append(cleaned)

    lower = text.lower()
    keyword_map: dict[str, tuple[str, ...]] = dict(_DISCIPLINE_KEYWORDS)
    if config is not None:
        for disc in config.disciplines.disciplines:
            existing = keyword_map.get(disc.name, ())
            merged = tuple(dict.fromkeys([*existing, *(kw.lower() for kw in disc.keywords)]))
            keyword_map[disc.name] = merged

    for disc_name, keywords in keyword_map.items():
        if any(kw in lower for kw in keywords):
            if disc_name not in detected:
                detected.append(disc_name)

    if not detected:
        detected.append("Interdisciplinary Research")
    return detected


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
    text = f"{artifact.title}\n{artifact.raw_data.get('text_excerpt') or artifact.supporting_text}"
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
    if any(
        kw in lower
        for kw in (
            "international students",
            "open to international",
            "worldwide",
            "all nationalities",
            "open to students from",
            "open to applicants from",
            "from any country",
        )
    ) or re.search(r"\binternational\s+(?:\w+\s+){0,3}students?\b", lower):
        open_intl = True
    elif any(
        kw in lower
        for kw in (
            "u.s. citizens only",
            "us citizens only",
            "citizenship required",
            "domestic students only",
        )
    ):
        open_intl = False

    ug_elig: bool | None = None
    if re.search(r"\b(undergraduate|bachelor(?:'s)?|bsc)\b", lower):
        ug_elig = True
    grad_elig: bool | None = None
    if re.search(r"\b(master(?:'s)?|msc|graduate students?|phd|doctoral)\b", lower):
        grad_elig = True
    if "open only to undergraduate" in lower or "undergraduates only" in lower:
        ug_elig = True
        grad_elig = False
    if "not open to graduate" in lower or "no graduate students" in lower:
        grad_elig = False

    deadline_match = re.search(
        r"(?:deadline|apply by|closing date|applications? due|applications? close)[:\s]+"
        r"(\d{4}-\d{2}-\d{2}|"
        r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
        r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
        r"\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?|"
        r"\d{1,2}(?:st|nd|rd|th)?\s+(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
        r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
        r"(?:\s+\d{4})?)",
        text,
        re.IGNORECASE,
    )
    app_deadline = deadline_match.group(1).strip() if deadline_match else None
    parsed_dl = parse_deadline_date(app_deadline)
    is_expired = False
    if parsed_dl is not None:
        is_expired = parsed_dl < datetime.now(UTC).date()
    elif any(
        kw in lower
        for kw in (
            "applications are closed",
            "applications are now closed",
            "application period has closed",
            "application window is closed",
            "no longer accepting applications",
            "deadline has passed",
        )
    ):
        is_expired = True

    req_docs: list[str] = []
    if re.search(r"\b(?:cv|curriculum vitae|resume)\b", lower):
        req_docs.append("CV / Resume")
    if "transcript" in lower:
        req_docs.append("Academic Transcript")
    if "statement of purpose" in lower or "motivation letter" in lower or "personal statement" in lower:
        req_docs.append("Statement of Purpose")
    if "recommendation" in lower or "reference letter" in lower or "referee" in lower:
        req_docs.append("Recommendation Letters")
    if "cover letter" in lower:
        req_docs.append("Cover Letter")

    seed_discs: list[str] = []
    if seed.get("discipline"):
        seed_discs.append(str(seed["discipline"]))
    for d in seed.get("disciplines") or []:
        if str(d) not in seed_discs:
            seed_discs.append(str(d))
    if not seed_discs and artifact.discipline:
        seed_discs.append(artifact.discipline)
    all_disciplines = detect_disciplines(text, seed_disciplines=seed_discs)
    primary_discipline = all_disciplines[0]

    canonical_src = canonicalize_url(artifact.source_url) if artifact.source_url else None
    source_urls = [canonical_src] if canonical_src else []

    return Opportunity(
        institution_id=institution_id,
        title=seed.get("title") or artifact.title,
        programme_name=seed.get("title") or artifact.title,
        discipline=primary_discipline,
        disciplines=all_disciplines,
        research_areas=artifact.raw_data.get("headings", [])[:5],
        description=artifact.supporting_text[:1000],
        official_url=artifact.source_url,
        source_urls=source_urls,
        application_deadline=app_deadline,
        required_documents=req_docs,
        is_expired=is_expired,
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
        first_discovered_at=artifact.retrieved_at,
        last_verified_at=artifact.retrieved_at,
        claim_status=ClaimStatus.CONFIRMED.value,
        confidence_score=0.88,
        confidence_level=ConfidenceLevel.HIGH,
    )


def extract_public_professors(
    text: str,
    *,
    institution_id: int | None = None,
    laboratory_id: int | None = None,
    source_url: str | None = None,
    discipline: str | None = None,
    research_areas: list[str] | None = None,
) -> list[Professor]:
    """Extract publicly named professors/PIs from official lab or programme text without private PII."""
    if not text:
        return []
    pattern = re.compile(
        r"\b(?:Prof\.?|Professor|Dr\.?)\s+([A-Z][a-z\-]{1,20}(?:\s+[A-Z]\.?)?(?:\s+[A-Z][a-z\-]{1,24}){1,2})"
    )
    lower = text.lower()
    accepting = "unknown"
    undergrad_ev: str | None = None
    if any(k in lower for k in ("accepting", "looking for intern", "open position", "call for interns", "summer students")):
        accepting = "accepting_documented"
        undergrad_ev = text[:400]

    profs: list[Professor] = []
    seen: set[str] = set()
    for match in pattern.finditer(text):
        tokens = match.group(1).split()
        while tokens and tokens[-1].lower() in _PERSON_NOISE_WORDS:
            tokens.pop()
        name = " ".join(tokens)
        low_tokens = name.lower().split()
        if len(low_tokens) < 2 or any(tok in _PERSON_NOISE_WORDS for tok in low_tokens) or "-" in name:
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        areas = list(dict.fromkeys([*(research_areas or []), *([discipline] if discipline else [])]))[:6]
        profs.append(
            Professor(
                institution_id=institution_id,
                laboratory_id=laboratory_id,
                full_name=name,
                research_areas=areas,
                lab_website=source_url,
                official_contact_url=source_url,
                undergrad_supervision_evidence=undergrad_ev,
                accepting_status=accepting,
            )
        )
        if len(profs) >= 10:
            break
    return profs


def extract_laboratory_and_professor(
    artifact: CollectedArtifact,
    *,
    institution_id: int | None = None,
) -> tuple[Laboratory | None, Professor | None]:
    """Extract Laboratory and Professor records only when explicit evidence exists."""
    seed = artifact.raw_data.get("seed_metadata") or {}
    text = f"{artifact.title}\n{artifact.raw_data.get('text_excerpt') or artifact.supporting_text}"
    fields = extract_structured_evidence_fields(text)
    lower = text.lower()

    lab_name = (
        seed.get("title")
        if artifact.artifact_kind == "lab_page" and seed.get("title")
        else fields.laboratory_name
    )
    lab: Laboratory | None = None
    if lab_name and institution_id is not None:
        lab = Laboratory(
            institution_id=institution_id,
            name=str(lab_name)[:255],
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
            official_contact_url=artifact.source_url,
            undergrad_supervision_evidence=undergrad_ev,
            accepting_status=accepting,
        )
    else:
        profs = extract_public_professors(
            text,
            institution_id=institution_id,
            source_url=artifact.source_url,
            discipline=artifact.discipline,
            research_areas=artifact.raw_data.get("headings", [])[:3],
        )
        if profs:
            prof = profs[0]

    return lab, prof
