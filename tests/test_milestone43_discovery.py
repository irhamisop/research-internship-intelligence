"""Tests for Milestone 4.3: Discovery security, multi-discipline intelligence, deduplication, and provenance."""

from __future__ import annotations

import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import inspect

from src.collectors.base import CollectedArtifact
from src.collectors.lab_sites import LabSitesCollector
from src.collectors.university_sites import UniversitySitesCollector
from src.config import AppSettings, load_config
from src.database.connection import DatabaseManager
from src.database.migrations import rollback_migration, run_migrations
from src.database.models import ClaimStatus, EvidenceRecord, FundingCategory, Institution, Opportunity
from src.database.repository import Repository
from src.discovery.query_generator import DiscoveryQuery
from src.discovery.search_engine import DiscoveryEngine, PlatformRunStats
from src.discovery.source_manager import (
    SSRFBlockedError,
    SourceManager,
    canonicalize_url,
    is_public_ip,
    validate_public_http_url,
)
from src.extraction.internship_extractor import detect_disciplines, extract_opportunity


def _make_db(tmp_path: Path, name: str = "m43.db") -> tuple[DatabaseManager, object]:
    db_url = f"sqlite:///{(tmp_path / name).as_posix()}"
    cfg = load_config(settings=AppSettings(RII_DATABASE_URL=db_url, RII_ENV="test"))
    manager = DatabaseManager(db_url)
    manager.create_tables()
    return manager, cfg


def test_url_canonicalization_normalizes_and_strips_tracking() -> None:
    u1 = "HTTPS://Example.ORG:443/programs//summer-research/?utm_source=x&b=2&fbclid=abc&a=1#apply"
    u2 = "https://example.org/programs/summer-research?a=1&b=2&gclid=xyz"
    assert canonicalize_url(u1) == "https://example.org/programs/summer-research?a=1&b=2"
    assert canonicalize_url(u1) == canonicalize_url(u2)
    assert canonicalize_url("http://example.org:80/") == "http://example.org/"


def test_ssrf_blocks_private_reserved_loopback_and_metadata_ips(monkeypatch: pytest.MonkeyPatch) -> None:
    for bad_ip in ("127.0.0.1", "10.0.0.1", "172.16.0.5", "192.168.1.1", "169.254.169.254", "::1", "::ffff:127.0.0.1"):
        assert is_public_ip(bad_ip) is False
        with pytest.raises(SSRFBlockedError):
            validate_public_http_url(f"http://{bad_ip}/latest/meta-data/")

    for bad_url in (
        "file:///etc/passwd",
        "ftp://example.org/file",
        "http://user:pass@example.org/",
        "https://example.org:8443/admin",
    ):
        with pytest.raises(SSRFBlockedError):
            validate_public_http_url(bad_url)

    def fake_getaddrinfo(host: str, port: int, type: int = 0):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    with pytest.raises(SSRFBlockedError):
        validate_public_http_url("https://rebind.example.org/research")


def test_source_manager_blocks_redirect_ssrf_and_post_ssrf(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = load_config()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "public.example.org" and request.url.path == "/robots.txt":
            return httpx.Response(404)
        if request.url.host == "public.example.org" and request.url.path == "/start":
            return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})
        if request.url.host == "public.example.org" and request.url.path == "/loop":
            return httpx.Response(302, headers={"Location": "https://public.example.org/loop"})
        return httpx.Response(200, text="ok")

    def fake_getaddrinfo(host: str, port: int, type: int = 0):
        if host == "public.example.org":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]
        raise AssertionError(f"Unexpected DNS lookup for {host}")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    transport = httpx.MockTransport(handler)
    with SourceManager(cfg, transport=transport, enforce_rate_limit=False, max_retries=0) as sm:
        with pytest.raises(SSRFBlockedError):
            sm.get("university_sites", "https://public.example.org/start")
        with pytest.raises(SSRFBlockedError):
            sm.get("university_sites", "https://public.example.org/loop", max_redirects=2)
        with pytest.raises(SSRFBlockedError):
            sm.post("university_sites", "http://127.0.0.1:8080/internal", json={"a": 1})


