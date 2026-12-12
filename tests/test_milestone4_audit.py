"""Adversarial validation and reliability audit tests for Milestone 4.1."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from src.api.main import create_app
from src.collectors.base import CollectedArtifact
from src.config import load_config
from src.database.connection import DatabaseManager
from src.database.models import (
    FundingCategory,
    Opportunity,
    UserProfile,
    WorkArrangement,
)
from src.database.repository import Repository
from src.discovery.search_engine import DiscoveryEngine, PlatformRunStats
from src.extraction.funding_extractor import extract_funding
from src.matching import (
    ELIGIBILITY_UNCERTAIN,
    ELIGIBLE,
    INELIGIBLE,
    INSUFFICIENT_INFORMATION,
    LIKELY_ELIGIBLE,
    MatchingEngine,
    analyze_eligibility,
)
from src.profiles.service import OnboardingRequest, UserProfileService


def _setup(tmp_path: Path):
    cfg = load_config()
    db_url = f"sqlite:///{(tmp_path / 'audit_m41.db').as_posix()}"
    manager = DatabaseManager(db_url)
    manager.create_tables()
    return cfg, manager


def test_all_five_eligibility_classifications_and_edge_cases(tmp_path: Path) -> None:
    """Adversarial test for all 5 eligibility states, negations, GPA scales, country aliases, and age limits."""
    cfg, manager = _setup(tmp_path)
    ref = date(2026, 6, 1)

    with manager.session_scope() as session:
        svc = UserProfileService(session, cfg)
        user = svc.register_and_onboard(
            OnboardingRequest(
                full_name="Test Student",
                nationality="US",
                country_of_residence="United States",
                educational_level="Undergraduate",
                gpa="8.5/10.0",
                disciplines_of_interest=["Physics"],
                programming_languages=["Python"],
            )
        )

        # 1. ELIGIBLE: country alias US == United States, negated prior research does NOT disqualify
        opp_elig = Opportunity(
            title="US Quantum Lab",
            discipline="Physics",
            country="United States",
            undergraduate_eligible=True,
            eligible_nationalities=["United States"],
            academic_requirements="No prior research experience required.",
            application_deadline="2026-12-01",
            required_skills=["Python"],
        )
        assert analyze_eligibility(user, opp_elig, reference_date=ref).status == ELIGIBLE

        # 2. LIKELY_ELIGIBLE: mostly satisfied, 1 missing field (deadline)
        opp_likely = Opportunity(
            title="US Photonics Lab",
            discipline="Physics",
            country="United States",
            undergraduate_eligible=True,
            open_to_international=True,
            required_skills=["Python"],
        )
        assert analyze_eligibility(user, opp_likely, reference_date=ref).status == LIKELY_ELIGIBLE

        # 3. ELIGIBILITY_UNCERTAIN: GPA scale mismatch (8.5/10 vs 3.5/4.0) + age_restriction
        opp_uncertain = Opportunity(
            title="German Physics Programme",
            discipline="Physics",
            country="Germany",
            undergraduate_eligible=True,
            open_to_international=True,
            academic_requirements="Minimum GPA 3.5/4.0",
            age_restriction="Under 26",
            application_deadline="2026-12-01",
        )
        res_unc = analyze_eligibility(user, opp_uncertain, reference_date=ref)
        assert res_unc.status == ELIGIBILITY_UNCERTAIN
        assert any("scale conversion" in u.lower() for u in res_unc.uncertain_factors)
        assert any("age restriction" in u.lower() for u in res_unc.uncertain_factors)

        # 4. INELIGIBLE: expired deadline
        opp_inelig = Opportunity(
            title="Closed Lab",
            discipline="Physics",
            undergraduate_eligible=True,
            application_deadline="2026-01-01",
        )
        assert analyze_eligibility(user, opp_inelig, reference_date=ref).status == INELIGIBLE

        # 5. INSUFFICIENT_INFORMATION: only deadline present, 3+ missing fields
        opp_insuff = Opportunity(
            title="Sparse Lab",
            discipline="Physics",
            application_deadline="2026-12-01",
        )
        assert analyze_eligibility(user, opp_insuff, reference_date=ref).status == INSUFFICIENT_INFORMATION


def test_adversarial_funding_negations_frequency_and_unknown(tmp_path: Path) -> None:
    """Verify negative stipends, negative benefits, insurance, original frequency, and unknown flags."""
    # Negative stipend + travel grant -> Category E (NOT Paid D!) and no fake monthly stipend
    f1 = extract_funding("Unpaid internship; no stipend, $1000 travel allowance.")
    assert f1.funding_category == FundingCategory.E
    assert f1.monthly_stipend is None
    assert f1.international_flights_covered is True

    # Negative benefits must NOT become True
    f2 = extract_funding(
        "Accommodation is not provided. Airfare not covered. No visa sponsorship. Health insurance provided."
    )
    assert f2.accommodation_covered is None
    assert f2.international_flights_covered is None
    assert f2.visa_assistance is None
    assert f2.insurance_covered is True
    assert f2.funding_category == FundingCategory.E

    # Original frequency & monthly assumption disclosed
    f3 = extract_funding("Stipend of EUR 24,000/year with housing covered.")
    assert f3.currency == "EUR"
    assert f3.original_amount == 24000.0
    assert f3.original_frequency == "year"
    assert f3.monthly_stipend == 2000.0
    assert f3.stipend_assumption and "annual" in f3.stipend_assumption.lower()

    # Unknown funding (Category G) must never report is_funding_confirmed=True
    cfg, manager = _setup(tmp_path)
    with manager.session_scope() as session:
        opp_g = Opportunity(title="Unknown Funding Lab", discipline="Physics", funding_category=FundingCategory.G)
        session.add(opp_g)
        session.flush()
        from src.matching.engine import build_opportunity_intelligence

        intel = build_opportunity_intelligence(session, opp_g)
        assert intel["funding_breakdown"]["is_funding_confirmed"] is False


def test_discovery_to_matching_professor_link_and_malformed_records(tmp_path: Path) -> None:
    """Trace DiscoveryEngine -> DB -> MatchingEngine and verify malformed/sparse records don't crash."""
    cfg, manager = _setup(tmp_path)
    engine_disc = DiscoveryEngine(cfg, manager)

    artifact = CollectedArtifact(
        platform="lab_sites",
        source_url="https://example.edu/robotics-lab",
        title="Autonomous Systems Lab Summer Internship",
        discipline="Robotics",
        supporting_text=(
            "Hosted at Autonomous Systems Lab supervised by Prof. Alice Mercer. "
            "Undergraduate students receive a stipend of USD 2,000/month and housing covered. "
            "Application deadline: 2027-03-01. Required skills: Python, ROS2."
        ),
        retrieved_at=datetime.now(UTC),
        verification_status="directly_verified",
        confidence_level="high",
        raw_data={
            "seed_metadata": {
                "title": "Autonomous Systems Lab Summer Internship",
                "country": "United States",
                "region": "North America",
            },
            "text_excerpt": (
                "Hosted at Autonomous Systems Lab supervised by Prof. Alice Mercer. "
                "Undergraduate students receive a stipend of USD 2,000/month and housing covered. "
                "Application deadline: 2027-03-01. Required skills: Python, ROS2."
            ),
        },
    )

    with manager.session_scope() as session:
        repo = Repository(session)
        stats = PlatformRunStats(platform="lab_sites")
        engine_disc._persist_artifact(repo, artifact, stats)

        opps = repo.list_opportunities()
        assert len(opps) == 1
        assert opps[0].professor_id is not None
        assert opps[0].application_deadline == "2027-03-01"
        assert opps[0].undergraduate_eligible is True

        # Also add a malformed/minimal opportunity with None fields
        malformed = repo.add_opportunity(
            Opportunity(
                title="Minimal Record",
                discipline="",
                work_arrangement=WorkArrangement.UNKNOWN,
                funding_category=FundingCategory.G,
                required_skills=[],
            )
        )
        user = UserProfile(
            educational_level="Undergraduate",
            disciplines_of_interest=["Robotics"],
            privacy_settings={"allow_profile_for_matching": True},
            is_active=True,
        )
        session.add(user)
        session.flush()

        m_engine = MatchingEngine(session, cfg)
        ranked = m_engine.rank_opportunities(user.id, reference_date=date(2026, 12, 1))
        assert ranked["total_evaluated"] == 2
        assert ranked["matches"][0]["opportunity_id"] == opps[0].id
        assert malformed.id in [m["opportunity_id"] for m in ranked["matches"]]


