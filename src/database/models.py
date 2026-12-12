"""SQLAlchemy 2.0 ORM models covering Phases 1 through 9."""

from __future__ import annotations

import enum
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


class ConfidenceLevel(str, enum.Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class VerificationStatus(str, enum.Enum):
    DIRECTLY_VERIFIED = "directly_verified"
    SELF_REPORTED = "self_reported"
    INFERRED = "inferred"
    UNKNOWN = "unknown"


class CandidateVerificationTier(str, enum.Enum):
    """Milestone 2.5: Clear 7-tier distinction for discovered candidate profiles."""

    CONFIRMED_INTERNSHIP_RECIPIENT = "confirmed_internship_recipient"
    REPORTED_INTERNSHIP_EXPERIENCE = "reported_internship_experience"
    CURRENT_RESEARCH_INTERN = "current_research_intern"
    RESEARCHER_WITH_PUBLICATIONS = "researcher_with_publications"
    STUDENT_WITH_RESEARCH_PROJECTS = "student_with_research_projects"
    INTERNSHIP_APPLICANT = "internship_applicant"
    GENERAL_ACADEMIC_PROFILE = "general_academic_profile"


class ClaimStatus(str, enum.Enum):
    """Distinguishes confirmed facts from reported, inferred, and unknown claims."""

    CONFIRMED = "confirmed"
    REPORTED = "reported"
    INFERRED = "inferred"
    UNKNOWN = "unknown"


class WorkArrangement(str, enum.Enum):
    FULLY_REMOTE = "fully_remote"
    HYBRID = "hybrid"
    ON_SITE = "on_site"
    FLEXIBLE = "flexible"
    UNKNOWN = "unknown"


class FundingCategory(str, enum.Enum):
    A = "A"  # Fully Funded
    B = "B"  # Funded Research
    C = "C"  # Partially Funded
    D = "D"  # Paid Internship
    E = "E"  # Unpaid but Supported
    F = "F"  # Unpaid
    G = "G"  # Unknown


class ApplicationStatus(str, enum.Enum):
    DISCOVERED = "discovered"
    RESEARCHING = "researching"
    ELIGIBLE = "eligible"
    PREPARING = "preparing"
    CONTACTED = "contacted"
    APPLIED = "applied"
    INTERVIEWING = "interviewing"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


class EvidenceRecord(Base):
    """Provenance record linking any extracted claim to a verifiable public source."""

    __tablename__ = "evidence_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entity_type: Mapped[str] = mapped_column(String(64), index=True)
    entity_id: Mapped[int] = mapped_column(Integer, index=True)
    field_name: Mapped[str] = mapped_column(String(128), default="general")
    source_url: Mapped[str] = mapped_column(String(1024))
    platform: Mapped[str] = mapped_column(String(64), index=True)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    supporting_text: Mapped[str] = mapped_column(Text)
    confidence_level: Mapped[ConfidenceLevel] = mapped_column(
        Enum(ConfidenceLevel), default=ConfidenceLevel.MEDIUM
    )
    verification_status: Mapped[VerificationStatus] = mapped_column(
        Enum(VerificationStatus), default=VerificationStatus.UNKNOWN
    )
    claim_status: Mapped[str] = mapped_column(String(32), default="unknown")
    confidence_score: Mapped[float] = mapped_column(Float, default=0.5)
    source_timestamp: Mapped[str | None] = mapped_column(String(64), nullable=True)


class CandidateProfile(Base):
    """Phase 1: Discovered candidate who obtained a research internship or fellowship."""

    __tablename__ = "candidate_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    full_name: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    current_institution: Mapped[str | None] = mapped_column(String(255), nullable=True)
    degree: Mapped[str | None] = mapped_column(String(255), nullable=True)
    academic_level: Mapped[str | None] = mapped_column(String(128), nullable=True)
    country: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    profile_links: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    personal_website: Mapped[str | None] = mapped_column(String(1024), nullable=True)

    universities_attended: Mapped[list[str]] = mapped_column(JSON, default=list)
    academic_achievements: Mapped[list[str]] = mapped_column(JSON, default=list)
    published_gpa: Mapped[str | None] = mapped_column(String(64), nullable=True)
    scholarships_fellowships: Mapped[list[str]] = mapped_column(JSON, default=list)

    programming_languages: Mapped[list[str]] = mapped_column(JSON, default=list)
    engineering_tools: Mapped[list[str]] = mapped_column(JSON, default=list)
    lab_techniques: Mapped[list[str]] = mapped_column(JSON, default=list)
    simulation_software: Mapped[list[str]] = mapped_column(JSON, default=list)
    research_methodologies: Mapped[list[str]] = mapped_column(JSON, default=list)
    other_skills: Mapped[list[str]] = mapped_column(JSON, default=list)

    github_repositories: Mapped[list[str]] = mapped_column(JSON, default=list)
    publications: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    projects: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    technical_demos: Mapped[list[str]] = mapped_column(JSON, default=list)

    primary_pathway: Mapped[str] = mapped_column(String(128), default="unknown")
    pathway_details: Mapped[str | None] = mapped_column(Text, nullable=True)
    verification_tier: Mapped[str] = mapped_column(
        String(64), default=CandidateVerificationTier.GENERAL_ACADEMIC_PROFILE.value, index=True
    )
    verification_evidence_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence_score: Mapped[float] = mapped_column(Float, default=0.5)
    claim_status: Mapped[str] = mapped_column(String(32), default="unknown")
    research_interests: Mapped[list[str]] = mapped_column(JSON, default=list)
    disciplines: Mapped[list[str]] = mapped_column(JSON, default=list)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    experiences: Mapped[list["ResearchExperience"]] = relationship(
        back_populates="candidate",
        cascade="all, delete-orphan",
    )
    journeys: Mapped[list["ResearchJourney"]] = relationship(
        back_populates="candidate",
        cascade="all, delete-orphan",
    )


class ResearchExperience(Base):
    """Phase 1: Specific research internship, visiting role, or fellowship held by a candidate."""

    __tablename__ = "research_experiences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    candidate_id: Mapped[int] = mapped_column(
        ForeignKey("candidate_profiles.id", ondelete="CASCADE"), index=True
    )
    institution: Mapped[str] = mapped_column(String(255), index=True)
    lab_or_group: Mapped[str | None] = mapped_column(String(255), nullable=True)
    supervisor_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    research_area: Mapped[str | None] = mapped_column(String(255), nullable=True)
    discipline: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    internship_title: Mapped[str] = mapped_column(String(255))
    duration_text: Mapped[str | None] = mapped_column(String(128), nullable=True)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    contributions: Mapped[list[str]] = mapped_column(JSON, default=list)
    publications: Mapped[list[str]] = mapped_column(JSON, default=list)
    presentations: Mapped[list[str]] = mapped_column(JSON, default=list)
    obtained_via: Mapped[str] = mapped_column(String(128), default="unknown")
    experience_status: Mapped[str] = mapped_column(String(32), default="reported")
    research_topic: Mapped[str | None] = mapped_column(String(255), nullable=True)
    funding_summary: Mapped[str | None] = mapped_column(String(255), nullable=True)
    application_pathway: Mapped[str | None] = mapped_column(String(128), nullable=True)
    selection_process: Mapped[str | None] = mapped_column(Text, nullable=True)
    academic_requirements: Mapped[str | None] = mapped_column(Text, nullable=True)
    technical_skills: Mapped[list[str]] = mapped_column(JSON, default=list)
    project_experience: Mapped[list[str]] = mapped_column(JSON, default=list)
    confidence_score: Mapped[float] = mapped_column(Float, default=0.5)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    candidate: Mapped[CandidateProfile] = relationship(back_populates="experiences")


