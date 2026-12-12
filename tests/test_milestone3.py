"""Milestone 3 & Phase 4 tests: migrations, onboarding, CV intelligence, readiness, privacy, and API."""

from __future__ import annotations

import io
import zipfile

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text

from src.api.main import create_app
from src.config import AppSettings, load_config
from src.database.connection import get_database_manager
from src.database.migrations import run_migrations
from src.discovery.source_manager import SourceManager
from src.profiles.cv_parser import extract_text_from_bytes, parse_cv_text
from src.profiles.service import OnboardingRequest, UserProfileService


def _make_minimal_docx(text_lines: list[str]) -> bytes:
    paragraphs = "".join(
        f"<w:p><w:r><w:t>{line}</w:t></w:r></w:p>" for line in text_lines
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{paragraphs}</w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", xml)
    return buf.getvalue()


def test_database_migrations_preserve_existing_data(tmp_path) -> None:
    db_path = tmp_path / "legacy.db"
    engine = create_engine(f"sqlite:///{db_path}")
    # Simulate a pre-Milestone 2.5 user_profiles table with an existing row
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE user_profiles ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "educational_level VARCHAR(128) NOT NULL, "
                "institution VARCHAR(255), "
                "research_style VARCHAR(64) DEFAULT 'mixed', "
                "has_prior_research BOOLEAN DEFAULT 0, "
                "worked_with_labs BOOLEAN DEFAULT 0, "
                "has_publications BOOLEAN DEFAULT 0, "
                "career_target VARCHAR(64) DEFAULT 'both', "
                "preferred_currency VARCHAR(16) DEFAULT 'USD'"
                ")"
            )
        )
        conn.execute(
            text(
                "INSERT INTO user_profiles (educational_level, institution) "
                "VALUES ('Undergraduate', 'Legacy University')"
            )
        )

    applied = run_migrations(engine)
    assert "001_m25_verification_and_evidence" in applied
    assert "002_m3_user_onboarding_and_profiles" in applied

    inspector = inspect(engine)
    cols = {c["name"] for c in inspector.get_columns("user_profiles")}
    assert "full_name" in cols
    assert "standardized_skills" in cols
    assert inspector.has_table("user_documents")
    assert inspector.has_table("user_external_profiles")

    with engine.begin() as conn:
        row = conn.execute(text("SELECT institution FROM user_profiles WHERE id = 1")).fetchone()
        assert row is not None and row[0] == "Legacy University"

    # Second run is idempotent
    assert run_migrations(engine) == []


def test_cv_parsing_docx_and_no_hallucination() -> None:
    docx_bytes = _make_minimal_docx([
        "Priya Nair",
        "priya.nair@example.edu",
        "https://github.com/priyanair",
        "Education",
        "B.Eng. Mechanical Engineering, NUS, 2027, GPA: 3.85/4.0",
        "Projects",
        "Autonomous Rover Suspension Optimization using SolidWorks and ANSYS",
        "Technical Skills",
        "Python, C++, SolidWorks, ANSYS, ROS2",
    ])
    raw = extract_text_from_bytes("priya_cv.docx", docx_bytes)
    parsed = parse_cv_text(raw)
    assert parsed.extracted_data["full_name"] == "Priya Nair"
    assert parsed.extracted_data["email"] == "priya.nair@example.edu"
    assert parsed.extracted_data["gpa"] == "3.85/4.0"
    assert parsed.extracted_data["expected_graduation_year"] == 2027
    assert parsed.extracted_data["publications"] == []  # Never invented
    assert parsed.extracted_data["research_experience"] == []  # Never invented
    assert "Python" in parsed.extracted_data["technical_skills"]["programming_languages"]
    assert "SolidWorks" in parsed.extracted_data["technical_skills"]["engineering_and_scientific_software"]


