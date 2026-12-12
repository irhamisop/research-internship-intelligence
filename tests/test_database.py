"""Tests for SQLAlchemy models, provenance, filtering, and deletion."""

from __future__ import annotations

from src.database.connection import get_database_manager
from src.database.models import (
    Application,
    ApplicationStatus,
    CandidateProfile,
    ConfidenceLevel,
    EvidenceRecord,
    FundingCategory,
    Institution,
    Laboratory,
    Opportunity,
    OutreachDraft,
    Professor,
    ResearchExperience,
    ResearchJourney,
    UserProfile,
    VerificationStatus,
    WorkArrangement,
)
from src.database.repository import Repository


def test_candidate_provenance_and_cascading_deletion() -> None:
    db = get_database_manager("sqlite:///:memory:")
    db.create_tables()

    with db.session_scope() as session:
        repo = Repository(session)
        candidate = repo.add_candidate(
            CandidateProfile(
                full_name="Candidate Example",
                current_institution="Example Technical University",
                degree="B.Sc. Applied Physics",
                academic_level="undergraduate",
                country="Germany",
                primary_pathway="direct_professor_outreach",
            )
        )
        exp = repo.add_experience(
            ResearchExperience(
                candidate_id=candidate.id,
                institution="Example National Laboratory",
                discipline="physics",
                internship_title="Visiting Undergraduate Researcher",
                year=2025,
                obtained_via="cold_email",
            )
        )
        journey = repo.add_journey(
            ResearchJourney(
                candidate_id=candidate.id,
                title="Direct Lab Outreach Journey",
                target_institution="Example National Laboratory",
                discipline="physics",
                prior_research_experience=True,
                contacted_professors_directly=True,
                summary="Reached out with prior instrumentation project.",
                confidence_level=ConfidenceLevel.HIGH,
            )
        )
        repo.add_evidence(
            EvidenceRecord(
                entity_type="candidate",
                entity_id=candidate.id,
                field_name="current_institution",
                source_url="https://example.edu/people/candidate",
                platform="university_sites",
                supporting_text="Example Technical University undergraduate spotlight.",
                confidence_level=ConfidenceLevel.HIGH,
                verification_status=VerificationStatus.DIRECTLY_VERIFIED,
            )
        )
        repo.add_evidence(
            EvidenceRecord(
                entity_type="experience",
                entity_id=exp.id,
                field_name="internship_title",
                source_url="https://example.org/lab/interns",
                platform="lab_sites",
                supporting_text="Visiting Undergraduate Researcher (2025).",
                confidence_level=ConfidenceLevel.HIGH,
                verification_status=VerificationStatus.DIRECTLY_VERIFIED,
            )
        )
        repo.add_evidence(
            EvidenceRecord(
                entity_type="journey",
                entity_id=journey.id,
                field_name="summary",
                source_url="https://example.org/blog/journey",
                platform="portfolios",
                supporting_text="Sent tailored email referencing lab paper.",
                confidence_level=ConfidenceLevel.MEDIUM,
                verification_status=VerificationStatus.SELF_REPORTED,
            )
        )
        cid = candidate.id

    with db.session_scope() as session:
        repo = Repository(session)
        assert len(repo.get_evidence_for_entity("candidate", cid)) == 1
        assert repo.delete_candidate_profile(cid) is True
        counts = repo.get_counts()
        assert counts["candidates"] == 0
        assert counts["experiences"] == 0
        assert counts["journeys"] == 0
        assert counts["evidence_records"] == 0


def test_opportunity_filtering_and_user_cascade() -> None:
    db = get_database_manager("sqlite:///:memory:")
    db.create_tables()

    with db.session_scope() as session:
        repo = Repository(session)
        inst = repo.add_institution(
            Institution(
                name="Example Research Institute",
                institution_type="national_lab",
                country="Switzerland",
                region="Europe",
            )
        )
        lab = repo.add_laboratory(
            Laboratory(
                institution_id=inst.id,
                name="Autonomous Systems Group",
                research_areas=["robotics", "control"],
            )
        )
        prof = repo.add_professor(
            Professor(
                institution_id=inst.id,
                laboratory_id=lab.id,
                full_name="Prof. Sample Researcher",
                department="Robotics",
                accepting_status="past_evidence",
            )
        )
        repo.add_opportunity(
            Opportunity(
                institution_id=inst.id,
                professor_id=prof.id,
                title="Summer Robotics Fellowship",
                discipline="robotics",
                region="Europe",
                country="Switzerland",
                work_arrangement=WorkArrangement.ON_SITE,
                open_to_international=True,
                funding_category=FundingCategory.A,
                monthly_stipend=2000.0,
                currency="CHF",
                accommodation_covered=True,
                international_flights_covered=True,
                programme_fees_covered=True,
            )
        )
        repo.add_opportunity(
            Opportunity(
                institution_id=inst.id,
                title="Remote Simulation Internship",
                discipline="computer_science",
                region="Worldwide",
                country="Remote",
                work_arrangement=WorkArrangement.FULLY_REMOTE,
                open_to_international=False,
                funding_category=FundingCategory.F,
            )
        )

        user = repo.add_user_profile(
            UserProfile(
                educational_level="undergraduate",
                disciplines_of_interest=["robotics"],
                preferred_currency="EUR",
            )
        )
        repo.add_outreach_draft(
            OutreachDraft(
                user_profile_id=user.id,
                professor_id=prof.id,
                initial_email_subject="Summer research inquiry",
                initial_email_body="Draft body",
                followup_email_body="Follow-up body",
                research_interest_statement="Interest statement",
                short_intro="Short intro",
                portfolio_summary="Portfolio summary",
                approved=False,
            )
        )
        repo.add_application(
            Application(
                user_profile_id=user.id,
                institution_name="Example Research Institute",
                programme_name="Summer Robotics Fellowship",
                status=ApplicationStatus.PREPARING,
            )
        )
        uid = user.id

    with db.session_scope() as session:
        repo = Repository(session)
        intl_funded = repo.list_opportunities(
            region="Europe",
            funding_category=FundingCategory.A,
            international_only=True,
        )
        assert len(intl_funded) == 1
        assert intl_funded[0].title == "Summer Robotics Fellowship"

        remote_only = repo.list_opportunities(work_arrangement=WorkArrangement.FULLY_REMOTE)
        assert len(remote_only) == 1

        assert repo.delete_user_profile(uid) is True
        counts = repo.get_counts()
        assert counts["user_profiles"] == 0
        assert counts["applications"] == 0