class ResearchJourney(Base):
    """Phase 1: Evidence-backed timeline and analysis of how a candidate secured a placement."""

    __tablename__ = "research_journeys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    candidate_id: Mapped[int] = mapped_column(
        ForeignKey("candidate_profiles.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(255))
    target_institution: Mapped[str | None] = mapped_column(String(255), nullable=True)
    target_programme: Mapped[str | None] = mapped_column(String(255), nullable=True)
    discipline: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)

    prior_research_experience: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    had_publications: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    had_github_projects: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    contacted_professors_directly: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    participated_in_programmes: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    key_differentiators: Mapped[list[str]] = mapped_column(JSON, default=list)
    timeline_events: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    summary: Mapped[str] = mapped_column(Text)
    confidence_level: Mapped[ConfidenceLevel] = mapped_column(
        Enum(ConfidenceLevel), default=ConfidenceLevel.MEDIUM
    )
    duration_text: Mapped[str | None] = mapped_column(String(128), nullable=True)
    laboratory_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    supervisor_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    research_topic: Mapped[str | None] = mapped_column(String(255), nullable=True)
    application_pathway: Mapped[str | None] = mapped_column(String(128), nullable=True)
    selection_process: Mapped[str | None] = mapped_column(Text, nullable=True)
    academic_requirements: Mapped[str | None] = mapped_column(Text, nullable=True)
    required_skills: Mapped[list[str]] = mapped_column(JSON, default=list)
    claim_status: Mapped[str] = mapped_column(String(32), default="unknown")
    confidence_score: Mapped[float] = mapped_column(Float, default=0.5)
    application_instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_type: Mapped[str] = mapped_column(String(32), default="official")
    first_discovered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=utcnow
    )
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_expired: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    candidate: Mapped[CandidateProfile] = relationship(back_populates="journeys")


