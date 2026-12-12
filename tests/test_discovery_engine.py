"""Unit and integration tests for query generation, source manager, collectors, extraction, and pagination."""

from __future__ import annotations

import json
from pathlib import Path

import httpx

from src.config import AppSettings, load_config
from src.database.connection import get_database_manager
from src.database.models import FundingCategory
from src.database.repository import Repository
from src.discovery.query_generator import QueryGenerator
from src.discovery.search_engine import DiscoveryEngine
from src.discovery.source_manager import SourceManager
from src.extraction.funding_extractor import extract_funding
from src.reporting.discovery_report import render_discovery_markdown


def test_query_generator_produces_hundreds_of_targeted_queries() -> None:
    cfg = load_config()
    gen = QueryGenerator(cfg)
    queries = gen.generate_queries()
    assert len(queries) >= 200
    disciplines_seen = {q.discipline for q in queries}
    assert "Robotics" in disciplines_seen
    assert "Biotechnology" in disciplines_seen

    custom_queries = gen.generate_queries(
        disciplines=["Quantum Photonics"],
        platforms=["github", "openalex"],
    )
    assert len(custom_queries) > 10
    assert all(q.discipline == "Quantum Photonics" for q in custom_queries)
    assert {q.platform for q in custom_queries} == {"github", "openalex"}


def test_funding_extractor_categories_a_through_g() -> None:
    assert (
        extract_funding(
            "Fully funded summer fellowship: USD 2500 per month stipend, accommodation provided, "
            "international flights covered, and no programme fee."
        ).funding_category
        == FundingCategory.A
    )
    assert (
        extract_funding(
            "Funded research placement offering EUR 1,200/month stipend and housing provided."
        ).funding_category
        == FundingCategory.B
    )
    assert extract_funding("Travel allowance and flight reimbursement only.").funding_category == FundingCategory.C
    assert extract_funding("Paid internship at CHF 1800 per month.").funding_category == FundingCategory.D
    assert extract_funding("Unpaid internship with accommodation provided.").funding_category == FundingCategory.E
    assert extract_funding("Unpaid volunteer position with no financial support.").funding_category == FundingCategory.F
    assert extract_funding("Prestigious research opportunity in Europe.").funding_category == FundingCategory.G


