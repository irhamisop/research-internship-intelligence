"""Milestone 2.5 tests: candidate verification, evidence intelligence, deduplication, and Instagram."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx

from src.collectors.base import CollectedArtifact
from src.collectors.instagram import InstagramCollector, validate_instagram_url
from src.collectors.video_transcriber import TranscriptSegment, TranscriptionResult
from src.config import AppSettings, load_config
from src.database.connection import get_database_manager
from src.database.models import CandidateVerificationTier
from src.database.repository import Repository
from src.discovery.query_generator import DiscoveryQuery
from src.discovery.search_engine import DiscoveryEngine
from src.discovery.source_manager import SourceManager
from src.extraction.evidence_extractor import extract_structured_evidence_fields
from src.extraction.instagram_extractor import (
    build_opportunity_from_instagram,
    extract_instagram_intelligence,
)
from src.extraction.profile_extractor import extract_candidates_and_experiences
from src.reporting.discovery_report import render_discovery_markdown


class _FakeSTTBackend:
    name = "fake_stt"

    def transcribe(self, media_bytes: bytes, filename: str) -> TranscriptionResult:
        return TranscriptionResult(
            status="ok",
            text=(
                "Last summer I completed a 12 week research internship at ETH Zurich "
                "Autonomous Systems Lab supervised by Prof. Marco Hutter with a monthly stipend of 1800 CHF."
            ),
            segments=[
                TranscriptSegment(
                    start_seconds=0.0,
                    end_seconds=5.5,
                    text="Last summer I completed a 12 week research internship at ETH Zurich",
                )
            ],
            backend=self.name,
        )


def test_publication_author_not_assumed_internship_recipient() -> None:
    artifact = CollectedArtifact(
        platform="openalex",
        source_url="https://openalex.org/W999",
        title="Graph Neural Networks for Fluid Dynamics",
        supporting_text="Published paper in fluid dynamics using Python and PyTorch.",
        discipline="Mechanical Engineering",
        verification_status="directly_verified",
        raw_data={
            "title": "Graph Neural Networks for Fluid Dynamics",
            "publication_year": 2025,
            "abstract": "We propose a surrogate model in Python and PyTorch.",
            "authors": [
                {
                    "name": "Alex Rivera",
                    "author_position": "first",
                    "orcid": "https://orcid.org/0000-0001-2345-6789",
                    "institutions": ["TU Munich"],
                }
            ],
        },
    )
    extracted = extract_candidates_and_experiences(artifact)
    assert len(extracted) == 1
    cand, exp, _k, _u = extracted[0]
    assert cand.verification_tier == CandidateVerificationTier.RESEARCHER_WITH_PUBLICATIONS.value
    assert exp is None  # Never assume publication authors secured a research internship


def test_candidate_verification_distinguishes_confirmed_reported_current_applicant_project() -> None:
    official_art = CollectedArtifact(
        platform="university_sites",
        source_url="https://ethz.ch/fellows/jane",
        title="Jane Doe - Summer Research Fellow",
        supporting_text="Jane Doe was selected for the ETH Zurich Summer Research Fellowship.",
        verification_status="directly_verified",
        raw_data={"text_excerpt": "Jane Doe was selected for the ETH Zurich Summer Research Fellowship."},
    )
    cand_conf, exp_conf, _, _ = extract_candidates_and_experiences(official_art)[0]
    assert cand_conf.verification_tier == CandidateVerificationTier.CONFIRMED_INTERNSHIP_RECIPIENT.value
    assert exp_conf is not None
    assert exp_conf.experience_status == "confirmed"

    current_art = CollectedArtifact(
        platform="reddit",
        source_url="https://reddit.com/r/academia/1",
        title="Currently interning at CERN",
        supporting_text="I am currently working as a research intern at CERN this summer.",
        verification_status="self_reported",
        raw_data={"selftext": "Currently working as a research intern at CERN for 10 weeks."},
    )
    cand_curr, _, _, _ = extract_candidates_and_experiences(current_art)[0]
    assert cand_curr.verification_tier == CandidateVerificationTier.CURRENT_RESEARCH_INTERN.value

    applicant_art = CollectedArtifact(
        platform="reddit",
        source_url="https://reddit.com/r/GradAdmissions/2",
        title="Applying for summer research internships",
        supporting_text="I am applying for summer research internships and cold emailing professors.",
        verification_status="self_reported",
        raw_data={"selftext": "Looking for a research internship, currently interviewing."},
    )
    cand_app, exp_app, _, _ = extract_candidates_and_experiences(applicant_art)[0]
    assert cand_app.verification_tier == CandidateVerificationTier.INTERNSHIP_APPLICANT.value
    assert exp_app is None


def test_structured_evidence_fields_extraction() -> None:
    text = (
        "10 weeks summer research internship at Stanford AI Lab supervised by Prof. Jane Smith. "
        "Working on robotic manipulation. Requirements: GPA 3.7/4.0, undergraduate enrolled student. "
        "Selection includes interview, statement of purpose, and recommendation letters. "
        "Paper: https://arxiv.org/abs/2501.00001"
    )
    fields = extract_structured_evidence_fields(text)
    assert fields.duration_text == "10 weeks"
    assert fields.supervisor_name == "Jane Smith"
    assert fields.laboratory_name is not None and "Stanford AI Lab" in fields.laboratory_name
    assert "interview" in (fields.selection_process or "")
    assert "3.7/4.0" in (fields.academic_requirements or "")
    assert "https://arxiv.org/abs/2501.00001" in fields.publications


def test_instagram_url_validation_and_video_vs_caption_analysis(tmp_path) -> None:
    assert validate_instagram_url("https://www.instagram.com/reel/ABC123xyz/") is not None
    assert validate_instagram_url("https://www.instagram.com/stories/user/123/") is None
    assert validate_instagram_url("https://www.instagram.com/accounts/login/") is None

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "ig_hashtag_search" in url:
            return httpx.Response(200, json={"data": [{"id": "178415"}]})
        if "/recent_media" in url:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "ig_1",
                            "username": "robotics_student",
                            "caption": "My summer research experience! #researchinternship #robotics",
                            "media_type": "VIDEO",
                            "media_product_type": "REELS",
                            "media_url": "https://cdn.example.com/reel.mp4",
                            "permalink": "https://www.instagram.com/reel/REEL001/",
                            "timestamp": "2026-06-15T10:00:00+0000",
                        },
                        {
                            "id": "ig_2",
                            "username": "lab_official",
                            "caption": "Applications are open for our 8 weeks summer research internship at MIT CSAIL! Stipend $2000/month.",
                            "media_type": "IMAGE",
                            "media_product_type": "FEED",
                            "permalink": "https://www.instagram.com/p/POST002/",
                            "timestamp": "2026-06-16T12:00:00+0000",
                        },
                    ],
                    "paging": {"cursors": {}},
                },
            )
        if "cdn.example.com/reel.mp4" in url:
            return httpx.Response(200, content=b"fake-mp4-bytes")
        return httpx.Response(404)

    cfg = load_config(
        settings=AppSettings(
            INSTAGRAM_ACCESS_TOKEN="test_ig_token",
            INSTAGRAM_BUSINESS_ACCOUNT_ID="123456",
        )
    )
    sm = SourceManager(cfg, transport=httpx.MockTransport(handler), enforce_rate_limit=False)
    collector = InstagramCollector(sm, stt_backend=_FakeSTTBackend())
    query = DiscoveryQuery(
        query_key="ig:1",
        platform="instagram",
        discipline="Robotics",
        term="#robotics",
        query_text="robotics",
        intent="instagram_hashtag",
    )
    batch = collector.collect(query, limit=10)
    assert batch.status == "ok"
    assert len(batch.items) == 2

    reel_intel = extract_instagram_intelligence(batch.items[0])
    assert reel_intel.video_analyzed is True
    assert reel_intel.analysis_mode == "video_and_caption"
    assert reel_intel.classification == "reported_internship_experience"
    assert reel_intel.institution == "ETH Zurich"
    assert reel_intel.funding is not None and reel_intel.funding.monthly_stipend == 1800.0

    post_intel = extract_instagram_intelligence(batch.items[1])
    assert post_intel.video_analyzed is False
    assert post_intel.analysis_mode == "caption_only"
    assert post_intel.classification == "internship_announcement"
    opp = build_opportunity_from_instagram(batch.items[1], post_intel)
    assert opp is not None
    assert opp.monthly_stipend == 2000.0
    sm.close()


def test_instagram_rate_limit_and_repeated_discovery_deduplication(tmp_path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "ig_hashtag_search" in str(request.url):
            return httpx.Response(403, text="Forbidden")
        return httpx.Response(404)

    cfg = load_config(
        settings=AppSettings(
            INSTAGRAM_ACCESS_TOKEN="tok",
            INSTAGRAM_BUSINESS_ACCOUNT_ID="999",
        )
    )
    sm = SourceManager(cfg, transport=httpx.MockTransport(handler), enforce_rate_limit=False)
    collector = InstagramCollector(sm)
    q = DiscoveryQuery("ig:1", "instagram", "Physics", "#physics", "physics")
    batch = collector.collect(q)
    assert batch.status == "restricted_access"
    sm.close()

    # Repeated discovery deduplication check
    db_url = f"sqlite:///{tmp_path / 'dedup.db'}"
    db = get_database_manager(db_url)
    db.create_tables()
    with db.session_scope() as session:
        repo = Repository(session)
        _, is_new_1 = repo.record_discovered_source(
            platform="github",
            source_url="https://github.com/user/repo",
            content_hash="abc",
        )
        _, is_new_2 = repo.record_discovered_source(
            platform="github",
            source_url="https://github.com/user/repo",
            content_hash="abc",
        )
        assert is_new_1 is True
        assert is_new_2 is False
        md = render_discovery_markdown(session)
        assert "Research Internship Intelligence" in md