class Institution(Base):
    """Phase 5: University, laboratory, research institute, or R&D organization."""

    __tablename__ = "institutions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    institution_type: Mapped[str] = mapped_column(String(64), default="university")
    country: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    region: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    city: Mapped[str | None] = mapped_column(String(128), nullable=True)
    specialisations: Mapped[list[str]] = mapped_column(JSON, default=list)
    departments: Mapped[list[str]] = mapped_column(JSON, default=list)
    official_website: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    laboratories: Mapped[list["Laboratory"]] = relationship(
        back_populates="institution",
        cascade="all, delete-orphan",
    )
    professors: Mapped[list["Professor"]] = relationship(back_populates="institution")
    opportunities: Mapped[list["Opportunity"]] = relationship(back_populates="institution")


class Laboratory(Base):
    """Phase 5: Specific research laboratory or group within an institution."""

    __tablename__ = "laboratories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(255), index=True)
    research_group: Mapped[str | None] = mapped_column(String(255), nullable=True)
    research_areas: Mapped[list[str]] = mapped_column(JSON, default=list)
    website: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    accepts_undergraduates_evidence: Mapped[str | None] = mapped_column(Text, nullable=True)

    institution: Mapped[Institution] = relationship(back_populates="laboratories")
    professors: Mapped[list["Professor"]] = relationship(back_populates="laboratory")
    opportunities: Mapped[list["Opportunity"]] = relationship(back_populates="laboratory")


class Professor(Base):
    """Phase 5 & 7: Professor or PI discovered from public academic/lab sources."""

    __tablename__ = "professors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    institution_id: Mapped[int | None] = mapped_column(
        ForeignKey("institutions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    laboratory_id: Mapped[int | None] = mapped_column(
        ForeignKey("laboratories.id", ondelete="SET NULL"), nullable=True, index=True
    )
    full_name: Mapped[str] = mapped_column(String(255), index=True)
    department: Mapped[str | None] = mapped_column(String(255), nullable=True)
    research_areas: Mapped[list[str]] = mapped_column(JSON, default=list)
    recent_publications: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    current_projects: Mapped[list[str]] = mapped_column(JSON, default=list)
    lab_website: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    official_contact_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    undergrad_supervision_evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    international_student_evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    accepting_status: Mapped[str] = mapped_column(String(64), default="unknown")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    institution: Mapped[Institution | None] = relationship(back_populates="professors")
    laboratory: Mapped[Laboratory | None] = relationship(back_populates="professors")
    opportunities: Mapped[list["Opportunity"]] = relationship(back_populates="professor")