def test_source_manager_retries_and_robots_blocking() -> None:
    cfg = load_config()
    attempts = {"api": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private/\nAllow: /public/\n")
        if request.url.path == "/public/page":
            return httpx.Response(200, text="<html><title>Public Lab</title></html>")
        if request.url.path == "/retry-test":
            attempts["api"] += 1
            if attempts["api"] < 2:
                return httpx.Response(429, headers={"Retry-After": "0"}, text="rate limited")
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    with SourceManager(
        cfg, transport=transport, enforce_rate_limit=False, backoff_base_seconds=0.01
    ) as sm:
        resp = sm.get("github", "https://api.github.com/retry-test", check_robots=False)
        assert resp.json() == {"ok": True}
        assert sm.metrics["github"].retries == 1

        ok_page = sm.get("university_sites", "https://example.edu/public/page", check_robots=True)
        assert ok_page.status_code == 200

        blocked = False
        try:
            sm.get("university_sites", "https://example.edu/private/secret", check_robots=True)
        except PermissionError:
            blocked = True
        assert blocked is True
        assert sm.metrics["university_sites"].robots_blocked == 1


def test_end_to_end_mocked_discovery_pagination_and_deduplication(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'discovery_test.db'}"
    cfg = load_config(
        settings=AppSettings(
            RII_DATABASE_URL=db_url,
            YOUTUBE_API_KEY="fake-yt-key",
            BRAVE_SEARCH_API_KEY="fake-brave-key",
        )
    )
    db = get_database_manager(db_url)
    db.create_tables()

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        path = request.url.path

        if path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")

        if host == "api.github.com" and path == "/search/repositories":
            page = int(request.url.params.get("page", "1"))
            items = (
                [
                    {
                        "id": 100 + page,
                        "full_name": f"researcher{page}/robotics-summer-intern",
                        "html_url": f"https://github.com/researcher{page}/robotics-summer-intern",
                        "description": "Summer research intern project in ROS2 and Python.",
                        "language": "Python",
                        "topics": ["robotics", "ros2"],
                        "stargazers_count": 12,
                        "owner": {
                            "login": f"researcher{page}",
                            "html_url": f"https://github.com/researcher{page}",
                        },
                    }
                ]
                if page <= 2
                else []
            )
            return httpx.Response(200, json={"total_count": 2, "items": items})

        if host == "api.github.com" and path.startswith("/users/"):
            login = path.rsplit("/", 1)[-1]
            return httpx.Response(
                200,
                json={
                    "login": login,
                    "name": f"Researcher {login}",
                    "bio": "Undergraduate research intern working on autonomous systems.",
                    "company": "Example Robotics University",
                    "location": "Canada",
                    "blog": f"https://{login}.example.org",
                },
            )

        if host.endswith(".example.org"):
            return httpx.Response(
                200,
                headers={"content-type": "text/html"},
                text=(
                    "<html><head><title>Research Portfolio</title></head>"
                    "<body><h1>Research Experience</h1>"
                    "<p>Cold emailed professor after building a PyTorch SLAM demo. "
                    "Contact private@example.org</p></body></html>"
                ),
            )

        if host == "api.openalex.org" and path == "/works":
            return httpx.Response(
                200,
                json={
                    "meta": {"count": 1},
                    "results": [
                        {
                            "id": "https://openalex.org/W12345",
                            "doi": "https://doi.org/10.1000/test-robotics",
                            "display_name": "Autonomous Manipulation by Visiting Student Researchers",
                            "publication_year": 2025,
                            "abstract_inverted_index": {"Robotics": [0], "internship": [1], "study.": [2]},
                            "authorships": [
                                {
                                    "author_position": "first",
                                    "author": {
                                        "id": "https://openalex.org/A999",
                                        "display_name": "Visiting Author",
                                        "orcid": "https://orcid.org/0000-0000-0000-0001",
                                    },
                                    "institutions": [
                                        {
                                            "id": "https://openalex.org/I111",
                                            "display_name": "Example Polytechnique",
                                            "country_code": "CH",
                                            "type": "education",
                                        }
                                    ],
                                }
                            ],
                            "grants": [{"funder_display_name": "Swiss Research Foundation"}],
                        }
                    ],
                },
            )

        if host == "api.crossref.org" and path == "/works":
            return httpx.Response(
                200,
                json={
                    "message": {
                        "total-results": 1,
                        "items": [
                            {
                                "DOI": "10.1000/crossref-demo",
                                "URL": "https://doi.org/10.1000/crossref-demo",
                                "title": ["Undergraduate Research in Control Systems"],
                                "abstract": "<jats:p>Experimental robotics benchmark.</jats:p>",
                                "published-print": {"date-parts": [[2024]]},
                                "author": [
                                    {
                                        "given": "Sample",
                                        "family": "Scholar",
                                        "affiliation": [{"name": "Example Tech"}],
                                    }
                                ],
                                "funder": [{"name": "National Science Foundation"}],
                            }
                        ],
                    }
                },
            )

        if host == "www.reddit.com":
            after_param = request.url.params.get("after")
            post_id = "p2" if after_param == "t3_page1" else "p1"
            next_after = None if after_param == "t3_page1" else "t3_page1"
            return httpx.Response(
                200,
                json={
                    "data": {
                        "after": next_after,
                        "children": [
                            {
                                "data": {
                                    "id": post_id,
                                    "subreddit": "GradAdmissions",
                                    "author": "anon_student",
                                    "title": f"How I got a funded robotics research internship ({post_id})",
                                    "selftext": "I sent a cold email with my C++ and ROS2 GitHub projects.",
                                    "permalink": f"/r/GradAdmissions/comments/{post_id}/story/",
                                }
                            }
                        ],
                    }
                },
            )

        if host == "www.googleapis.com" and path == "/youtube/v3/search":
            return httpx.Response(
                200,
                json={
                    "nextPageToken": None,
                    "items": [
                        {
                            "id": {"videoId": "vid123"},
                            "snippet": {
                                "title": "How I landed a Summer Research Fellowship",
                                "description": "Breakdown of my cold emails and portfolio.",
                                "channelTitle": "Research Channel",
                            },
                        }
                    ],
                },
            )

        if host == "api.search.brave.com":
            return httpx.Response(
                200,
                json={
                    "web": {
                        "results": [
                            {
                                "url": "https://linkedin.com/in/sample-indexed",
                                "title": "Sample Indexed Researcher",
                                "description": "Undergraduate Research Intern at Example Lab",
                            }
                        ]
                    }
                },
            )

        # Public university & lab seed pages
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text=(
                "<html><head><title>Summer Research Fellowship</title></head>"
                "<body><h1>Summer Research Fellowship</h1>"
                "<p>Open to international students worldwide. On-site programme offering "
                "CHF 2000 per month stipend, accommodation provided, travel covered, "
                "and no programme fee.</p></body></html>"
            ),
        )

    transport = httpx.MockTransport(handler)
    sm = SourceManager(cfg, transport=transport, enforce_rate_limit=False)
    engine = DiscoveryEngine(cfg, db, source_manager=sm)

    run1 = engine.run(
        disciplines=["Robotics"],
        platforms=[
            "github",
            "openalex",
            "crossref",
            "reddit",
            "youtube",
            "university_sites",
            "lab_sites",
            "linkedin",
        ],
        per_query_limit=1,
        max_queries_per_platform=1,
    )
    assert run1.platforms["github"].new_sources == 1
    assert run1.platforms["openalex"].new_sources == 1
    assert run1.platforms["crossref"].new_sources == 1
    assert run1.platforms["reddit"].new_sources == 1
    assert run1.platforms["youtube"].new_sources == 1
    assert run1.platforms["university_sites"].new_sources == 1
    assert run1.platforms["lab_sites"].new_sources == 1
    assert run1.platforms["linkedin"].new_sources == 1
    assert run1.platforms["portfolios"].new_sources == 1

    # Second run resumes pagination on GitHub (page 2) and Reddit (after=t3_page1) without duplicates!
    run2 = engine.run(
        disciplines=["Robotics"],
        platforms=["github", "reddit"],
        per_query_limit=1,
        max_queries_per_platform=1,
    )
    assert run2.platforms["github"].new_sources == 1
    assert run2.platforms["reddit"].new_sources == 1
    assert run2.platforms["github"].duplicates_skipped == 0

    with db.session_scope() as session:
        repo = Repository(session)
        counts = repo.get_counts()
        assert counts["discovered_sources"] >= 10
        assert counts["candidates"] >= 5
        assert counts["institutions"] >= 2
        assert counts["opportunities"] >= 2
        assert counts["evidence_records"] >= 8

        # Confirm email redaction in sanitized portfolio HTML payloads (1 from run1, 1 from run2)
        portfolio_sources = repo.list_discovered_sources(platform="portfolios")
        assert len(portfolio_sources) == 2
        assert "private@example.org" not in json.dumps(portfolio_sources[0].raw_payload)

        # Confirm Markdown report renders real retrieved records
        md = render_discovery_markdown(session)
        assert "Sample Discovered Sources" in md
        assert "Example Polytechnique" in md

    sm.close()


def test_youtube_skips_cleanly_without_api_key(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'yt_skip.db'}"
    cfg = load_config(settings=AppSettings(RII_DATABASE_URL=db_url, YOUTUBE_API_KEY=""))
    db = get_database_manager(db_url)
    db.create_tables()

    sm = SourceManager(cfg, transport=httpx.MockTransport(lambda _r: httpx.Response(500)))
    engine = DiscoveryEngine(cfg, db, source_manager=sm)
    summary = engine.run(disciplines=["Robotics"], platforms=["youtube"], max_queries_per_platform=1)
    sm.close()

    assert summary.platforms["youtube"].status == "skipped_missing_credentials"
    assert "YOUTUBE_API_KEY" in (summary.platforms["youtube"].status_reason or "")
