"""Targeted multi-discipline, multi-platform query generator."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from src.config import DisciplineConfig, ProjectConfig


@dataclass(frozen=True)
class DiscoveryQuery:
    """Single deterministic discovery query bound to a platform and discipline."""

    query_key: str
    platform: str
    discipline: str
    term: str
    query_text: str
    intent: str = "candidate_discovery"
    subreddit: str | None = None


def make_query_key(platform: str, query_text: str, extra: str = "") -> str:
    """Build a deterministic short key for incremental checkpoint tracking."""
    digest = hashlib.sha256(f"{platform}|{query_text}|{extra}".encode("utf-8")).hexdigest()
    return f"{platform}:{digest[:16]}"


class QueryGenerator:
    """Generates hundreds of targeted queries across disciplines and platforms."""

    def __init__(self, config: ProjectConfig) -> None:
        self.config = config

    def resolve_disciplines(self, disciplines: list[str] | None = None) -> list[DisciplineConfig]:
        if not disciplines:
            return list(self.config.disciplines.disciplines)
        return [self.config.resolve_discipline(d) for d in disciplines]

    def generate_queries(
        self,
        *,
        disciplines: list[str] | None = None,
        platforms: list[str] | None = None,
        region: str | None = None,
        include_pathways: bool = True,
        max_per_platform: int | None = None,
    ) -> list[DiscoveryQuery]:
        """Generate targeted queries across selected disciplines and enabled platforms."""
        target_disciplines = self.resolve_disciplines(disciplines)
        enabled = self.config.enabled_platforms()
        target_platforms = (
            [p for p in platforms if p in enabled]
            if platforms
            else list(enabled.keys())
        )

        queries: list[DiscoveryQuery] = []
        for platform_key in target_platforms:
            platform_queries = self._build_for_platform(
                platform_key=platform_key,
                disciplines=target_disciplines,
                region=region,
                include_pathways=include_pathways,
            )
            if max_per_platform is not None:
                platform_queries = platform_queries[:max_per_platform]
            queries.extend(platform_queries)
        return queries

    def _build_for_platform(
        self,
        *,
        platform_key: str,
        disciplines: list[DisciplineConfig],
        region: str | None,
        include_pathways: bool,
    ) -> list[DiscoveryQuery]:
        terms = self.config.search_queries.internship_terms
        pathways = self.config.search_queries.pathway_keywords
        subreddits = self.config.search_queries.subreddits
        results: list[DiscoveryQuery] = []
        seen_keys: set[str] = set()

        def add(
            discipline_name: str,
            term: str,
            query_text: str,
            intent: str = "candidate_discovery",
            subreddit: str | None = None,
        ) -> None:
            key = make_query_key(platform_key, query_text, subreddit or "")
            if key in seen_keys:
                return
            seen_keys.add(key)
            results.append(
                DiscoveryQuery(
                    query_key=key,
                    platform=platform_key,
                    discipline=discipline_name,
                    term=term,
                    query_text=query_text,
                    intent=intent,
                    subreddit=subreddit,
                )
            )

        for disc in disciplines:
            region_suffix = f" {region}" if region else ""
            if platform_key == "github":
                add(
                    disc.name,
                    "Research Internship",
                    f"research intern {disc.name}{region_suffix}".strip(),
                    intent="candidate_discovery",
                )
                for term in terms:
                    q = f'"{term}" "{disc.name}"{region_suffix}'.strip()
                    add(disc.name, term, q, intent="candidate_discovery")
                for kw in disc.keywords[:2]:
                    add(
                        disc.name,
                        "Research Intern",
                        f'"research intern" {kw}{region_suffix}'.strip(),
                        intent="portfolio_discovery",
                    )

            elif platform_key in ("openalex", "crossref"):
                for term in terms[:8]:
                    q = f"{term} {disc.name}{region_suffix}".strip()
                    add(disc.name, term, q, intent="publication_discovery")
                for kw in disc.keywords[:2]:
                    add(
                        disc.name,
                        "Visiting Student Researcher",
                        f"visiting student researcher {kw}{region_suffix}".strip(),
                        intent="publication_discovery",
                    )

            elif platform_key == "reddit":
                subs = subreddits or ["GradAdmissions", "academia", "AskAcademia"]
                for sub in subs:
                    for term in terms[:5]:
                        q = f'"{term}" {disc.name}'.strip()
                        add(disc.name, term, q, intent="pathway_discovery", subreddit=sub)
                    if include_pathways:
                        for pw in pathways[:3]:
                            q = f'"{pw}" "research internship" {disc.name}'.strip()
                            add(disc.name, pw, q, intent="pathway_discovery", subreddit=sub)

            elif platform_key == "youtube":
                for term in terms[:6]:
                    q = f"{term} {disc.name} experience how I got".strip()
                    add(disc.name, term, q, intent="pathway_discovery")

            elif platform_key == "instagram":
                disc_tags = self.config.instagram.discipline_hashtags.get(disc.key, [])
                core_tags = self.config.instagram.hashtag_groups.get("core", ["researchinternship", "summerresearch"])
                for tag in [*disc_tags, *core_tags]:
                    add(disc.name, f"#{tag}", tag, intent="instagram_hashtag")

            elif platform_key in ("university_sites", "lab_sites", "portfolios"):
                for term in terms[:6]:
                    q = f'"{term}" "{disc.name}"{region_suffix}'.strip()
                    add(disc.name, term, q, intent="institutional_discovery")

            else:
                # Web search / indexed search platforms (linkedin, google_scholar, x_twitter, researchgate)
                site_hint = {
                    "linkedin": "site:linkedin.com/in",
                    "google_scholar": "site:scholar.google.com",
                    "x_twitter": "site:x.com",
                    "researchgate": "site:researchgate.net",
                }.get(platform_key, "")
                for term in terms:
                    q = f'{site_hint} "{term}" "{disc.name}"{region_suffix}'.strip()
                    add(disc.name, term, q, intent="candidate_discovery")
                    if include_pathways:
                        for pw in pathways[:2]:
                            pq = f'{site_hint} "{term}" "{disc.name}" "{pw}"{region_suffix}'.strip()
                            add(disc.name, term, pq, intent="pathway_discovery")

        return results