class Opportunity(Base):
    """Phases 3, 4, 5, 6: Research internship, programme, or visiting position."""

    __tablename__ = "opportunities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    institution_id: Mapped[int | None] = mapped_column(
        ForeignKey("institutions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    laboratory_id: Mapped[int | None] = mapped_column(
        ForeignKey("laboratories.id", ondelete="SET NULL"), nullable=True, index=True
    )
    professor_id: Mapped[int | None] = mapped_column(
        ForeignKey("professors.id", ondelete="SET NULL"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(255), index=True)
    programme_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    discipline: Mapped[str] = mapped_column(String(128), index=True)
    disciplines: Mapped[list[str]] = mapped_column(JSON, default=list)
    research_areas: Mapped[list[str]] = mapped_column(JSON, default=list)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    official_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    source_urls: Mapped[list[str]] = mapped_column(JSON, default=list)
    application_deadline: Mapped[str | None] = mapped_column(String(128), nullable=True)
    required_documents: Mapped[list[str]] = mapped_column(JSON, default=list)

    # Phase 3: Geography, work arrangement, international eligibility
    region: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    country: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    city: Mapped[str | None] = mapped_column(String(128), nullable=True)
    work_arrangement: Mapped[WorkArrangement] = mapped_column(
        Enum(WorkArrangement), default=WorkArrangement.UNKNOWN
    )
    eligible_nationalities: Mapped[list[str]] = mapped_column(JSON, default=list)
    open_to_international: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    university_restrictions: Mapped[str | None] = mapped_column(Text, nullable=True)
    undergraduate_eligible: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    graduate_eligible: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    age_restriction: Mapped[str | None] = mapped_column(String(128), nullable=True)
    visa_requirements: Mapped[str | None] = mapped_column(Text, nullable=True)
    work_authorisation: Mapped[str | None] = mapped_column(Text, nullable=True)
    relocation_required: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    travel_required: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    # Phase 4: Financial intelligence
    funding_category: Mapped[FundingCategory] = mapped_column(
        Enum(FundingCategory), default=FundingCategory.G, index=True
    )
    monthly_stipend: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_compensation: Mapped[float | None] = mapped_column(Float, nullable=True)
    currency: Mapped[str | None] = mapped_column(String(16), nullable=True)
    accommodation_covered: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    meals_covered: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    international_flights_covered: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    local_transport_covered: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    visa_assistance: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    insurance_covered: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    programme_fees_covered: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    relocation_allowance: Mapped[float | None] = mapped_column(Float, nullable=True)
    estimated_out_of_pocket: Mapped[float | None] = mapped_column(Float, nullable=True)
    other_benefits: Mapped[list[str]] = mapped_column(JSON, default=list)

    confidence_level: Mapped[ConfidenceLevel] = mapped_column(
        Enum(ConfidenceLevel), default=ConfidenceLevel.MEDIUM
    )
    duration_text: Mapped[str | None] = mapped_column(String(128), nullable=True)
    laboratory_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    supervisor_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    research_topic: Mapped[str | None] = mapped_column(String(255), nullable=True)
    application_pathway: Mapped[str | None] = mapped_column(String(128), nullable=True)
    selection_process: Mapped[str | None] = mapped_column(Text, nullable=True)
    academic_requirements: Mapped[str | None] = mapped_column(Text, nullable=True)
    required_skills: Mapped[list[str]] = mapped_column(JSON, default=list)
    claim_status: Mapped[str] = mapped_column(String(32), default="unknown")
    confidence_score: Mapped[float] = mapped_column(Float, default=0.5)
    application_instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_type: Mapped[str] = mapped_column(String(32), default="official")
    first_discovered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=utcnow
    )
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_expired: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    institution: Mapped[Institution | None] = relationship(back_populates="opportunities")
    laboratory: Mapped[Laboratory | None] = relationship(back_populates="opportunities")
    professor: Mapped[Professor | None] = relationship(back_populates="opportunities")


