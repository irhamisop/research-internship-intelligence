"""Modular Milestone 3 service layer for user onboarding, CV intelligence, readiness, and management."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.config import ProjectConfig
from src.database.models import UserDocument, UserExternalProfile, UserProfile
from src.discovery.source_manager import SourceManager
from src.profiles.cv_parser import extract_text_from_bytes, parse_cv_text
from src.profiles.enrichment import enrich_from_public_profile
from src.profiles.readiness import analyze_research_readiness
from src.profiles.taxonomy import (
    build_eligibility_profile,
    classify_research_experience_level,
    map_disciplines,
    normalize_skills,
)


class OnboardingRequest(BaseModel):
    """Structured onboarding payload where all optional fields can be omitted cleanly."""

    # Basic information
    full_name: str | None = None
    email: str | None = None
    country_of_residence: str | None = None
    nationality: str | None = None
    institution: str | None = None
    degree: str | None = None
    educational_level: str = "Undergraduate"
    current_year: str | None = None
    expected_graduation_year: int | None = None

    # Academic background
    major_specialisation: str | None = None
    gpa: str | None = None
    relevant_coursework: list[str] = Field(default_factory=list)
    academic_achievements: list[str] = Field(default_factory=list)
    scholarships_awards: list[str] = Field(default_factory=list)

    # Research background
    previous_research_experience: list[dict[str, Any]] = Field(default_factory=list)
    publications: list[dict[str, Any]] = Field(default_factory=list)
    research_projects: list[dict[str, Any]] = Field(default_factory=list)
    lab_experience: list[str] = Field(default_factory=list)
    research_topics: list[str] = Field(default_factory=list)
    disciplines_of_interest: list[str] = Field(default_factory=list)

    # Technical skills
    programming_languages: list[str] = Field(default_factory=list)
    engineering_software: list[str] = Field(default_factory=list)
    simulation_tools: list[str] = Field(default_factory=list)
    data_analysis_skills: list[str] = Field(default_factory=list)
    research_methodologies: list[str] = Field(default_factory=list)
    other_capabilities: list[str] = Field(default_factory=list)

    # Portfolio
    github_url: str | None = None
    linkedin_url: str | None = None
    google_scholar_url: str | None = None
    portfolio_url: str | None = None
    researchgate_url: str | None = None
    publication_links: list[str] = Field(default_factory=list)

    # Phase 4 preferences
    preferred_regions: list[str] = Field(default_factory=list)
    preferred_countries: list[str] = Field(default_factory=list)
    preferred_work_arrangements: list[str] = Field(default_factory=list)
    funding_requirement: str = "any"
    preferred_currency: str = "USD"
    privacy_settings: dict[str, Any] = Field(
        default_factory=lambda: {
            "store_cv_raw_text": True,
            "allow_public_enrichment": True,
            "allow_profile_for_matching": True,
        }
    )


class ProfileUpdateRequest(BaseModel):
    """Partial update payload for editing any user profile field."""

    full_name: str | None = None
    email: str | None = None
    country_of_residence: str | None = None
    nationality: str | None = None
    institution: str | None = None
    degree: str | None = None
    educational_level: str | None = None
    current_year: str | None = None
    expected_graduation_year: int | None = None
    major_specialisation: str | None = None
    gpa: str | None = None
    relevant_coursework: list[str] | None = None
    academic_achievements: list[str] | None = None
    scholarships_awards: list[str] | None = None
    previous_research_experience: list[dict[str, Any]] | None = None
    publications: list[dict[str, Any]] | None = None
    research_projects: list[dict[str, Any]] | None = None
    lab_experience: list[str] | None = None
    research_topics: list[str] | None = None
    disciplines_of_interest: list[str] | None = None
    programming_languages: list[str] | None = None
    engineering_software: list[str] | None = None
    simulation_tools: list[str] | None = None
    data_analysis_skills: list[str] | None = None
    research_methodologies: list[str] | None = None
    other_capabilities: list[str] | None = None
    github_url: str | None = None
    linkedin_url: str | None = None
    google_scholar_url: str | None = None
    portfolio_url: str | None = None
    researchgate_url: str | None = None
    publication_links: list[str] | None = None
    preferred_regions: list[str] | None = None
    preferred_countries: list[str] | None = None
    preferred_work_arrangements: list[str] | None = None
    funding_requirement: str | None = None
    preferred_currency: str | None = None


def compute_completion_pct(profile: UserProfile) -> float:
    """Compute profile completeness percentage across core and optional dimensions."""
    checks = [
        bool(profile.full_name),
        bool(profile.email),
        bool(profile.country_of_residence),
        bool(profile.institution),
        bool(profile.degree or profile.major_specialisation),
        bool(profile.educational_level),
        bool(profile.disciplines_of_interest),
        bool(profile.research_topics),
        bool(profile.programming_languages or profile.engineering_software or profile.other_capabilities),
        bool(profile.research_projects or profile.completed_projects or profile.previous_research_experience),
        bool(profile.github_url or profile.linkedin_url or profile.google_scholar_url or profile.portfolio_url),
        bool(profile.preferred_regions or profile.preferred_countries),
    ]
    return round((sum(1 for c in checks if c) / len(checks)) * 100.0, 1)


def _sync_derived_fields(profile: UserProfile, config: ProjectConfig | None = None) -> None:
    """Recompute Phase 4 standardized fields, readiness report, and completion %."""
    raw_skills = [
        *(profile.programming_languages or []),
        *(profile.engineering_software or []),
        *(profile.simulation_tools or []),
        *(profile.lab_experience or []),
        *(profile.data_analysis_skills or []),
        *(profile.research_methodologies or []),
        *(profile.other_capabilities or []),
    ]
    profile.standardized_skills = normalize_skills(raw_skills)
    profile.discipline_keys = map_disciplines(profile.disciplines_of_interest or [], config)
    profile.has_prior_research = bool(profile.previous_research_experience) or profile.has_prior_research
    profile.has_publications = bool(profile.publications or profile.publication_links) or profile.has_publications
    profile.worked_with_labs = bool(profile.lab_experience) or profile.worked_with_labs

    profile.research_experience_level = classify_research_experience_level(
        has_publications=profile.has_publications,
        publications_count=len(profile.publications or []),
        has_prior_research=profile.has_prior_research,
        prior_experience_count=len(profile.previous_research_experience or []),
        worked_with_labs=profile.worked_with_labs,
        projects_count=len(profile.research_projects or []) + len(profile.completed_projects or []),
    )
    profile.eligibility_profile = build_eligibility_profile(
        educational_level=profile.educational_level,
        country_of_residence=profile.country_of_residence,
        nationality=profile.nationality,
        expected_graduation_year=profile.expected_graduation_year,
        gpa=profile.gpa,
    )
    profile.profile_completion_pct = compute_completion_pct(profile)
    profile.readiness_report = analyze_research_readiness(profile)


class UserProfileService:
    """Service orchestrating Milestone 3 user onboarding, CV parsing, enrichment, and management."""

    def __init__(self, session: Session, config: ProjectConfig | None = None) -> None:
        self.session = session
        self.config = config

    def register_and_onboard(self, data: OnboardingRequest) -> UserProfile:
        """Register a new user profile from structured onboarding input."""
        attribution: dict[str, str] = {}
        for field_name, value in data.model_dump(exclude={"privacy_settings"}).items():
            if value not in (None, [], {}, ""):
                attribution[field_name] = "user_provided"

        profile = UserProfile(
            full_name=data.full_name,
            email=data.email,
            country_of_residence=data.country_of_residence,
            study_country=data.country_of_residence,
            nationality=data.nationality,
            institution=data.institution,
            degree=data.degree,
            educational_level=data.educational_level,
            current_year=data.current_year,
            expected_graduation_year=data.expected_graduation_year,
            major_specialisation=data.major_specialisation,
            gpa=data.gpa,
            relevant_coursework=data.relevant_coursework,
            academic_achievements=data.academic_achievements,
            scholarships_awards=data.scholarships_awards,
            previous_research_experience=data.previous_research_experience,
            publications=data.publications,
            research_projects=data.research_projects,
            lab_experience=data.lab_experience,
            research_topics=data.research_topics,
            disciplines_of_interest=data.disciplines_of_interest,
            programming_languages=data.programming_languages,
            engineering_software=data.engineering_software,
            simulation_tools=data.simulation_tools,
            data_analysis_skills=data.data_analysis_skills,
            research_methodologies=data.research_methodologies,
            other_capabilities=data.other_capabilities,
            github_url=data.github_url,
            linkedin_url=data.linkedin_url,
            google_scholar_url=data.google_scholar_url,
            portfolio_url=data.portfolio_url,
            researchgate_url=data.researchgate_url,
            publication_links=data.publication_links,
            preferred_regions=data.preferred_regions,
            preferred_countries=data.preferred_countries,
            preferred_work_arrangements=data.preferred_work_arrangements,
            funding_requirement=data.funding_requirement,
            preferred_currency=data.preferred_currency,
            privacy_settings=data.privacy_settings,
            source_attribution=attribution,
        )
        _sync_derived_fields(profile, self.config)
        self.session.add(profile)
        self.session.flush()
        return profile

    def apply_onboarding(self, profile: UserProfile, data: OnboardingRequest) -> UserProfile:
        """Apply structured onboarding fields to an existing authenticated user profile."""
        attribution = dict(profile.source_attribution or {})
        updates = data.model_dump(exclude={"privacy_settings"})
        for field_name, value in updates.items():
            if field_name == "email":
                if value is not None:
                    normalized = value.strip().lower()
                    if normalized and normalized != (profile.email or "").strip().lower():
                        existing = self.session.scalar(
                            select(UserProfile).where(
                                UserProfile.email == normalized,
                                UserProfile.id != profile.id,
                            )
                        )
                        if existing is not None:
                            raise ValueError("Email address is already in use")
                        profile.email = normalized
                        attribution["email"] = "user_provided"
                continue
            if value not in (None, [], {}, "") or field_name == "educational_level":
                setattr(profile, field_name, value)
                if field_name == "country_of_residence":
                    profile.study_country = value
                attribution[field_name] = "user_provided"

        if data.privacy_settings:
            merged_privacy = dict(profile.privacy_settings or {})
            merged_privacy.update(data.privacy_settings)
            profile.privacy_settings = merged_privacy

        profile.source_attribution = attribution
        _sync_derived_fields(profile, self.config)
        self.session.flush()
        return profile

    def get_profile(self, user_id: int) -> UserProfile | None:
        return self.session.get(UserProfile, user_id)

    def update_profile(self, user_id: int, updates: ProfileUpdateRequest) -> UserProfile | None:
        profile = self.session.get(UserProfile, user_id)
        if profile is None:
            return None

        attribution = dict(profile.source_attribution or {})
        for field_name, value in updates.model_dump(exclude_unset=True).items():
            setattr(profile, field_name, value)
            if field_name == "country_of_residence":
                profile.study_country = value
            attribution[field_name] = "user_provided"
        profile.source_attribution = attribution
        _sync_derived_fields(profile, self.config)
        self.session.flush()
        return profile

    def upload_and_parse_document(
        self,
        user_id: int,
        *,
        filename: str,
        content_bytes: bytes,
        document_type: str = "cv",
        mime_type: str | None = None,
    ) -> UserDocument:
        """Parse an uploaded CV or academic document without auto-overwriting the profile."""
        profile = self.session.get(UserProfile, user_id)
        if profile is None:
            raise ValueError(f"User profile {user_id} not found")

        max_docx_bytes = (
            self.config.settings.rii_max_docx_uncompressed_bytes
            if self.config is not None
            else 10 * 1024 * 1024
        )
        raw_text = extract_text_from_bytes(
            filename,
            content_bytes,
            max_docx_uncompressed_bytes=max_docx_bytes,
        )
        parsed = parse_cv_text(raw_text)
        store_raw = (profile.privacy_settings or {}).get("store_cv_raw_text", True)

        doc = UserDocument(
            user_profile_id=user_id,
            filename=filename,
            document_type=document_type,
            mime_type=mime_type,
            raw_text=raw_text if store_raw else "",
            extracted_data={
                **parsed.extracted_data,
                "source_snippets": parsed.source_snippets,
                "parse_warnings": parsed.parse_warnings,
            },
            extraction_status="parsed_with_warnings" if parsed.parse_warnings else "parsed",
            reviewed_by_user=False,
        )
        self.session.add(doc)
        self.session.flush()
        return doc

    def review_and_apply_document(
        self,
        user_id: int,
        document_id: int,
        *,
        corrections: dict[str, Any] | None = None,
        apply_to_profile: bool = True,
    ) -> tuple[UserDocument, UserProfile]:
        """Allow the user to review/correct extracted CV data before merging into their profile."""
        profile = self.session.get(UserProfile, user_id)
        doc = self.session.get(UserDocument, document_id)
        if profile is None or doc is None or doc.user_profile_id != user_id:
            raise ValueError("User profile or document not found")

        merged_data = dict(doc.extracted_data or {})
        if corrections:
            for k, v in corrections.items():
                merged_data[k] = v
        doc.extracted_data = merged_data
        doc.reviewed_by_user = True
        doc.extraction_status = "applied" if apply_to_profile else "reviewed"

        if apply_to_profile:
            attribution = dict(profile.source_attribution or {})
            if merged_data.get("full_name") and not profile.full_name:
                profile.full_name = merged_data["full_name"]
                attribution["full_name"] = "cv_extracted"
            if merged_data.get("email") and not profile.email:
                profile.email = merged_data["email"]
                attribution["email"] = "cv_extracted"
            if merged_data.get("gpa") and not profile.gpa:
                profile.gpa = merged_data["gpa"]
                attribution["gpa"] = "cv_extracted"
            if merged_data.get("expected_graduation_year") and not profile.expected_graduation_year:
                profile.expected_graduation_year = merged_data["expected_graduation_year"]
                attribution["expected_graduation_year"] = "cv_extracted"

            if merged_data.get("research_experience"):
                profile.previous_research_experience = [
                    *(profile.previous_research_experience or []),
                    *merged_data["research_experience"],
                ]
                attribution["previous_research_experience"] = "cv_extracted"
            if merged_data.get("projects"):
                profile.research_projects = [
                    *(profile.research_projects or []),
                    *merged_data["projects"],
                ]
                attribution["research_projects"] = "cv_extracted"
            if merged_data.get("publications"):
                profile.publications = [
                    *(profile.publications or []),
                    *merged_data["publications"],
                ]
                attribution["publications"] = "cv_extracted"
            if merged_data.get("awards"):
                profile.academic_achievements = list(
                    dict.fromkeys([*(profile.academic_achievements or []), *merged_data["awards"]])
                )
                attribution["academic_achievements"] = "cv_extracted"

            tech = merged_data.get("technical_skills") or {}
            if tech.get("programming_languages"):
                profile.programming_languages = list(
                    dict.fromkeys([*(profile.programming_languages or []), *tech["programming_languages"]])
                )
                attribution["programming_languages"] = "cv_extracted"
            if tech.get("engineering_and_scientific_software"):
                profile.engineering_software = list(
                    dict.fromkeys([*(profile.engineering_software or []), *tech["engineering_and_scientific_software"]])
                )
                attribution["engineering_software"] = "cv_extracted"
            if tech.get("lab_techniques"):
                profile.lab_experience = list(
                    dict.fromkeys([*(profile.lab_experience or []), *tech["lab_techniques"]])
                )
                attribution["lab_experience"] = "cv_extracted"
            if tech.get("research_methodologies"):
                profile.research_methodologies = list(
                    dict.fromkeys([*(profile.research_methodologies or []), *tech["research_methodologies"]])
                )
                attribution["research_methodologies"] = "cv_extracted"

            links = merged_data.get("portfolio_links") or {}
            for key in ("github_url", "linkedin_url", "google_scholar_url", "researchgate_url", "personal_website"):
                target_attr = "portfolio_url" if key == "personal_website" else key
                if links.get(key) and not getattr(profile, target_attr):
                    setattr(profile, target_attr, links[key])
                    attribution[target_attr] = "cv_extracted"

            profile.source_attribution = attribution
            _sync_derived_fields(profile, self.config)

        self.session.flush()
        return doc, profile

    def connect_external_profile(
        self,
        user_id: int,
        *,
        platform: str,
        profile_url: str,
        source_manager: SourceManager,
    ) -> UserExternalProfile:
        """Connect and cross-reference a public academic/professional profile."""
        profile = self.session.get(UserProfile, user_id)
        if profile is None:
            raise ValueError(f"User profile {user_id} not found")
        if not (profile.privacy_settings or {}).get("allow_public_enrichment", True):
            raise PermissionError("User privacy settings prohibit public profile enrichment.")

        res = enrich_from_public_profile(
            profile,
            platform=platform,
            profile_url=profile_url,
            source_manager=source_manager,
        )
        ext = UserExternalProfile(
            user_profile_id=user_id,
            platform=res.platform,
            profile_url=res.profile_url,
            username_or_id=res.username_or_id,
            verification_status=res.verification_status,
            verification_reason=res.verification_reason,
            imported_data=res.imported_data,
            connected=True,
        )
        self.session.add(ext)

        if res.verification_status == "verified" and res.imported_data:
            attribution = dict(profile.source_attribution or {})
            if res.imported_data.get("programming_languages"):
                profile.programming_languages = list(
                    dict.fromkeys(
                        [*(profile.programming_languages or []), *res.imported_data["programming_languages"]]
                    )
                )
                attribution.setdefault("programming_languages", f"public_source_imported:{res.platform}")
            if res.imported_data.get("projects"):
                existing_urls = {p.get("url") for p in (profile.research_projects or []) if isinstance(p, dict)}
                new_projs = [
                    {**p, "source": f"public_source:{res.platform}"}
                    for p in res.imported_data["projects"]
                    if p.get("url") not in existing_urls
                ]
                profile.research_projects = [*(profile.research_projects or []), *new_projs]
                attribution.setdefault("research_projects", f"public_source_imported:{res.platform}")
            profile.source_attribution = attribution
            _sync_derived_fields(profile, self.config)

        self.session.flush()
        return ext

    def disconnect_external_profile(self, user_id: int, external_profile_id: int) -> bool:
        ext = self.session.get(UserExternalProfile, external_profile_id)
        profile = self.session.get(UserProfile, user_id)
        if ext is None or profile is None or ext.user_profile_id != user_id:
            return False

        # Remove imported projects attributed to this external platform
        marker = f"public_source:{ext.platform}"
        profile.research_projects = [
            p for p in (profile.research_projects or [])
            if not (isinstance(p, dict) and p.get("source") == marker)
        ]
        ext.connected = False
        ext.verification_status = "disconnected"
        _sync_derived_fields(profile, self.config)
        self.session.flush()
        return True

    def generate_profile_summary(self, user_id: int) -> dict[str, Any] | None:
        """Return the complete structured academic & research profile with readiness & attribution."""
        profile = self.session.get(UserProfile, user_id)
        if profile is None:
            return None
        _sync_derived_fields(profile, self.config)
        docs = list(
            self.session.scalars(
                select(UserDocument).where(UserDocument.user_profile_id == user_id)
            ).all()
        )
        exts = list(
            self.session.scalars(
                select(UserExternalProfile).where(
                    UserExternalProfile.user_profile_id == user_id,
                    UserExternalProfile.connected.is_(True),
                )
            ).all()
        )
        return {
            "user_id": profile.id,
            "basic_information": {
                "full_name": profile.full_name,
                "email": profile.email,
                "country_of_residence": profile.country_of_residence,
                "nationality": profile.nationality,
                "university": profile.institution,
                "degree": profile.degree,
                "educational_level": profile.educational_level,
                "current_year": profile.current_year,
                "expected_graduation_year": profile.expected_graduation_year,
            },
            "academic_background": {
                "major_specialisation": profile.major_specialisation,
                "gpa": profile.gpa,
                "relevant_coursework": profile.relevant_coursework,
                "academic_achievements": profile.academic_achievements,
                "scholarships_awards": profile.scholarships_awards,
            },
            "research_experience": profile.previous_research_experience,
            "technical_competency": {
                "programming_languages": profile.programming_languages,
                "engineering_software": profile.engineering_software,
                "simulation_tools": profile.simulation_tools,
                "lab_experience": profile.lab_experience,
                "research_methodologies": profile.research_methodologies,
                "other_capabilities": profile.other_capabilities,
                "standardized_skills": profile.standardized_skills,
            },
            "research_interests": {
                "disciplines_of_interest": profile.disciplines_of_interest,
                "discipline_keys": profile.discipline_keys,
                "research_topics": profile.research_topics,
            },
            "publications": profile.publications,
            "projects": profile.research_projects,
            "portfolio_links": {
                "github_url": profile.github_url,
                "linkedin_url": profile.linkedin_url,
                "google_scholar_url": profile.google_scholar_url,
                "portfolio_url": profile.portfolio_url,
                "researchgate_url": profile.researchgate_url,
                "publication_links": profile.publication_links,
            },
            "research_readiness": profile.readiness_report,
            "profile_completion_pct": profile.profile_completion_pct,
            "source_attribution": profile.source_attribution,
            "documents_count": len(docs),
            "connected_external_profiles": [
                {
                    "id": e.id,
                    "platform": e.platform,
                    "profile_url": e.profile_url,
                    "verification_status": e.verification_status,
                }
                for e in exts
            ],
            "privacy_settings": profile.privacy_settings,
        }

    def build_matching_readiness_payload(self, user_id: int) -> dict[str, Any] | None:
        """Phase 4: Structured profile payload prepared for Milestone 4 explainable matching."""
        profile = self.session.get(UserProfile, user_id)
        if profile is None:
            return None
        if not (profile.privacy_settings or {}).get("allow_profile_for_matching", True):
            raise PermissionError("User privacy settings prohibit using profile for matching.")
        _sync_derived_fields(profile, self.config)
        return {
            "user_id": profile.id,
            "standardized_skills": profile.standardized_skills,
            "discipline_keys": profile.discipline_keys,
            "disciplines_of_interest": profile.disciplines_of_interest,
            "research_topics": profile.research_topics,
            "eligibility": profile.eligibility_profile,
            "geographic_preferences": {
                "preferred_regions": profile.preferred_regions,
                "preferred_countries": profile.preferred_countries,
                "preferred_work_arrangements": profile.preferred_work_arrangements,
            },
            "funding_requirements": {
                "funding_requirement": profile.funding_requirement,
                "preferred_currency": profile.preferred_currency,
            },
            "research_experience_level": profile.research_experience_level,
            "readiness_score": (profile.readiness_report or {}).get("overall_score"),
        }

    def update_privacy_settings(self, user_id: int, settings: dict[str, Any]) -> UserProfile | None:
        profile = self.session.get(UserProfile, user_id)
        if profile is None:
            return None
        merged = {**(profile.privacy_settings or {}), **settings}
        profile.privacy_settings = merged
        if not merged.get("store_cv_raw_text", True):
            docs = self.session.scalars(
                select(UserDocument).where(UserDocument.user_profile_id == user_id)
            ).all()
            for d in docs:
                d.raw_text = ""
        self.session.flush()
        return profile

    def export_user_data(self, user_id: int) -> dict[str, Any] | None:
        summary = self.generate_profile_summary(user_id)
        if summary is None:
            return None
        docs = list(
            self.session.scalars(
                select(UserDocument).where(UserDocument.user_profile_id == user_id)
            ).all()
        )
        summary["documents"] = [
            {
                "id": d.id,
                "filename": d.filename,
                "document_type": d.document_type,
                "extraction_status": d.extraction_status,
                "reviewed_by_user": d.reviewed_by_user,
                "extracted_data": d.extracted_data,
                "uploaded_at": d.uploaded_at.isoformat(),
            }
            for d in docs
        ]
        try:
            summary["matching_readiness_payload"] = self.build_matching_readiness_payload(user_id)
        except PermissionError:
            summary["matching_readiness_payload"] = {
                "status": "disabled_by_privacy_settings",
                "allow_profile_for_matching": False,
            }
        return summary

    def delete_user_account(self, user_id: int) -> bool:
        profile = self.session.get(UserProfile, user_id)
        if profile is None:
            return False
        self.session.delete(profile)
        self.session.flush()
        return True
