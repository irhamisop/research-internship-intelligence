"""Candidate profile and research experience extraction from public artifacts."""

from __future__ import annotations

import re

from src.collectors.base import CollectedArtifact
from src.database.models import CandidateProfile, ResearchExperience
from src.extraction.candidate_verifier import classify_candidate_verification
from src.extraction.evidence_extractor import extract_structured_evidence_fields
from src.extraction.funding_extractor import extract_funding

_PATHWAY_PATTERNS: list[tuple[str, tuple[str, ...]]] = [
    ("cold_email", ("cold email", "cold-email", "emailed professors", "emailed a prof")),
    ("direct_professor_outreach", ("direct outreach", "reached out to", "contacted professor")),
    ("official_programme", ("fellowship", "summer program", "summer programme", "reu", "daad", "mitacs", "cern", "ssrf")),
    ("university_nomination", ("nominated by", "university nomination", "exchange agreement")),
    ("networking", ("conference", "referral", "introduced by", "networking")),
]

_KNOWN_LANGUAGES = (
    "Python",
    "C++",
    "C",
    "Rust",
    "Java",
    "Julia",
    "MATLAB",
    "R",
    "TypeScript",
    "JavaScript",
    "Go",
)

_KNOWN_TOOLS = (
    "PyTorch",
    "TensorFlow",
    "ROS",
    "ROS2",
    "ANSYS",
    "SolidWorks",
    "COMSOL",
    "OpenFOAM",
    "MuJoCo",
    "Gazebo",
    "Docker",
    "CUDA",
    "Git",
)


def detect_pathway(text: str) -> str:
    lower = text.lower()
    for pathway, keywords in _PATHWAY_PATTERNS:
        if any(kw in lower for kw in keywords):
            return pathway
    return "unknown"


_AMBIGUOUS_LANGUAGES = {"C", "R", "Go", "Julia"}

_STRICT_LANG_PATTERNS: dict[str, re.Pattern[str]] = {
    "C": re.compile(r"\bC\s+(?:programming|language)\b|\bC/C\+\+|\b(?:in|Python,|Java,|Rust,)\s+C\b(?![\w+#.])"),
    "R": re.compile(r"\bR\s+(?:programming|language|statistical)\b|\bRStudio\b|\bPython[/,]\s*R\b"),
    "Go": re.compile(r"\bGolang\b|\bGo\s+(?:programming|language)\b|\bPython[/,]\s*Go\b"),
    "Julia": re.compile(r"\bJulia\s+(?:programming|language)\b|\b(?:Python|MATLAB)[/,]\s*Julia\b"),
}