class UserProfile(Base):
    """Phase 2: Interactive user profile (never hardcoded for any single person)."""

    __tablename__ = "user_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    educational_level: Mapped[str] = mapped_column(String(128))
    institution: Mapped[str | None] = mapped_column(String(255), nullable=True)
    degree: Mapped[str | None] = mapped_column(String(255), nullable=True)
    current_year: Mapped[str | None] = mapped_column(String(64), nullable=True)
    gpa: Mapped[str | None] = mapped_column(String(64), nullable=True)
    study_country: Mapped[str | None] = mapped_column(String(128), nullable=True)

    disciplines_of_interest: Mapped[list[str]] = mapped_column(JSON, default=list)
    research_topics: Mapped[list[str]] = mapped_column(JSON, default=list)
    research_style: Mapped[str] = mapped_column(String(64), default="mixed")

    has_prior_research: Mapped[bool] = mapped_column(Boolean, default=False)
    worked_with_labs: Mapped[bool] = mapped_column(Boolean, default=False)
    has_publications: Mapped[bool] = mapped_column(Boolean, default=False)
    completed_projects: Mapped[list[str]] = mapped_column(JSON, default=list)
    github_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    portfolio_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)

    programming_languages: Mapped[list[str]] = mapped_column(JSON, default=list)
    engineering_software: Mapped[list[str]] = mapped_column(JSON, default=list)
    simulation_tools: Mapped[list[str]] = mapped_column(JSON, default=list)
    lab_experience: Mapped[list[str]] = mapped_column(JSON, default=list)
    data_analysis_skills: Mapped[list[str]] = mapped_column(JSON, default=list)
    research_methodologies: Mapped[list[str]] = mapped_column(JSON, default=list)
    other_capabilities: Mapped[list[str]] = mapped_column(JSON, default=list)

    career_target: Mapped[str] = mapped_column(String(64), default="both")
    target_opportunity_types: Mapped[list[str]] = mapped_column(JSON, default=list)
    preferred_regions: Mapped[list[str]] = mapped_column(JSON, default=list)
    preferred_work_arrangements: Mapped[list[str]] = mapped_column(JSON, default=list)
    preferred_currency: Mapped[str] = mapped_column(String(16), default="USD")
    custom_scoring_weights: Mapped[dict[str, int] | None] = mapped_column(JSON, nullable=True)

    # Milestone 3: Structured Onboarding, Academic/Research Profile & Privacy Controls
    full_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    role: Mapped[str] = mapped_column(String(32), default="student", server_default="student")
    token_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    country_of_residence: Mapped[str | None] = mapped_column(String(128), nullable=True)
    nationality: Mapped[str | None] = mapped_column(String(128), nullable=True)
    expected_graduation_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    major_specialisation: Mapped[str | None] = mapped_column(String(255), nullable=True)
    relevant_coursework: Mapped[list[str]] = mapped_column(JSON, default=list)
    academic_achievements: Mapped[list[str]] = mapped_column(JSON, default=list)
    scholarships_awards: Mapped[list[str]] = mapped_column(JSON, default=list)
    previous_research_experience: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    publications: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    research_projects: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    research_experience_level: Mapped[str] = mapped_column(String(64), default="none")

    linkedin_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    google_scholar_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    researchgate_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    publication_links: Mapped[list[str]] = mapped_column(JSON, default=list)

    # Phase 4: Matching-readiness standardized fields
    standardized_skills: Mapped[list[str]] = mapped_column(JSON, default=list)
    discipline_keys: Mapped[list[str]] = mapped_column(JSON, default=list)
    eligibility_profile: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    funding_requirement: Mapped[str] = mapped_column(String(64), default="any")
    preferred_countries: Mapped[list[str]] = mapped_column(JSON, default=list)

    # Attribution, Readiness & Privacy
    source_attribution: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    profile_completion_pct: Mapped[float] = mapped_column(Float, default=0.0)
    readiness_report: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    privacy_settings: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    outreach_drafts: Mapped[list["OutreachDraft"]] = relationship(
        back_populates="user_profile",
        cascade="all, delete-orphan",
    )
    applications: Mapped[list["Application"]] = relationship(
        back_populates="user_profile",
        cascade="all, delete-orphan",
    )
    documents: Mapped[list["UserDocument"]] = relationship(
        back_populates="user_profile",
        cascade="all, delete-orphan",
    )
    external_profiles: Mapped[list["UserExternalProfile"]] = relationship(
        back_populates="user_profile",
        cascade="all, delete-orphan",
    )
    opportunity_matches: Mapped[list["OpportunityMatch"]] = relationship(
        back_populates="user_profile",
        cascade="all, delete-orphan",
    )
    supervisor_matches: Mapped[list["SupervisorMatch"]] = relationship(
        back_populates="user_profile",
        cascade="all, delete-orphan",
    )