def test_enrichment_requires_evidence_and_allows_disconnect(tmp_path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/users/matching_user/repos" in url:
            return httpx.Response(200, json=[{"name": "ros2-arm", "html_url": "https://github.com/matching_user/ros2-arm", "description": "ROS2 arm", "language": "Python"}])
        if url.endswith("/users/matching_user"):
            return httpx.Response(200, json={"name": "Priya Nair", "email": None, "company": "NUS", "bio": "Robotics"})
        if "/users/stranger_user/repos" in url:
            return httpx.Response(200, json=[])
        if url.endswith("/users/stranger_user"):
            return httpx.Response(200, json={"name": "Completely Different Person", "email": None, "company": "Other"})
        return httpx.Response(404)

    cfg = load_config()
    db = get_database_manager(f"sqlite:///{tmp_path / 'enrich.db'}")
    db.create_tables()
    sm = SourceManager(cfg, transport=httpx.MockTransport(handler), enforce_rate_limit=False)

    with db.session_scope() as session:
        svc = UserProfileService(session, cfg)
        user = svc.register_and_onboard(
            OnboardingRequest(
                full_name="Priya Nair",
                institution="NUS",
                educational_level="Undergraduate",
                disciplines_of_interest=["Robotics"],
            )
        )
        ext_bad = svc.connect_external_profile(
            user.id, platform="github", profile_url="https://github.com/stranger_user", source_manager=sm
        )
        assert ext_bad.verification_status == "insufficient_evidence"

        ext_ok = svc.connect_external_profile(
            user.id, platform="github", profile_url="https://github.com/matching_user", source_manager=sm
        )
        assert ext_ok.verification_status == "verified"
        assert any(p.get("title") == "ros2-arm" for p in user.research_projects)

        assert svc.disconnect_external_profile(user.id, ext_ok.id) is True
        assert not any(p.get("title") == "ros2-arm" for p in user.research_projects)

    sm.close()


def test_milestone3_end_to_end_api_and_privacy(tmp_path) -> None:
    db_url = f"sqlite:///{tmp_path / 'm3_api.db'}"
    cfg = load_config(settings=AppSettings(RII_DATABASE_URL=db_url, RII_ENV="test"))
    db = get_database_manager(db_url)
    db.create_tables()
    client = TestClient(create_app(config=cfg, db_manager=db))

    reg = client.post(
        "/auth/register",
        json={
            "email": "lukas@tum.de",
            "password": "LukasStrongPassword1!",
            "full_name": "Lukas Weber",
        },
    )
    assert reg.status_code == 201
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    # 1. Onboard with optional fields omitted
    resp = client.post(
        "/users/onboard",
        headers=headers,
        json={
            "full_name": "Lukas Weber",
            "email": "lukas@tum.de",
            "country_of_residence": "Germany",
            "institution": "Technical University of Munich",
            "degree": "B.Sc. Mechanical Engineering",
            "educational_level": "Undergraduate",
            "disciplines_of_interest": ["Mechanical Engineering", "Robotics"],
            "research_topics": ["legged locomotion"],
            "programming_languages": ["Python", "C++"],
            "engineering_software": ["CAD", "ROS2"],
            "preferred_regions": ["Europe"],
            "funding_requirement": "fully_funded",
        },
    )
    assert resp.status_code == 200
    profile = resp.json()
    uid = profile["user_id"]
    assert profile["profile_completion_pct"] > 50
    assert profile["research_readiness"]["overall_score"] > 0
    assert "methodology" in profile["research_readiness"]

    # 2. Upload CV, review & correct, then apply
    cv_text = (
        "Lukas Weber\n"
        "Research Experience\n"
        "Undergraduate Research Assistant at TUM Robotics Lab\n"
        "Awards\n"
        "Deutschlandstipendium\n"
    )
    up = client.post(
        f"/users/{uid}/documents",
        headers=headers,
        json={"filename": "lukas_cv.txt", "content_text": cv_text, "document_type": "cv"},
    )
    assert up.status_code == 201
    doc_id = up.json()["document_id"]
    assert up.json()["reviewed_by_user"] is False

    rev = client.post(
        f"/users/{uid}/documents/{doc_id}/review",
        headers=headers,
        json={"corrections": {"awards": ["Deutschlandstipendium 2025"]}, "apply_to_profile": True},
    )
    assert rev.status_code == 200
    updated_prof = rev.json()["profile"]
    assert "Deutschlandstipendium 2025" in updated_prof["academic_background"]["academic_achievements"]
    assert updated_prof["source_attribution"]["academic_achievements"] == "cv_extracted"

    # 3. Edit profile & check Phase 4 matching readiness
    patch = client.patch(f"/users/{uid}/profile", headers=headers, json={"gpa": "1.3"})
    assert patch.status_code == 200
    mr = client.get(f"/users/{uid}/matching-readiness", headers=headers)
    assert mr.status_code == 200
    mr_data = mr.json()
    assert "SolidWorks" in mr_data["standardized_skills"]  # CAD mapped to SolidWorks
    assert "mechanical_engineering" in mr_data["discipline_keys"]
    assert mr_data["research_experience_level"] == "early_research"

    # 4. Privacy controls & export & deletion
    priv = client.patch(
        f"/users/{uid}/privacy",
        headers=headers,
        json={"store_cv_raw_text": False},
    )
    assert priv.status_code == 200
    assert priv.json()["privacy_settings"]["store_cv_raw_text"] is False

    exp = client.get(f"/users/{uid}/export", headers=headers)
    assert exp.status_code == 200
    assert exp.json()["user_id"] == uid

    dele = client.delete(f"/users/{uid}", headers=headers)
    assert dele.status_code == 200
    assert client.get(f"/users/{uid}/profile", headers=headers).status_code == 401