def test_multidisciplinary_detection_and_filtering(tmp_path: Path) -> None:
    manager, _cfg = _make_db(tmp_path)
    text = (
        "Autonomous aerospace drones using reinforcement learning, SLAM robotics, "
        "and renewable solar battery energy systems."
    )
    disciplines = detect_disciplines(text, seed_disciplines=["Aerospace Engineering"])
    assert "Aerospace Engineering" in disciplines
    assert "Robotics" in disciplines
    assert "Artificial Intelligence" in disciplines
    assert "Energy and Environmental Engineering" in disciplines

    with manager.session_scope() as session:
        repo = Repository(session)
        inst, _ = repo.upsert_institution(Institution(name="TU Delft", country="Netherlands"))
        opp = Opportunity(
            institution_id=inst.id,
            title="Autonomous Aerospace & Energy Fellowship",
            discipline=disciplines[0],
            disciplines=disciplines,
            official_url="https://www.tudelft.nl/en/ae/research",
            source_type="official",
            confidence_level="high",
            confidence_score=0.9,
        )
        repo.upsert_opportunity(opp)

        assert len(repo.list_opportunities(discipline="Robotics")) == 1
        assert len(repo.list_opportunities(discipline="Energy and Environmental Engineering")) == 1
        assert len(repo.list_opportunities(discipline="Economics and Social Sciences")) == 0


def test_cross_source_deduplication_conflicting_evidence_and_provenance(tmp_path: Path) -> None:
    manager, _cfg = _make_db(tmp_path)
    t_early = datetime(2026, 1, 10, tzinfo=UTC)
    t_late = datetime(2026, 2, 15, tzinfo=UTC)

    with manager.session_scope() as session:
        repo = Repository(session)
        inst, _ = repo.upsert_institution(Institution(name="ETH Zurich", country="Switzerland"))

        # 1. Official strong source inserted first
        official = Opportunity(
            institution_id=inst.id,
            title="ETH Summer Robotics Fellowship",
            discipline="Robotics",
            disciplines=["Robotics", "Artificial Intelligence"],
            official_url="https://ethz.ch/robotics-fellowship?utm_source=newsletter",
            funding_category=FundingCategory.A,
            monthly_stipend=2200.0,
            currency="CHF",
            source_type="official",
            confidence_level="high",
            confidence_score=0.92,
            first_discovered_at=t_late,
            last_verified_at=t_late,
        )
        saved_1, created_1 = repo.upsert_opportunity(official)
        assert created_1 is True

        # 2. Weaker secondary source with same canonical URL (trailing slash + tracking param)
        secondary_same_url = Opportunity(
            institution_id=inst.id,
            title="ETH Summer Robotics Fellowship",
            discipline="Computer Science",
            disciplines=["Computer Science"],
            official_url="https://ethz.ch/robotics-fellowship/",
            funding_category=FundingCategory.F,
            monthly_stipend=500.0,
            currency="USD",
            source_type="secondary",
            confidence_level="low",
            confidence_score=0.35,
            first_discovered_at=t_early,
            last_verified_at=t_early,
        )
        saved_2, created_2 = repo.upsert_opportunity(secondary_same_url)
        assert created_2 is False
        assert saved_2.id == saved_1.id
        # Stronger official evidence must NOT be overwritten by weaker secondary source
        assert saved_2.funding_category == FundingCategory.A
        assert saved_2.monthly_stipend == 2200.0
        assert saved_2.currency == "CHF"
        assert saved_2.source_type == "official"
        # Multi-discipline and earliest discovery timestamp preserved/merged
        assert "Computer Science" in saved_2.disciplines
        assert "Robotics" in saved_2.disciplines
        assert saved_2.first_discovered_at.replace(tzinfo=None) == t_early.replace(tzinfo=None)

        # 3. Aggregator mirror with different URL but same (institution_id, title)
        aggregator_mirror = Opportunity(
            institution_id=inst.id,
            title="  eth summer robotics fellowship ",
            discipline="Mechanical Engineering",
            disciplines=["Mechanical Engineering"],
            official_url="https://opportunities-mirror.org/eth-robotics",
            source_type="aggregator",
            confidence_level="medium",
            confidence_score=0.6,
        )
        saved_3, created_3 = repo.upsert_opportunity(aggregator_mirror)
        assert created_3 is False
        assert saved_3.id == saved_1.id
        assert "https://ethz.ch/robotics-fellowship" in saved_3.source_urls
        assert "https://opportunities-mirror.org/eth-robotics" in saved_3.source_urls
        assert "Mechanical Engineering" in saved_3.disciplines


