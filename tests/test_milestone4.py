"""Comprehensive Milestone 4 & Milestones 1-3 Audit Test Suite."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select
from typer.testing import CliRunner

from src.api.main import create_app
from src.config import load_config
from src.database.connection import DatabaseManager
from src.database.models import (
    ClaimStatus,
    ConfidenceLevel,
    EvidenceRecord,
    FundingCategory,
    Institution,
    Laboratory,
    Opportunity,
    OpportunityMatch,
    Professor,
    SupervisorMatch,
    VerificationStatus,
    WorkArrangement,
)
from src.database.repository import Repository
from src.extraction.funding_extractor import extract_funding
from src.main import app as cli_app
from src.matching import (
    ELIGIBLE,
    INELIGIBLE,
    INSUFFICIENT_INFORMATION,
    MatchFilters,
    MatchingEngine,
    analyze_eligibility,
)
from src.profiles.service import OnboardingRequest, UserProfileService


def _setup_env(tmp_path: Path):
    cfg = load_config()
    db_url = f"sqlite:///{(tmp_path / 'm4_test.db').as_posix()}"
    manager = DatabaseManager(db_url)
    manager.create_tables()
    return cfg, manager, db_url


def test_audit_fixes_funding_negation_and_yearly_and_privacy_export(tmp_path: Path) -> None:
    """Verify Milestone 1-3 audit fixes: unpaid negation, yearly stipend, and privacy export."""
    unpaid = extract_funding("This is an unpaid research internship without stipend.")
    assert unpaid.funding_category == FundingCategory.F

    yearly = extract_funding("Annual stipend of USD 30,000/year with housing covered.")
    assert yearly.funding_category == FundingCategory.B
    assert yearly.monthly_stipend == 2500.0
    assert yearly.currency == "USD"

    cfg, manager, _ = _setup_env(tmp_path)
    with manager.session_scope() as session:
        svc = UserProfileService(session, cfg)
        user = svc.register_and_onboard(
            OnboardingRequest(
                full_name="Privacy Tester",
                educational_level="Undergraduate",
                disciplines_of_interest=["Robotics"],
                privacy_settings={
                    "store_cv_raw_text": False,
                    "allow_public_enrichment": False,
                    "allow_profile_for_matching": False,
                },
            )
        )
        exported = svc.export_user_data(user.id)
        assert exported is not None
        assert exported["matching_readiness_payload"]["status"] == "disabled_by_privacy_settings"


def test_eligibility_disqualification_missing_info_and_separation(tmp_path: Path) -> None:
    """Verify mandatory disqualifications, undergraduate substring fix, missing info, and score separation."""
    cfg, manager, _ = _setup_env(tmp_path)
    ref_date = date(2026, 6, 1)

    with manager.session_scope() as session:
        svc = UserProfileService(session, cfg)
        ug_user = svc.register_and_onboard(
            OnboardingRequest(
                full_name="Amina Patel",
                nationality="India",
                country_of_residence="India",
                educational_level="Undergraduate",
                gpa="3.3/4.0",
                disciplines_of_interest=["Robotics"],
                research_topics=["autonomous navigation", "SLAM"],
                programming_languages=["Python", "C++"],
                simulation_tools=["ROS2"],
            )
        )

        # 1. Undergraduate-only opportunity should NOT falsely disqualify an undergraduate
        ug_only_opp = Opportunity(
            title="UG Robotics Summer Fellowship",
            discipline="Robotics",
            research_areas=["autonomous navigation", "SLAM"],
            country="Switzerland",
            region="Europe",
            work_arrangement=WorkArrangement.ON_SITE,
            undergraduate_eligible=True,
            graduate_eligible=False,
            open_to_international=True,
            application_deadline="2026-12-31",
            funding_category=FundingCategory.A,
            official_url="https://example.org/ug-robotics",
            required_skills=["Python", "ROS2"],
        )
        res_ug = analyze_eligibility(ug_user, ug_only_opp, reference_date=ref_date)
        assert res_ug.status == ELIGIBLE

        # 2. Expired opportunity -> INELIGIBLE + is_expired=True
        expired_opp = Opportunity(
            title="Expired Robotics Lab",
            discipline="Robotics",
            application_deadline="2025-12-01",
            undergraduate_eligible=True,
            open_to_international=True,
        )
        res_exp = analyze_eligibility(ug_user, expired_opp, reference_date=ref_date)
        assert res_exp.status == INELIGIBLE
        assert res_exp.is_expired is True

        # 3. GPA below requirement + nationality restriction -> INELIGIBLE
        strict_opp = Opportunity(
            title="Strict Domestic Fellowship",
            discipline="Robotics",
            undergraduate_eligible=True,
            eligible_nationalities=["United States"],
            academic_requirements="Minimum GPA 3.7/4.0. Prior research experience required.",
            application_deadline="2026-11-01",
        )
        res_strict = analyze_eligibility(ug_user, strict_opp, reference_date=ref_date)
        assert res_strict.status == INELIGIBLE
        assert len(res_strict.disqualifying_reasons) >= 2

        # 4. Missing information -> never assumed eligible, lower confidence
        sparse_opp = Opportunity(
            title="Sparse Info Opportunity",
            discipline="Robotics",
        )
        res_sparse = analyze_eligibility(ug_user, sparse_opp, reference_date=ref_date)
        assert res_sparse.status == INSUFFICIENT_INFORMATION
        assert res_sparse.confidence < 0.6

        # Compatibility score remains separate from eligibility disqualification
        session.add_all([ug_only_opp, expired_opp, strict_opp, sparse_opp])
        session.flush()
        engine = MatchingEngine(session, cfg)
        eval_strict = engine.evaluate_opportunity(ug_user, strict_opp, reference_date=ref_date)
        assert eval_strict["eligibility"]["status"] == INELIGIBLE
        assert eval_strict["scores"]["overall_score"] > 0.0


def test_multi_discipline_multi_profile_matching_and_custom_weights(tmp_path: Path) -> None:
    """Test 3+ disciplines, multiple user profiles, funding/geo matching, and custom weights."""
    cfg, manager, _ = _setup_env(tmp_path)

    with manager.session_scope() as session:
        repo = Repository(session)
        svc = UserProfileService(session, cfg)

        # Discipline 1: Biotechnology user needing fully funded
        bio_user = svc.register_and_onboard(
            OnboardingRequest(
                full_name="Carlos Mendez",
                nationality="Brazil",
                country_of_residence="Brazil",
                educational_level="Undergraduate",
                disciplines_of_interest=["Biotechnology"],
                research_topics=["CRISPR gene editing", "molecular cloning"],
                lab_experience=["PCR", "CRISPR"],
                preferred_regions=["Europe"],
                preferred_work_arrangements=["on_site"],
                funding_requirement="fully_funded",
            )
        )

        # Discipline 2: Economics user open to remote/paid
        econ_user = svc.register_and_onboard(
            OnboardingRequest(
                full_name="Lina Zhou",
                nationality="China",
                country_of_residence="Singapore",
                educational_level="Master's",
                disciplines_of_interest=["Economics"],
                research_topics=["development economics", "econometrics"],
                programming_languages=["R", "Python"],
                preferred_work_arrangements=["fully_remote", "hybrid"],
                funding_requirement="paid",
            )
        )

        # Discipline 3: Robotics / CS opportunities
        opp_bio = repo.add_opportunity(
            Opportunity(
                title="Zurich CRISPR Summer Fellowship",
                discipline="Biotechnology",
                research_areas=["CRISPR", "gene editing"],
                country="Switzerland",
                region="Europe",
                work_arrangement=WorkArrangement.ON_SITE,
                undergraduate_eligible=True,
                open_to_international=True,
                funding_category=FundingCategory.A,
                monthly_stipend=2200.0,
                currency="CHF",
                accommodation_covered=True,
                international_flights_covered=True,
                visa_assistance=True,
                required_skills=["CRISPR", "Western Blot"],
                application_deadline="2027-01-15",
                official_url="https://example.org/zurich-crispr",
            )
        )
        opp_econ = repo.add_opportunity(
            Opportunity(
                title="Global Development Policy Remote Fellowship",
                discipline="Economics",
                research_areas=["development economics", "econometrics"],
                country="United Kingdom",
                region="Europe",
                work_arrangement=WorkArrangement.FULLY_REMOTE,
                graduate_eligible=True,
                open_to_international=True,
                funding_category=FundingCategory.D,
                monthly_stipend=1500.0,
                currency="GBP",
                required_skills=["R", "Stata"],
                application_deadline="2027-02-01",
                official_url="https://example.org/dev-econ",
            )
        )
        opp_robotics = repo.add_opportunity(
            Opportunity(
                title="Autonomous Robotics Visiting Intern",
                discipline="Robotics",
                research_areas=["manipulation", "control"],
                country="Germany",
                region="Europe",
                work_arrangement=WorkArrangement.ON_SITE,
                undergraduate_eligible=True,
                open_to_international=True,
                funding_category=FundingCategory.F,
                required_skills=["ROS2", "PyTorch"],
                application_deadline="2027-03-01",
                official_url="https://example.org/robotics",
            )
        )

        engine = MatchingEngine(session, cfg)
        bio_ranked = engine.rank_opportunities(bio_user.id, reference_date=date(2026, 12, 1))
        assert bio_ranked["matches"][0]["opportunity_id"] == opp_bio.id
        # Transferable skill Western Blot <-> CRISPR should be recognized
        bio_gaps = bio_ranked["matches"][0]["skill_gaps"]
        assert any(t["required"] == "Western Blot" for t in bio_gaps["transferable_skills"])

        econ_ranked = engine.rank_opportunities(econ_user.id, reference_date=date(2026, 12, 1))
        assert econ_ranked["matches"][0]["opportunity_id"] == opp_econ.id

        # Custom scoring weights override changes score deterministically
        base_score = bio_ranked["matches"][0]["scores"]["overall_score"]
        bio_user.custom_scoring_weights = {
            "research_interest_alignment": 5,
            "academic_eligibility": 5,
            "technical_skills_match": 5,
            "funding_suitability": 70,
            "geographic_suitability": 5,
            "work_arrangement_suitability": 5,
            "application_feasibility": 5,
        }
        session.flush()
        reweighted = engine.rank_opportunities(bio_user.id, reference_date=date(2026, 12, 1))
        assert reweighted["matches"][0]["scores"]["weights_used"]["funding_suitability"] == 70.0
        assert reweighted["matches"][0]["scores"]["overall_score"] != base_score


def test_supervisor_matching_deduplication_and_conflicting_evidence(tmp_path: Path) -> None:
    """Verify supervisor evidence guard, opportunity deduplication, and conflicting evidence detection."""
    cfg, manager, _ = _setup_env(tmp_path)

    with manager.session_scope() as session:
        repo = Repository(session)
        svc = UserProfileService(session, cfg)
        user = svc.register_and_onboard(
            OnboardingRequest(
                full_name="Mei Lin",
                educational_level="Undergraduate",
                disciplines_of_interest=["Artificial Intelligence"],
                research_topics=["graph neural networks", "drug discovery"],
                programming_languages=["Python", "PyTorch"],
            )
        )

        inst, _ = repo.upsert_institution(
            Institution(name="ETH Zurich", country="Switzerland", region="Europe")
        )
        lab, _ = repo.upsert_laboratory(
            Laboratory(
                institution_id=inst.id,
                name="Graph Learning Lab",
                research_areas=["graph neural networks", "molecular machine learning"],
            )
        )
        prof_verified = repo.add_professor(
            Professor(
                institution_id=inst.id,
                laboratory_id=lab.id,
                full_name="Dr. Elena Vance",
                department="Computer Science",
                research_areas=["graph neural networks", "drug discovery"],
                recent_publications=[{"title": "Scalable Graph Neural Networks for Drug Discovery"}],
                accepting_status="accepting_documented",
                undergrad_supervision_evidence="ETH Robotics & AI Summer Fellowship host.",
            )
        )
        prof_unverified = repo.add_professor(
            Professor(
                institution_id=inst.id,
                full_name="Dr. Marcus Reid",
                department="Computer Science",
                research_areas=["graph neural networks"],
                accepting_status="unknown",
            )
        )

        # Deduplication: secondary report followed by official source overrides funding
        sec_opp, created1 = repo.upsert_opportunity(
            Opportunity(
                title="ETH AI Summer Fellowship",
                discipline="Artificial Intelligence",
                official_url="https://ethz.ch/ai-fellowship/",
                source_type="secondary",
                funding_category=FundingCategory.G,
                professor_id=prof_verified.id,
                institution_id=inst.id,
            )
        )
        off_opp, created2 = repo.upsert_opportunity(
            Opportunity(
                title="ETH AI Summer Fellowship",
                discipline="Artificial Intelligence",
                official_url="https://ethz.ch/ai-fellowship",
                source_type="official",
                funding_category=FundingCategory.A,
                monthly_stipend=2000.0,
                currency="CHF",
                last_verified_at=datetime.now(UTC),
            )
        )
        assert created1 is True
        assert created2 is False
        assert off_opp.id == sec_opp.id
        assert off_opp.funding_category == FundingCategory.A

        # Conflicting evidence records on the same field
        repo.add_evidence(
            EvidenceRecord(
                entity_type="opportunity",
                entity_id=off_opp.id,
                field_name="monthly_stipend",
                platform="reddit",
                source_url="https://reddit.com/r/research/1",
                supporting_text="Heard stipend is 1500 CHF/month.",
                verification_status=VerificationStatus.SELF_REPORTED,
                confidence_level=ConfidenceLevel.LOW,
                claim_status=ClaimStatus.REPORTED.value,
            )
        )
        repo.add_evidence(
            EvidenceRecord(
                entity_type="opportunity",
                entity_id=off_opp.id,
                field_name="monthly_stipend",
                platform="university_sites",
                source_url="https://ethz.ch/ai-fellowship",
                supporting_text="Official stipend is 2000 CHF/month.",
                verification_status=VerificationStatus.DIRECTLY_VERIFIED,
                confidence_level=ConfidenceLevel.HIGH,
                claim_status=ClaimStatus.CONFIRMED.value,
            )
        )

        engine = MatchingEngine(session, cfg)
        sup_res = engine.match_supervisors_and_labs(user.id)
        by_name = {m["name"]: m for m in sup_res["matches"]}
        assert by_name["Dr. Elena Vance"]["accepting_evidence_status"] == "accepting_documented"
        assert by_name["Dr. Marcus Reid"]["accepting_evidence_status"] == "unverified_acceptance"
        assert "No verified evidence" in by_name["Dr. Marcus Reid"]["explanation"]

        eval_res = engine.evaluate_opportunity(user, off_opp)
        assert len(eval_res["opportunity"]["conflicting_evidence"]) == 1
        assert eval_res["opportunity"]["conflicting_evidence"][0]["field_name"] == "monthly_stipend"


def test_milestone4_api_cli_and_user_deletion_cascade(tmp_path: Path, monkeypatch) -> None:
    """End-to-end test of Milestone 4 API endpoints, CLI match command, and cascading deletion."""
    cfg, manager, db_url = _setup_env(tmp_path)
    cfg.settings.rii_env = "test"
    app = create_app(config=cfg, db_manager=manager)
    client = TestClient(app)

    reg = client.post(
        "/auth/register",
        json={
            "email": "samira@example.edu",
            "password": "SamiraStrongPassword1!",
            "full_name": "Samira Khan",
        },
    )
    assert reg.status_code == 201
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    # Onboard user
    resp = client.post(
        "/users/onboard",
        headers=headers,
        json={
            "full_name": "Samira Khan",
            "nationality": "Pakistan",
            "country_of_residence": "Pakistan",
            "educational_level": "Undergraduate",
            "disciplines_of_interest": ["Computer Science"],
            "research_topics": ["distributed systems"],
            "programming_languages": ["Python", "Rust"],
            "preferred_regions": ["Europe"],
            "funding_requirement": "fully_funded",
        },
    )
    assert resp.status_code == 200
    user_id = resp.json()["user_id"]

    # Seed opportunity & professor
    with manager.session_scope() as session:
        repo = Repository(session)
        inst, _ = repo.upsert_institution(
            Institution(name="TU Munich", country="Germany", region="Europe")
        )
        prof = repo.add_professor(
            Professor(
                institution_id=inst.id,
                full_name="Prof. Lukas Weber",
                research_areas=["distributed systems", "consensus"],
                accepting_status="accepting_documented",
            )
        )
        opp = repo.add_opportunity(
            Opportunity(
                institution_id=inst.id,
                professor_id=prof.id,
                title="TUM Distributed Systems Fellowship",
                discipline="Computer Science",
                research_areas=["distributed systems"],
                country="Germany",
                region="Europe",
                work_arrangement=WorkArrangement.ON_SITE,
                undergraduate_eligible=True,
                open_to_international=True,
                funding_category=FundingCategory.A,
                monthly_stipend=1600.0,
                currency="EUR",
                required_skills=["Rust", "Python"],
                application_deadline="2027-02-15",
                official_url="https://tum.de/ds-fellowship",
            )
        )
        opp_id = opp.id

    # 1. Opportunity intelligence endpoint
    opp_resp = client.get(f"/opportunities/{opp_id}")
    assert opp_resp.status_code == 200
    assert opp_resp.json()["funding_breakdown"]["funding_label"] == "fully_funded"

    # 2. Run matching & ranking
    run_resp = client.post(
        f"/users/{user_id}/matches/run",
        headers=headers,
        json={"exclude_ineligible": True},
    )
    assert run_resp.status_code == 200
    assert run_resp.json()["returned"] == 1
    assert run_resp.json()["matches"][0]["rank"] == 1

    # 3. List & single match endpoints
    list_resp = client.get(f"/users/{user_id}/matches", headers=headers)
    assert list_resp.status_code == 200
    assert len(list_resp.json()) == 1

    single_resp = client.get(f"/users/{user_id}/matches/{opp_id}", headers=headers)
    assert single_resp.status_code == 200
    assert single_resp.json()["scores"]["technical_skills"] == 100.0

    # 4. Custom scoring weights endpoint
    w_resp = client.patch(
        f"/users/{user_id}/scoring-weights",
        headers=headers,
        json={"weights": {"research_interest_alignment": 50, "funding_suitability": 50}},
    )
    assert w_resp.status_code == 200
    assert w_resp.json()["normalized_weights"]["research_interest_alignment"] == 31.25
    assert round(sum(w_resp.json()["normalized_weights"].values()), 1) == 100.0

    # 5. Supervisor matching endpoints
    sup_run = client.post(f"/users/{user_id}/supervisor-matches/run", headers=headers)
    assert sup_run.status_code == 200
    assert sup_run.json()["matches"][0]["name"] == "Prof. Lukas Weber"
    sup_list = client.get(f"/users/{user_id}/supervisor-matches", headers=headers)
    assert sup_list.status_code == 200
    assert len(sup_list.json()) == 1

    # 6. CLI `match` command
    monkeypatch.setenv("RII_DATABASE_URL", db_url)
    runner = CliRunner()
    cli_res = runner.invoke(cli_app, ["match", "--user-id", str(user_id), "--include-supervisors"])
    assert cli_res.exit_code == 0
    assert "TUM Distributed Systems Fellowship" in cli_res.stdout
    assert "Prof. Lukas Weber" in cli_res.stdout

    # 7. Privacy block on matching
    client.patch(
        f"/users/{user_id}/privacy",
        headers=headers,
        json={"allow_profile_for_matching": False},
    )
    blocked = client.post(f"/users/{user_id}/matches/run", headers=headers)
    assert blocked.status_code == 403

    # 8. User deletion cascades OpportunityMatch & SupervisorMatch
    del_resp = client.delete(f"/users/{user_id}", headers=headers)
    assert del_resp.status_code == 200
    with manager.session_scope() as session:
        assert session.scalars(select(OpportunityMatch)).all() == []
        assert session.scalars(select(SupervisorMatch)).all() == []