class UserDocument(Base):
    """Milestone 3: Uploaded CV or academic document with parsed extraction and user review state."""

    __tablename__ = "user_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_profile_id: Mapped[int] = mapped_column(
        ForeignKey("user_profiles.id", ondelete="CASCADE"), index=True
    )
    filename: Mapped[str] = mapped_column(String(255))
    document_type: Mapped[str] = mapped_column(String(64), default="cv")
    mime_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    raw_text: Mapped[str] = mapped_column(Text, default="")
    extracted_data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    extraction_status: Mapped[str] = mapped_column(String(32), default="parsed")
    reviewed_by_user: Mapped[bool] = mapped_column(Boolean, default=False)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    user_profile: Mapped[UserProfile] = relationship(back_populates="documents")


class UserExternalProfile(Base):
    """Milestone 3: Connected public academic/professional profile with evidence verification."""

    __tablename__ = "user_external_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_profile_id: Mapped[int] = mapped_column(
        ForeignKey("user_profiles.id", ondelete="CASCADE"), index=True
    )
    platform: Mapped[str] = mapped_column(String(64), index=True)
    profile_url: Mapped[str] = mapped_column(String(1024))
    username_or_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    verification_status: Mapped[str] = mapped_column(String(32), default="unverified")
    verification_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    imported_data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    connected: Mapped[bool] = mapped_column(Boolean, default=True)
    last_synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    user_profile: Mapped[UserProfile] = relationship(back_populates="external_profiles")


class SchemaMigration(Base):
    """Tracks applied database schema migrations."""

    __tablename__ = "schema_migrations"

    version: Mapped[str] = mapped_column(String(64), primary_key=True)
    description: Mapped[str] = mapped_column(String(255))
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RevokedToken(Base):
    """Milestone 4.2: Tracks explicitly logged-out/revoked JWT IDs until expiry."""

    __tablename__ = "revoked_tokens"

    jti: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_profile_id: Mapped[int | None] = mapped_column(
        ForeignKey("user_profiles.id", ondelete="CASCADE"), nullable=True, index=True
    )
    revoked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class OpportunityMatch(Base):
    """Milestone 4: Persisted explainable match evaluation between a UserProfile and Opportunity."""

    __tablename__ = "opportunity_matches"
    __table_args__ = (
        UniqueConstraint("user_profile_id", "opportunity_id", name="uq_user_opportunity_match"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_profile_id: Mapped[int] = mapped_column(
        ForeignKey("user_profiles.id", ondelete="CASCADE"), index=True
    )
    opportunity_id: Mapped[int] = mapped_column(
        ForeignKey("opportunities.id", ondelete="CASCADE"), index=True
    )
    eligibility_status: Mapped[str] = mapped_column(String(64), index=True)
    overall_score: Mapped[float] = mapped_column(Float, index=True)
    confidence_score: Mapped[float] = mapped_column(Float, default=0.5)
    match_classification: Mapped[str] = mapped_column(String(64), default="possible_match")
    dimension_scores: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    eligibility_details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    explanation: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    skill_gaps: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    recommendations: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    user_profile: Mapped[UserProfile] = relationship(back_populates="opportunity_matches")


class SupervisorMatch(Base):
    """Milestone 4: Persisted explainable alignment between a UserProfile and a Professor/Lab."""

    __tablename__ = "supervisor_matches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_profile_id: Mapped[int] = mapped_column(
        ForeignKey("user_profiles.id", ondelete="CASCADE"), index=True
    )
    professor_id: Mapped[int | None] = mapped_column(
        ForeignKey("professors.id", ondelete="CASCADE"), nullable=True, index=True
    )
    laboratory_id: Mapped[int | None] = mapped_column(
        ForeignKey("laboratories.id", ondelete="CASCADE"), nullable=True, index=True
    )
    alignment_score: Mapped[float] = mapped_column(Float, index=True)
    confidence_score: Mapped[float] = mapped_column(Float, default=0.5)
    accepting_evidence_status: Mapped[str] = mapped_column(String(64), default="unknown")
    explanation: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    user_profile: Mapped[UserProfile] = relationship(back_populates="supervisor_matches")


class OutreachDraft(Base):
    """Phase 7: Generated personalized professor outreach materials (never auto-sent)."""

    __tablename__ = "outreach_drafts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_profile_id: Mapped[int] = mapped_column(
        ForeignKey("user_profiles.id", ondelete="CASCADE"), index=True
    )
    professor_id: Mapped[int] = mapped_column(
        ForeignKey("professors.id", ondelete="CASCADE"), index=True
    )
    initial_email_subject: Mapped[str] = mapped_column(String(255))
    initial_email_body: Mapped[str] = mapped_column(Text)
    followup_email_body: Mapped[str] = mapped_column(Text)
    research_interest_statement: Mapped[str] = mapped_column(Text)
    short_intro: Mapped[str] = mapped_column(Text)
    portfolio_summary: Mapped[str] = mapped_column(Text)
    referenced_publications: Mapped[list[str]] = mapped_column(JSON, default=list)
    approved: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    user_profile: Mapped[UserProfile] = relationship(back_populates="outreach_drafts")


