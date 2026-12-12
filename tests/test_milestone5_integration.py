"""End-to-end Milestone 5.0 and full-product integration tests (API + Frontend + Student Journey)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from src.api.main import create_app
from src.config import AppSettings, load_config
from src.database.connection import DatabaseManager
from src.database.models import FundingCategory, Institution, Laboratory, Opportunity, Professor
from src.database.repository import Repository


def _setup_app(tmp_path: Path):
    db_url = f"sqlite:///{(tmp_path / 'beta_e2e.db').as_posix()}"
    cfg = load_config(
        settings=AppSettings(
            RII_DATABASE_URL=db_url,
            RII_ENV="test",
            RII_JWT_SECRET="beta-e2e-test-secret-key-32-chars!!",
            RII_RATE_LIMIT_ENABLED=False,
        )
    )
    manager = DatabaseManager(db_url)
    manager.create_tables()

    with manager.session_scope() as session:
        repo = Repository(session)
        inst, _ = repo.upsert_institution(Institution(name="ETH Zurich", country="Switzerland", region="Europe"))
        lab, _ = repo.upsert_laboratory(
            Laboratory(
                institution_id=inst.id,
                name="Autonomous Systems Lab",
                research_areas=["Robotics", "SLAM", "Autonomous Drones"],
                website="https://asl.ethz.ch/",
                accepts_undergraduates_evidence="Summer undergraduate research projects.",
            )
        )
        prof, _ = repo.upsert_professor(
            Professor(
                institution_id=inst.id,
                laboratory_id=lab.id,
                full_name="Roland Siegwart",
                research_areas=["Robotics", "Autonomous Systems", "Computer Vision"],
                lab_website="https://asl.ethz.ch/",
                accepting_status="accepting_documented",
            )
        )
        opp_active, _ = repo.upsert_opportunity(
            Opportunity(
                institution_id=inst.id,
                laboratory_id=lab.id,
                professor_id=prof.id,
                title="ETH Robotics Summer Fellowship",
                discipline="Robotics",
                disciplines=["Robotics", "Artificial Intelligence", "Computer Science"],
                official_url="https://asl.ethz.ch/summer-fellowship",
                country="Switzerland",
                region="Europe",
                open_to_international=True,
                undergraduate_eligible=True,
                graduate_eligible=True,
                funding_category=FundingCategory.A,
                monthly_stipend=2000.0,
                currency="CHF",
                required_skills=["Python", "C++", "ROS2", "PyTorch"],
                application_deadline="2027-02-15",
                source_type="official",
                confidence_score=0.92,
            )
        )
        opp_expired, _ = repo.upsert_opportunity(
            Opportunity(
                institution_id=inst.id,
                title="Expired 2022 Archive Programme",
                discipline="Computer Science",
                disciplines=["Computer Science"],
                official_url="https://ethz.ch/expired-2022",
                country="Switzerland",
                region="Europe",
                open_to_international=True,
                undergraduate_eligible=True,
                funding_category=FundingCategory.D,
                application_deadline="2022-01-15",
                is_expired=True,
                source_type="official",
                confidence_score=0.85,
            )
        )
        active_id = opp_active.id
        expired_id = opp_expired.id

    app = create_app(config=cfg, db_manager=manager)
    return app, active_id, expired_id


def test_frontend_serving_and_csp_headers(tmp_path: Path) -> None:
    app, _active_id, _expired_id = _setup_app(tmp_path)
    with TestClient(app) as client:
        index_resp = client.get("/")
        assert index_resp.status_code == 200
        assert "Research Internship Intelligence" in index_resp.text
        assert "script-src 'self'" in index_resp.headers["Content-Security-Policy"]

        js_resp = client.get("/static/app.js")
        assert js_resp.status_code == 200
        css_resp = client.get("/static/styles.css")
        assert css_resp.status_code == 200

        # API routes keep strict default-src 'none'
        health_resp = client.get("/health")
        assert health_resp.status_code == 200
        assert health_resp.headers["Content-Security-Policy"] == "default-src 'none'; frame-ancestors 'none'"


def test_complete_student_journey_register_profile_match_explain_apply(tmp_path: Path) -> None:
    app, active_id, expired_id = _setup_app(tmp_path)
    with TestClient(app) as client:
        # 1. Register student
        reg = client.post(
            "/auth/register",
            json={
                "email": "student.beta@university.edu",
                "password": "StrongPassword123!",
                "full_name": "Ada Student",
                "educational_level": "undergraduate",
            },
        )
        assert reg.status_code == 201
        token = reg.json()["access_token"]
        user_id = reg.json()["user"]["id"]
        headers = {"Authorization": f"Bearer {token}"}

        # 2. Update student profile with skills, disciplines, and preferences
        upd = client.patch(
            f"/users/{user_id}/profile",
            headers=headers,
            json={
                "institution": "RIT",
                "degree": "BSc Robotics Engineering",
                "country_of_residence": "India",
                "nationality": "Indian",
                "disciplines_of_interest": ["Robotics", "Artificial Intelligence"],
                "programming_languages": ["Python", "C++"],
                "research_topics": ["Autonomous Drones", "SLAM"],
                "preferred_regions": ["Europe"],
            },
        )
        assert upd.status_code == 200
        assert "Python" in upd.json()["technical_competency"]["standardized_skills"]

        # 3. Browse stored opportunities (multi-discipline & include_expired=false)
        browse = client.get("/opportunities", params={"discipline": "Artificial Intelligence", "include_expired": "false"})
        assert browse.status_code == 200
        opps = browse.json()
        assert len(opps) == 1
        assert opps[0]["id"] == active_id
        assert opps[0]["laboratory_name"] == "Autonomous Systems Lab"
        assert opps[0]["supervisor_name"] == "Roland Siegwart"

        # 4. Inspect opportunity detail with linked lab, supervisor, and funding breakdown
        detail = client.get(f"/opportunities/{active_id}")
        assert detail.status_code == 200
        d = detail.json()
        assert d["laboratory"]["name"] == "Autonomous Systems Lab"
        assert d["professor"]["full_name"] == "Roland Siegwart"
        assert d["funding_breakdown"]["category"] == "A"

        # 5. Browse /laboratories and /professors endpoints
        assert len(client.get("/laboratories").json()) == 1
        assert len(client.get("/professors").json()) == 1

        # 6. Run matching against DB (excluding expired)
        matches = client.post(
            f"/users/{user_id}/matches/run",
            headers=headers,
            json={"include_expired": False, "prioritize_eligible": True},
        )
        assert matches.status_code == 200
        results = matches.json()["matches"]
        assert len(results) == 1
        m = results[0]
        assert m["opportunity_id"] == active_id
        assert m["eligibility"]["status"] in ("eligible", "likely_eligible")
        assert m["scores"]["overall_score"] > 0
        assert len(m["explanations"]) >= 1
        # Missing skills (ROS2, PyTorch) surfaced as skill gaps
        missing_lower = {s.lower() for s in m["skill_gaps"]["missing_technical_skills"]}
        assert "ros2" in missing_lower or "pytorch" in missing_lower

        # Expired opportunity is flagged when included
        with_exp = client.post(
            f"/users/{user_id}/matches/run",
            headers=headers,
            json={"include_expired": True},
        )
        exp_item = next(r for r in with_exp.json()["matches"] if r["opportunity_id"] == expired_id)
        assert exp_item["eligibility"]["is_expired"] is True
        assert exp_item["eligibility"]["status"] == "ineligible"

        # 7. Run supervisor/lab matching
        sup_matches = client.post(f"/users/{user_id}/supervisor-matches/run", headers=headers)
        assert sup_matches.status_code == 200
        assert len(sup_matches.json()["matches"]) >= 1

        # 8. Save & update application status (Apply workflow)
        created_app = client.post(
            f"/users/{user_id}/applications",
            headers=headers,
            json={"opportunity_id": active_id, "status": "researching"},
        )
        assert created_app.status_code == 201
        app_id = created_app.json()["id"]

        updated_app = client.patch(
            f"/users/{user_id}/applications/{app_id}",
            headers=headers,
            json={"status": "applied", "notes": "Submitted statement of purpose."},
        )
        assert updated_app.status_code == 200
        assert updated_app.json()["status"] == "applied"

        apps_list = client.get(f"/users/{user_id}/applications", headers=headers)
        assert apps_list.status_code == 200
        assert len(apps_list.json()) == 1

        # 9. Verify ownership protection and safe URL validation on applications
        bad_url_app = client.post(
            f"/users/{user_id}/applications",
            headers=headers,
            json={"programme_name": "Bad Link", "opportunity_url": "javascript:alert(1)"},
        )
        assert bad_url_app.status_code == 400

        other = client.post(
            "/auth/register",
            json={
                "email": "other.student@university.edu",
                "password": "OtherPassword123!",
                "full_name": "Other Student",
                "educational_level": "masters",
            },
        )
        other_headers = {"Authorization": f"Bearer {other.json()['access_token']}"}
        assert client.get(f"/users/{user_id}/applications", headers=other_headers).status_code == 403


def test_multidiscipline_matching_and_ordinal_deadline_parsing(tmp_path: Path) -> None:
    from datetime import date
    from src.matching.eligibility import parse_deadline_date

    assert parse_deadline_date("28th November 2027") == date(2027, 11, 28)
    assert parse_deadline_date("March 1st, 2027") == date(2027, 3, 1)

    app, active_id, _expired_id = _setup_app(tmp_path)
    with TestClient(app) as client:
        reg = client.post(
            "/auth/register",
            json={
                "email": "cs.student@university.edu",
                "password": "StrongPassword123!",
                "full_name": "CS Student",
                "educational_level": "undergraduate",
            },
        )
        token = reg.json()["access_token"]
        uid = reg.json()["user"]["id"]
        headers = {"Authorization": f"Bearer {token}"}

        # User's discipline is Computer Science (secondary discipline on ETH Robotics opportunity)
        client.patch(
            f"/users/{uid}/profile",
            headers=headers,
            json={
                "disciplines_of_interest": ["Computer Science"],
                "funding_requirement": "fully_funded",
            },
        )
        res = client.post(
            f"/users/{uid}/matches/run",
            headers=headers,
            json={"include_expired": False},
        )
        assert res.status_code == 200
        m = next(x for x in res.json()["matches"] if x["opportunity_id"] == active_id)
        assert m["scores"]["academic_compatibility"] >= 70.0
        assert "Direct discipline match" in m["explanations"]["academic_compatibility"]


def test_extract_skills_avoids_english_and_noscript_false_positives() -> None:
    from src.extraction.profile_extractor import extract_skills

    noisy_text = (
        "Please enable JavaScript to view this page. Students may go to the portal in Section C. "
        "Category C funding. Julia Roberts wrote this notice. R. Smith is contact."
    )
    langs, tools = extract_skills(noisy_text)
    assert langs == []
    assert tools == []

    real_text = "Requires Python, C/C++, Go programming, R programming, SolidWorks, and PyTorch."
    langs2, tools2 = extract_skills(real_text)
    assert {"Python", "C++", "C", "Go", "R"}.issubset(set(langs2))
    assert {"SolidWorks", "PyTorch"}.issubset(set(tools2))


def test_undergraduate_eligibility_profile_and_data_analysis_skills_sync(tmp_path: Path) -> None:
    from src.profiles.service import OnboardingRequest, UserProfileService
    from src.profiles.taxonomy import build_eligibility_profile

    elig = build_eligibility_profile(
        educational_level="Undergraduate",
        country_of_residence="United Arab Emirates",
        nationality=None,
        expected_graduation_year=2028,
        gpa=None,
    )
    assert elig["undergraduate"] is True
    assert elig["graduate"] is False

    db_url = f"sqlite:///{(tmp_path / 'profile_sync.db').as_posix()}"
    cfg = load_config(
        settings=AppSettings(
            RII_DATABASE_URL=db_url,
            RII_ENV="test",
            RII_JWT_SECRET="profile-sync-test-secret-key-32ch!",
            RII_RATE_LIMIT_ENABLED=False,
        )
    )
    mgr = DatabaseManager(db_url)
    mgr.create_tables()
    try:
        with mgr.session_scope() as session:
            svc = UserProfileService(session, cfg)
            profile = svc.register_and_onboard(
                OnboardingRequest(
                    full_name="Test Student",
                    educational_level="Undergraduate",
                    programming_languages=["Python"],
                    engineering_software=["CAD"],
                    data_analysis_skills=["technical computing"],
                )
            )
            assert profile.eligibility_profile["undergraduate"] is True
            assert profile.eligibility_profile["graduate"] is False
            assert "Python" in profile.standardized_skills
            assert "SolidWorks" in profile.standardized_skills
            assert "technical computing" in profile.standardized_skills
    finally:
        mgr.engine.dispose()


def test_mechanical_and_energy_cross_taxonomy_discipline_matching(tmp_path: Path) -> None:
    from src.matching.discipline_matcher import match_discipline_and_research
    from src.profiles.service import OnboardingRequest, UserProfileService

    db_url = f"sqlite:///{(tmp_path / 'disc_match.db').as_posix()}"
    cfg = load_config(
        settings=AppSettings(
            RII_DATABASE_URL=db_url,
            RII_ENV="test",
            RII_JWT_SECRET="disc-match-test-secret-key-32ch!",
            RII_RATE_LIMIT_ENABLED=False,
        )
    )
    mgr = DatabaseManager(db_url)
    mgr.create_tables()
    try:
        with mgr.session_scope() as session:
            svc = UserProfileService(session, cfg)
            user = svc.register_and_onboard(
                OnboardingRequest(
                    full_name="MechE Student",
                    educational_level="Undergraduate",
                    degree="BSc Mechanical Engineering",
                    disciplines_of_interest=["Mechanical Engineering", "Energy"],
                    research_topics=["robotics", "aerospace", "energy"],
                )
            )
            opp_energy = Opportunity(
                title="Energy Science Center Fellowship",
                discipline="Energy and Environmental Engineering",
                disciplines=["Energy and Environmental Engineering"],
                official_url="https://example.edu/energy",
            )
            res_energy = match_discipline_and_research(user, opp_energy, cfg)
            assert res_energy.academic_score >= 90.0
            assert "Direct discipline match" in res_energy.academic_explanation

            opp_aero = Opportunity(
                title="Aerospace Propulsion Lab",
                discipline="Aerospace Engineering",
                disciplines=["Aerospace Engineering"],
                official_url="https://example.edu/aero",
            )
            res_aero = match_discipline_and_research(user, opp_aero, cfg)
            assert res_aero.academic_score >= 72.0
    finally:
        mgr.engine.dispose()


def test_recommendation_ranking_order_tie_breaking_and_persistence(tmp_path: Path) -> None:
    """Verify score-descending order, tier priority, deterministic tie-breaking, pagination, and persisted order."""
    db_url = f"sqlite:///{(tmp_path / 'ranking_order.db').as_posix()}"
    cfg = load_config(
        settings=AppSettings(
            RII_DATABASE_URL=db_url,
            RII_ENV="test",
            RII_JWT_SECRET="ranking-order-test-secret-key-32ch!",
            RII_RATE_LIMIT_ENABLED=False,
        )
    )
    mgr = DatabaseManager(db_url)
    mgr.create_tables()
    try:
        with mgr.session_scope() as session:
            repo = Repository(session)
            inst, _ = repo.upsert_institution(Institution(name="Test Inst", country="Germany", region="Europe"))
            # 1: eligible, lower score
            o1, _ = repo.upsert_opportunity(
                Opportunity(
                    institution_id=inst.id,
                    title="Eligible Lower Score",
                    discipline="Computer Science",
                    disciplines=["Computer Science"],
                    official_url="https://example.edu/o1",
                    country="Germany",
                    region="Europe",
                    open_to_international=True,
                    undergraduate_eligible=True,
                    funding_category=FundingCategory.F,
                    application_deadline="2027-05-01",
                )
            )
            # 2: uncertain, higher score
            o2, _ = repo.upsert_opportunity(
                Opportunity(
                    institution_id=inst.id,
                    title="Uncertain Higher Score",
                    discipline="Mechanical Engineering",
                    disciplines=["Mechanical Engineering"],
                    official_url="https://example.edu/o2",
                    country="Germany",
                    region="Europe",
                    open_to_international=None,
                    undergraduate_eligible=True,
                    funding_category=FundingCategory.A,
                    application_deadline="2027-05-01",
                )
            )
            # 3 & 4: identical eligible & score -> deterministic tie-break by opportunity_id
            o3, _ = repo.upsert_opportunity(
                Opportunity(
                    institution_id=inst.id,
                    title="Tie A",
                    discipline="Mechanical Engineering",
                    disciplines=["Mechanical Engineering"],
                    official_url="https://example.edu/o3",
                    country="Germany",
                    region="Europe",
                    open_to_international=True,
                    undergraduate_eligible=True,
                    funding_category=FundingCategory.B,
                    application_deadline="2027-05-01",
                )
            )
            o4, _ = repo.upsert_opportunity(
                Opportunity(
                    institution_id=inst.id,
                    title="Tie B",
                    discipline="Mechanical Engineering",
                    disciplines=["Mechanical Engineering"],
                    official_url="https://example.edu/o4",
                    country="Germany",
                    region="Europe",
                    open_to_international=True,
                    undergraduate_eligible=True,
                    funding_category=FundingCategory.B,
                    application_deadline="2027-05-01",
                )
            )
            ids = (o1.id, o2.id, o3.id, o4.id)

        app = create_app(config=cfg, db_manager=mgr)
        with TestClient(app) as client:
            reg = client.post(
                "/auth/register",
                json={
                    "email": "rank@example.edu",
                    "password": "StrongPassword123!",
                    "full_name": "Rank Tester",
                    "educational_level": "undergraduate",
                },
            )
            assert reg.status_code == 201
            token = reg.json()["access_token"]
            uid = reg.json()["user"]["id"]
            headers = {"Authorization": f"Bearer {token}"}

            onb = client.post(
                "/users/onboard",
                headers=headers,
                json={
                    "full_name": "Rank Tester",
                    "educational_level": "undergraduate",
                    "disciplines_of_interest": ["Mechanical Engineering"],
                    "research_topics": ["mechanical"],
                    "funding_requirement": "funded",
                },
            )
            assert onb.status_code == 200

            # 1) Pure score-descending mode (prioritize_eligible=False)
            pure_res = client.post(
                f"/users/{uid}/matches/run",
                headers=headers,
                json={"prioritize_eligible": False, "limit": 10},
            )
            assert pure_res.status_code == 200
            pure_matches = pure_res.json()["matches"]
            pure_scores = [m["scores"]["overall_score"] for m in pure_matches]
            assert pure_scores == sorted(pure_scores, reverse=True)
            # Tie-breaking: o3 before o4 when scores & confidence match
            tie_indices = [m["opportunity_id"] for m in pure_matches if m["opportunity_id"] in (ids[2], ids[3])]
            assert tie_indices == [ids[2], ids[3]]

            persisted_pure = client.get(
                f"/users/{uid}/matches?prioritize_eligible=false", headers=headers
            )
            assert persisted_pure.status_code == 200
            assert [m["opportunity_id"] for m in persisted_pure.json()] == [
                m["opportunity_id"] for m in pure_matches
            ]

            # 2) Eligibility-prioritized mode (default prioritize_eligible=True)
            tier_res = client.post(
                f"/users/{uid}/matches/run",
                headers=headers,
                json={"prioritize_eligible": True, "limit": 10},
            )
            assert tier_res.status_code == 200
            tier_matches = tier_res.json()["matches"]
            # Within each eligibility tier, overall_score is strictly non-increasing
            by_tier: dict[str, list[float]] = {}
            for m in tier_matches:
                by_tier.setdefault(m["eligibility"]["status"], []).append(m["scores"]["overall_score"])
            for scores in by_tier.values():
                assert scores == sorted(scores, reverse=True)

            # Pagination preserves exact prefix
            paged_res = client.post(
                f"/users/{uid}/matches/run",
                headers=headers,
                json={"prioritize_eligible": True, "limit": 2},
            )
            assert paged_res.status_code == 200
            assert [m["opportunity_id"] for m in paged_res.json()["matches"]] == [
                m["opportunity_id"] for m in tier_matches[:2]
            ]

            # Persisted GET /matches preserves exact tier + score order
            persisted_tier = client.get(
                f"/users/{uid}/matches?prioritize_eligible=true", headers=headers
            )
            assert persisted_tier.status_code == 200
            assert [m["opportunity_id"] for m in persisted_tier.json()] == [
                m["opportunity_id"] for m in tier_matches
            ]
    finally:
        mgr.engine.dispose()