def extract_skills(text: str) -> tuple[list[str], list[str]]:
    # Strip browser JS-notice boilerplate so <noscript> warnings are never treated as JS skills
    cleaned = re.sub(
        r"(?:please\s+)?(?:enable|turn\s+on|requires?|without)\s+javascript[^.!?\n]*[.!?]?",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    langs: list[str] = []
    tools: list[str] = []
    for lang in _KNOWN_LANGUAGES:
        if lang in _AMBIGUOUS_LANGUAGES:
            if _STRICT_LANG_PATTERNS[lang].search(cleaned):
                langs.append(lang)
        elif lang == "C++":
            if re.search(r"\bC\+\+(?![\w+])", cleaned, re.IGNORECASE):
                langs.append(lang)
        elif re.search(rf"\b{re.escape(lang)}\b", cleaned, re.IGNORECASE):
            langs.append(lang)
    for tool in _KNOWN_TOOLS:
        if re.search(rf"\b{re.escape(tool)}\b", cleaned, re.IGNORECASE):
            tools.append(tool)
    return langs, tools


def extract_candidates_and_experiences(
    artifact: CollectedArtifact,
) -> list[tuple[CandidateProfile, ResearchExperience | None, str | None, str | None]]:
    """Extract zero or more (CandidateProfile, optional ResearchExperience, link_key, link_url) tuples."""
    results: list[tuple[CandidateProfile, ResearchExperience | None, str | None, str | None]] = []

    if artifact.platform == "github":
        repo = artifact.raw_data.get("repository") or {}
        owner = artifact.raw_data.get("owner") or {}
        owner_url = owner.get("html_url") or artifact.source_url
        name = owner.get("name") or owner.get("login")
        bio = owner.get("bio") or ""
        desc = repo.get("description") or ""
        combined = f"{bio} {desc} {' '.join(repo.get('topics') or [])}"
        langs, tools = extract_skills(combined)
        if repo.get("language") and repo["language"] not in langs:
            langs.insert(0, repo["language"])

        pathway = detect_pathway(combined)
        fields = extract_structured_evidence_fields(combined)
        has_internship = any(
            kw in combined.lower()
            for kw in ("intern", "fellow", "visiting", "research assistant", "summer research")
        )
        ver = classify_candidate_verification(
            artifact,
            combined,
            has_projects=True,
            has_internship_experience=has_internship,
        )
        candidate = CandidateProfile(
            full_name=name,
            current_institution=(owner.get("company") or "").lstrip("@") or None,
            country=owner.get("location") or None,
            profile_links={"github": owner_url},
            personal_website=owner.get("blog") or None,
            programming_languages=langs,
            engineering_tools=tools,
            github_repositories=[artifact.source_url],
            projects=[
                {
                    "title": repo.get("full_name"),
                    "url": artifact.source_url,
                    "description": desc,
                }
            ],
            primary_pathway=pathway,
            pathway_details=desc[:400] if desc else None,
            verification_tier=ver.tier.value,
            verification_evidence_summary=ver.evidence_reason,
            confidence_score=ver.confidence_score,
            claim_status=ver.claim_status.value,
            disciplines=[artifact.discipline] if artifact.discipline else [],
        )
        experience: ResearchExperience | None = None
        if has_internship:
            funding = extract_funding(combined)
            experience = ResearchExperience(
                institution=(owner.get("company") or "unknown").lstrip("@") or "unknown",
                lab_or_group=fields.laboratory_name,
                supervisor_name=fields.supervisor_name,
                discipline=artifact.discipline,
                research_area=fields.research_topic or artifact.discipline,
                research_topic=fields.research_topic,
                internship_title=repo.get("full_name") or "Research Internship Project",
                duration_text=fields.duration_text,
                contributions=[desc[:300]] if desc else [],
                obtained_via=pathway,
                experience_status="current" if "current" in ver.tier.value else "reported",
                funding_summary=(
                    f"Category {funding.funding_category.value}"
                    if funding.funding_category.value != "G"
                    else None
                ),
                application_pathway=pathway if pathway != "unknown" else None,
                selection_process=fields.selection_process,
                academic_requirements=fields.academic_requirements,
                technical_skills=list(dict.fromkeys([*langs, *tools])),
                project_experience=[repo.get("full_name")] if repo.get("full_name") else [],
                confidence_score=ver.confidence_score,
            )
        results.append((candidate, experience, "github", owner_url))

    elif artifact.platform in ("openalex", "crossref"):
        authors = artifact.raw_data.get("authors") or []
        pub_year = artifact.raw_data.get("publication_year")
        title = artifact.raw_data.get("title") or artifact.title
        abstract = artifact.raw_data.get("abstract") or ""
        combined = f"{title} {abstract}"
        langs, tools = extract_skills(combined)

        # Extract the lead author (first position or first listed) as a Researcher with Publications.
        # NEVER assume that publication authors secured a research internship.
        lead_authors = [a for a in authors if a.get("author_position") == "first"] or authors[:1]
        for auth in lead_authors:
            name = auth.get("name")
            if not name:
                continue
            affs = auth.get("institutions") or auth.get("affiliations") or []
            inst_name = affs[0] if affs else None
            profile_links: dict[str, str] = {}
            if auth.get("orcid"):
                profile_links["orcid"] = auth["orcid"]
            if auth.get("openalex_id"):
                profile_links["openalex"] = auth["openalex_id"]
            link_key = "orcid" if "orcid" in profile_links else ("openalex" if "openalex" in profile_links else None)
            link_url = profile_links.get(link_key) if link_key else None

            ver = classify_candidate_verification(
                artifact,
                combined,
                has_publications=True,
                has_internship_experience=False,
            )
            candidate = CandidateProfile(
                full_name=name,
                current_institution=inst_name,
                universities_attended=affs,
                profile_links=profile_links,
                programming_languages=langs,
                engineering_tools=tools,
                publications=[{"title": title, "url": artifact.source_url, "year": pub_year}],
                primary_pathway=detect_pathway(combined),
                verification_tier=ver.tier.value,
                verification_evidence_summary=ver.evidence_reason,
                confidence_score=ver.confidence_score,
                claim_status=ver.claim_status.value,
                disciplines=[artifact.discipline] if artifact.discipline else [],
            )
            results.append((candidate, None, link_key, link_url))

    elif artifact.platform in ("reddit", "youtube", "portfolios", "university_sites", "lab_sites"):
        text = (
            artifact.raw_data.get("selftext")
            or artifact.raw_data.get("description")
            or artifact.raw_data.get("text_excerpt")
            or artifact.supporting_text
        )
        combined = f"{artifact.title} {text}"
        langs, tools = extract_skills(combined)
        pathway = detect_pathway(combined)
        fields = extract_structured_evidence_fields(combined)
        funding = extract_funding(combined)
        author_name = artifact.raw_data.get("author") or artifact.raw_data.get("channel_title")
        profile_url = artifact.source_url

        lower_combined = combined.lower()
        # Guard: university_sites and lab_sites programme call pages are opportunities,
        # NOT individual candidate profiles unless an explicit person/spotlight signal exists.
        if artifact.platform in ("university_sites", "lab_sites"):
            person_signal = bool(author_name) or any(
                sig in lower_combined
                for sig in ("spotlight", "fellow profile", "meet our", "was selected for", "alumni", "recipient")
            )
            if not person_signal:
                return results
        is_applicant = any(
            kw in lower_combined
            for kw in ("applying for", "applying to", "looking for a research internship", "seeking research internship")
        )
        has_internship = (not is_applicant) and any(
            kw in lower_combined
            for kw in (
                "interned",
                "research intern",
                "summer research",
                "visiting student",
                "fellowship recipient",
            )
        )
        ver = classify_candidate_verification(
            artifact,
            combined,
            has_publications=bool(fields.publications),
            has_projects=artifact.platform == "portfolios",
            has_internship_experience=has_internship,
        )
        candidate = CandidateProfile(
            full_name=author_name if artifact.platform != "reddit" else None,
            profile_links={artifact.platform: profile_url},
            personal_website=profile_url if artifact.platform == "portfolios" else None,
            programming_languages=langs,
            engineering_tools=tools,
            primary_pathway=pathway,
            pathway_details=artifact.supporting_text[:500],
            verification_tier=ver.tier.value,
            verification_evidence_summary=ver.evidence_reason,
            confidence_score=ver.confidence_score,
            claim_status=ver.claim_status.value,
            disciplines=[artifact.discipline] if artifact.discipline else [],
        )
        experience: ResearchExperience | None = None
        if has_internship and ver.tier.value in (
            "confirmed_internship_recipient",
            "reported_internship_experience",
            "current_research_intern",
        ):
            experience = ResearchExperience(
                institution="unknown",
                lab_or_group=fields.laboratory_name,
                supervisor_name=fields.supervisor_name,
                discipline=artifact.discipline,
                research_area=fields.research_topic or artifact.discipline,
                research_topic=fields.research_topic,
                internship_title=artifact.title[:220],
                duration_text=fields.duration_text,
                publications=fields.publications,
                obtained_via=pathway,
                experience_status=(
                    "confirmed"
                    if ver.tier.value == "confirmed_internship_recipient"
                    else ("current" if ver.tier.value == "current_research_intern" else "reported")
                ),
                funding_summary=(
                    f"Category {funding.funding_category.value}"
                    if funding.funding_category.value != "G"
                    else None
                ),
                application_pathway=pathway if pathway != "unknown" else None,
                selection_process=fields.selection_process,
                academic_requirements=fields.academic_requirements,
                technical_skills=list(dict.fromkeys([*langs, *tools])),
                confidence_score=ver.confidence_score,
            )
        results.append((candidate, experience, artifact.platform, profile_url))

    return results