def test_malformed_and_missing_source_data_handled_gracefully(tmp_path: Path) -> None:
    manager, cfg = _make_db(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        if request.url.path == "/empty":
            return httpx.Response(200, text="<html></html>", headers={"content-type": "text/html"})
        if request.url.path == "/malformed":
            return httpx.Response(200, text="<<<not valid html>>>", headers={"content-type": "text/html"})
        return httpx.Response(500, text="server error")

    transport = httpx.MockTransport(handler)
    with SourceManager(cfg, transport=transport, enforce_rate_limit=False, max_retries=0) as sm:
        uni = UniversitySitesCollector(sm)
        batch = uni.collect_urls(
            [
                {"title": "Empty Page Program", "url": "https://uni.example.org/empty"},
                {"title": "Malformed Page Program", "url": "https://uni.example.org/malformed"},
                {"title": "Blocked Localhost", "url": "http://127.0.0.1/secret"},
            ],
            discipline="Computer Science",
        )
        assert len(batch.items) == 2
        assert batch.status in ("ok", "partial")

    # Extractor handles minimal artifact without optional fields
    minimal = CollectedArtifact(
        platform="university_sites",
        source_url="https://uni.example.org/minimal",
        title="Minimal Program",
        supporting_text="",
        discipline=None,
        artifact_kind="university_page",
    )
    opp = extract_opportunity(minimal)
    assert opp is not None
    assert opp.discipline == "Interdisciplinary Research"
    assert opp.funding_category == FundingCategory.G
    assert opp.source_urls == ["https://uni.example.org/minimal"]


def test_migration_005_apply_and_rollback_and_engine_provenance(tmp_path: Path) -> None:
    manager, cfg = _make_db(tmp_path, "mig005.db")
    cols = {c["name"] for c in inspect(manager.engine).get_columns("opportunities")}
    assert {"disciplines", "source_urls", "first_discovered_at"}.issubset(cols)

    # Verify DiscoveryEngine records provenance EvidenceRecords for opportunity fields
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(
            200,
            text=(
                "<html><head><title>NASA Robotics & Aerospace Internship</title></head>"
                "<body><p>Paid stipend $3000/month. Deadline: January 31, 2027. "
                "Open to international students in Aerospace Engineering and Robotics.</p></body></html>"
            ),
            headers={"content-type": "text/html"},
        )

    transport = httpx.MockTransport(handler)
    with SourceManager(cfg, transport=transport, enforce_rate_limit=False, max_retries=0) as sm:
        engine = DiscoveryEngine(cfg, manager, sm)
        uni = UniversitySitesCollector(sm)
        batch = uni.collect_urls(
            [
                {
                    "title": "NASA Robotics & Aerospace Internship",
                    "url": "https://www.nasa.gov/learning-resources/internship-programs/?utm_source=test",
                    "discipline": "Aerospace Engineering",
                    "disciplines": ["Aerospace Engineering", "Robotics"],
                    "country": "United States",
                    "region": "North America",
                }
            ]
        )
        stats = PlatformRunStats(platform="university_sites")
        with manager.session_scope() as session:
            repo = Repository(session)
            for item in batch.items:
                engine._persist_artifact(repo, item, stats)
        assert stats.opportunities_added == 1

    with manager.session_scope() as session:
        repo = Repository(session)
        opps = repo.list_opportunities(discipline="Robotics")
        assert len(opps) == 1
        assert opps[0].first_discovered_at is not None
        assert opps[0].source_urls == ["https://www.nasa.gov/learning-resources/internship-programs"]
        ev_fields = {
            r.field_name
            for r in session.query(EvidenceRecord)
            .filter(EvidenceRecord.entity_type == "opportunity", EvidenceRecord.entity_id == opps[0].id)
            .all()
        }
        assert {"funding_category", "disciplines", "official_url"}.issubset(ev_fields)

    # Verify rollback and re-apply of migration 005
    rolled = rollback_migration(manager.engine, "005_m43_multidisciplinary_opportunities")
    assert rolled == "005_m43_multidisciplinary_opportunities"
    cols_after = {c["name"] for c in inspect(manager.engine).get_columns("opportunities")}
    assert "disciplines" not in cols_after
    assert "source_urls" not in cols_after
    assert "first_discovered_at" not in cols_after

    reapplied = run_migrations(manager.engine)
    assert "005_m43_multidisciplinary_opportunities" in reapplied