class Application(Base):
    """Phase 8: Application lifecycle tracker."""

    __tablename__ = "applications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_profile_id: Mapped[int] = mapped_column(
        ForeignKey("user_profiles.id", ondelete="CASCADE"), index=True
    )
    opportunity_id: Mapped[int | None] = mapped_column(
        ForeignKey("opportunities.id", ondelete="SET NULL"), nullable=True
    )
    professor_id: Mapped[int | None] = mapped_column(
        ForeignKey("professors.id", ondelete="SET NULL"), nullable=True
    )
    institution_name: Mapped[str] = mapped_column(String(255))
    programme_name: Mapped[str] = mapped_column(String(255))
    opportunity_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    deadline: Mapped[str | None] = mapped_column(String(128), nullable=True)
    eligibility_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    funding_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    required_documents: Mapped[list[str]] = mapped_column(JSON, default=list)
    status: Mapped[ApplicationStatus] = mapped_column(
        Enum(ApplicationStatus), default=ApplicationStatus.DISCOVERED, index=True
    )
    contact_history: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    interview_dates: Mapped[list[str]] = mapped_column(JSON, default=list)
    follow_up_dates: Mapped[list[str]] = mapped_column(JSON, default=list)
    final_result: Mapped[str | None] = mapped_column(String(128), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    user_profile: Mapped[UserProfile] = relationship(back_populates="applications")


class DiscoveryCheckpoint(Base):
    """Tracks pagination/cursor state per (platform, query_key) for incremental collection."""

    __tablename__ = "discovery_checkpoints"
    __table_args__ = (
        UniqueConstraint("platform", "query_key", name="uq_checkpoint_platform_query"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    platform: Mapped[str] = mapped_column(String(64), index=True)
    query_key: Mapped[str] = mapped_column(String(128), index=True)
    query_text: Mapped[str] = mapped_column(Text)
    next_page: Mapped[int] = mapped_column(Integer, default=1)
    next_cursor: Mapped[str | None] = mapped_column(String(512), nullable=True)
    total_fetched: Mapped[int] = mapped_column(Integer, default=0)
    exhausted: Mapped[bool] = mapped_column(Boolean, default=False)
    last_status: Mapped[str] = mapped_column(String(64), default="pending")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class DiscoveredSourceRecord(Base):
    """Deduplicated registry of raw public source URLs retrieved across runs."""

    __tablename__ = "discovered_source_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    platform: Mapped[str] = mapped_column(String(64), index=True)
    source_url: Mapped[str] = mapped_column(String(1024), unique=True, index=True)
    canonical_key: Mapped[str | None] = mapped_column(String(512), nullable=True, index=True)
    title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
