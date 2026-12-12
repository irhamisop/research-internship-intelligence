"""Tests for Milestone 4.4 (Opportunity Enrichment) and Milestone 4.5 (Supervisor & Lab Intelligence)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx
from sqlalchemy import inspect

from src.collectors.base import CollectedArtifact
from src.collectors.html_utils import parse_public_html
from src.config import AppSettings, load_config
from src.database.connection import DatabaseManager
from src.database.migrations import rollback_migration, run_migrations
from src.database.models import EvidenceRecord, FundingCategory, Institution, Opportunity
from src.database.repository import Repository
from src.discovery.enrichment import OpportunityEnrichmentService
from src.discovery.source_manager import SourceManager
from src.extraction.evidence_extractor import extract_structured_evidence_fields
from src.extraction.internship_extractor import extract_laboratory_and_professor, extract_public_professors
from src.matching.engine import build_opportunity_intelligence


def _make_db(tmp_path: Path, name: str = "m44_45.db") -> tuple[DatabaseManager, object]:
    db_url = f"sqlite:///{(tmp_path / name).as_posix()}"
    cfg = load_config(settings=AppSettings(RII_DATABASE_URL=db_url, RII_ENV="test"))
    manager = DatabaseManager(db_url)
    manager.create_tables()
    return manager, cfg


def test_html_parser_and_extractor_ignore_navbar_noise() -> None:
    html = """
    <html><head><title>Robotics Lab</title></head>
    <body>
      <nav>Us Visit Directions & Maps Discovery Center Computing Services Printing Services Centre</nav>
      <main>
        <h1>Autonomous Robotics Laboratory</h1>
        <p>Supervised by Prof. Elena Vance. Researching legged locomotion, SLAM, and Python/ROS2.</p>
        <p>Open to undergraduate and master's international students. Deadline: 2027-02-15.</p>
      </main>
    </body></html>
    """
    parsed = parse_public_html("https://robotics.example.edu/", html)
    assert "Directions & Maps" not in parsed.clean_text
    fields = extract_structured_evidence_fields(parsed.clean_text)
    assert fields.laboratory_name == "Autonomous Robotics Laboratory"
    assert fields.supervisor_name == "Elena Vance"


def test_enrichment_preserves_stronger_evidence_links_lab_prof_and_detects_expired(tmp_path: Path) -> None:
    manager, cfg = _make_db(tmp_path)

    with manager.session_scope() as session:
        repo = Repository(session)
        inst, _ = repo.upsert_institution(Institution(name="Example Tech", country="Switzerland"))
        # Existing opportunity with confirmed Funding Category A and missing skills/deadline/lab/prof
        opp_active, _ = repo.upsert_opportunity(
            Opportunity(
                institution_id=inst.id,
                title="Robotics Summer Fellowship",
                discipline="Robotics",
                official_url="https://robotics.example.edu/fellowship",
                funding_category=FundingCategory.A,
                monthly_stipend=2500.0,
                currency="CHF",
                source_type="official",
                confidence_score=0.95,
            )
        )
        opp_expired, _ = repo.upsert_opportunity(
            Opportunity(
                institution_id=inst.id,
                title="Old 2023 Summer Program",
                discipline="Computer Science",
                official_url="https://cs.example.edu/old-2023",
                funding_category=FundingCategory.G,
                source_type="official",
                confidence_score=0.80,
            )
        )
        active_id = opp_active.id
        expired_id = opp_expired.id

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        if request.url.host == "robotics.example.edu" and request.url.path == "/fellowship":
            return httpx.Response(
                200,
                text="""
                <html><head><title>Robotics Summer Fellowship</title></head><body><main>
                <h1>Autonomous Robotics Lab</h1>
                <p>Led by Prof. Elena Vance. Duration: 10 weeks.</p>
                <p>Requirements: Python, C++, PyTorch, ROS2. Open to international undergraduate and master's students.</p>
                <a href="https://robotics.example.edu/fellowship/apply">Apply & Eligibility</a>
                </main></body></html>
                """,
                headers={"content-type": "text/html"},
            )
        if request.url.host == "robotics.example.edu" and request.url.path == "/fellowship/apply":
            return httpx.Response(
                200,
                text="""
                <html><body><main>
                <p>Application deadline: 2027-02-20. Submit CV, academic transcript, and statement of purpose.</p>
                </main></body></html>
                """,
                headers={"content-type": "text/html"},
            )
        if request.url.host == "cs.example.edu" and request.url.path == "/old-2023":
            return httpx.Response(
                200,
                text="""
                <html><body><main>
                <p>Deadline: 2023-01-15. Applications are closed for this cycle.</p>
                </main></body></html>
                """,
                headers={"content-type": "text/html"},
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    with SourceManager(cfg, transport=transport, enforce_rate_limit=False, max_retries=0) as sm:
        svc = OpportunityEnrichmentService(cfg, manager, sm)
        stats = svc.enrich_all(max_subpages=2)

    assert stats.opportunities_scanned == 2
    assert stats.opportunities_enriched == 2
    assert stats.subpages_fetched == 1
    assert stats.laboratories_linked >= 1
    assert stats.professors_added_or_linked >= 1
    assert stats.expired_flagged == 1

    with manager.session_scope() as session:
        repo = Repository(session)
        active = repo.get_opportunity(active_id)
        expired = repo.get_opportunity(expired_id)
        assert active is not None and expired is not None
        # Stronger existing funding preserved despite subpages not repeating stipend
        assert active.funding_category == FundingCategory.A
        assert active.monthly_stipend == 2500.0
        # Missing fields enriched from main + apply subpage
        assert active.application_deadline == "2027-02-20"
        assert active.duration_text == "10 weeks"
        assert active.open_to_international is True
        assert active.undergraduate_eligible is True
        assert active.graduate_eligible is True
        assert "Python" in active.required_skills
        assert "CV / Resume" in active.required_documents
        assert active.laboratory_id is not None
        assert active.professor_id is not None
        assert active.is_expired is False

        assert expired.is_expired is True
        assert expired.application_deadline == "2023-01-15"

        intel = build_opportunity_intelligence(session, active)
        assert intel["laboratory"] is not None
        assert intel["laboratory"]["name"] == "Autonomous Robotics Lab"
        assert intel["professor"] is not None
        assert intel["professor"]["full_name"] == "Elena Vance"

        ev_fields = {
            e.field_name
            for e in session.query(EvidenceRecord)
            .filter(EvidenceRecord.entity_type == "opportunity", EvidenceRecord.entity_id == active.id)
            .all()
        }
        assert {"application_deadline", "required_skills", "open_to_international"}.issubset(ev_fields)


def test_migration_006_apply_and_rollback(tmp_path: Path) -> None:
    manager, _cfg = _make_db(tmp_path, "mig006.db")
    cols = {c["name"] for c in inspect(manager.engine).get_columns("opportunities")}
    assert "laboratory_id" in cols

    rolled = rollback_migration(manager.engine, "006_m45_opportunity_lab_link")
    assert rolled == "006_m45_opportunity_lab_link"
    cols_after = {c["name"] for c in inspect(manager.engine).get_columns("opportunities")}
    assert "laboratory_id" not in cols_after

    reapplied = run_migrations(manager.engine)
    assert "006_m45_opportunity_lab_link" in reapplied