def test_api_authorization_inactive_user_and_validation(tmp_path: Path) -> None:
    """Verify inactive user blocks, invalid query/body validation, and privacy controls."""
    cfg, manager = _setup(tmp_path)
    cfg.settings.rii_env = "test"
    app = create_app(config=cfg, db_manager=manager)
    client = TestClient(app)

    reg = client.post(
        "/auth/register",
        json={
            "email": "inactive@example.edu",
            "password": "StrongPassword123!",
            "full_name": "Inactive Test",
        },
    )
    assert reg.status_code == 201
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    resp = client.post(
        "/users/onboard",
        headers=headers,
        json={"full_name": "Inactive Test", "educational_level": "Undergraduate"},
    )
    assert resp.status_code == 200
    user_id = resp.json()["user_id"]

    # Invalid eligibility_status filter -> 400
    bad_filter = client.get(
        f"/users/{user_id}/matches?eligibility_status=made_up_status",
        headers=headers,
    )
    assert bad_filter.status_code == 400

    # Invalid/zero-sum/bool weights -> 400
    bad_weights = client.patch(
        f"/users/{user_id}/scoring-weights",
        headers=headers,
        json={"weights": {"research_interest_alignment": 0}},
    )
    assert bad_weights.status_code == 400

    # Mark user inactive -> all matching endpoints return 403
    with manager.session_scope() as session:
        u = session.get(UserProfile, user_id)
        assert u is not None
        u.is_active = False
        session.flush()

    assert client.post(f"/users/{user_id}/matches/run", headers=headers).status_code == 403
    assert client.get(f"/users/{user_id}/matches", headers=headers).status_code == 403
    assert client.post(f"/users/{user_id}/supervisor-matches/run", headers=headers).status_code == 403
    assert client.get(f"/users/{user_id}/supervisor-matches", headers=headers).status_code == 403
    assert client.patch(
        f"/users/{user_id}/scoring-weights",
        headers=headers,
        json={"weights": {"research_interest_alignment": 50}},
    ).status_code == 403
