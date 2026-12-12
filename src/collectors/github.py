"""GitHub REST API collector for public research portfolios, repositories, and profiles."""

from __future__ import annotations

from typing import Any

import httpx

from src.collectors.base import BaseCollector, CollectedArtifact, CollectionBatch
from src.discovery.query_generator import DiscoveryQuery


class GitHubCollector(BaseCollector):
    """Collects public research internship portfolios and user profiles via GitHub REST API."""

    platform_key = "github"

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/vnd.github+json"}
        token = self.config.settings.github_token.strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def _fetch_user_profile(self, login: str) -> dict[str, Any]:
        base_url = self.source_manager.get_platform(self.platform_key).base_url or "https://api.github.com"
        try:
            resp = self.source_manager.get(
                self.platform_key,
                f"{base_url}/users/{login}",
                headers=self._headers(),
                check_robots=False,
            )
            data = resp.json()
            return data if isinstance(data, dict) else {}
        except (httpx.HTTPError, ValueError):
            return {}

    def collect(
        self,
        query: DiscoveryQuery,
        *,
        page: int = 1,
        cursor: str | None = None,
        limit: int = 10,
    ) -> CollectionBatch:
        if not self.source_manager.is_enabled(self.platform_key):
            return CollectionBatch(platform=self.platform_key, status="disabled")

        base_url = self.source_manager.get_platform(self.platform_key).base_url or "https://api.github.com"
        per_page = min(max(1, limit), 30)

        try:
            resp = self.source_manager.get(
                self.platform_key,
                f"{base_url}/search/repositories",
                params={
                    "q": query.query_text,
                    "sort": "stars",
                    "order": "desc",
                    "per_page": per_page,
                    "page": page,
                },
                headers=self._headers(),
                check_robots=False,
            )
            payload = resp.json()
        except httpx.HTTPError as exc:
            return CollectionBatch(
                platform=self.platform_key,
                status="error",
                status_reason=f"GitHub API request failed: {exc}",
                next_page=page,
            )

        raw_items = payload.get("items") or []
        total_count = int(payload.get("total_count") or 0)
        artifacts: list[CollectedArtifact] = []
        enriched_users: dict[str, dict[str, Any]] = {}

        for repo in raw_items:
            html_url = repo.get("html_url")
            if not html_url or not self.source_manager.mark_seen_url(html_url):
                if html_url:
                    self.source_manager.record_deduplicated(self.platform_key)
                continue

            owner = repo.get("owner") or {}
            login = owner.get("login", "")
            user_details: dict[str, Any] = {}
            if login and len(enriched_users) < 5:
                if login not in enriched_users:
                    enriched_users[login] = self._fetch_user_profile(login)
                user_details = enriched_users[login]

            description = repo.get("description") or ""
            topics = repo.get("topics") or []
            language = repo.get("language")
            bio = user_details.get("bio") or ""
            company = user_details.get("company") or ""
            location = user_details.get("location") or ""
            blog = user_details.get("blog") or ""

            supporting_parts = [
                f"Repository: {repo.get('full_name')}",
                f"Description: {description}" if description else "",
                f"Language: {language}" if language else "",
                f"Topics: {', '.join(topics)}" if topics else "",
                f"Owner bio: {bio}" if bio else "",
                f"Owner affiliation: {company}" if company else "",
            ]
            supporting_text = " | ".join(part for part in supporting_parts if part)

            artifacts.append(
                CollectedArtifact(
                    platform=self.platform_key,
                    source_url=html_url,
                    title=repo.get("full_name") or html_url,
                    supporting_text=supporting_text,
                    discipline=query.discipline,
                    artifact_kind="candidate_profile",
                    confidence_level="medium",
                    verification_status="self_reported",
                    canonical_key=f"github:{repo.get('id', html_url)}",
                    raw_data={
                        "repository": {
                            "full_name": repo.get("full_name"),
                            "html_url": html_url,
                            "description": description,
                            "language": language,
                            "topics": topics,
                            "stargazers_count": repo.get("stargazers_count", 0),
                            "created_at": repo.get("created_at"),
                            "updated_at": repo.get("updated_at"),
                        },
                        "owner": {
                            "login": login,
                            "html_url": owner.get("html_url"),
                            "name": user_details.get("name") or login,
                            "bio": bio,
                            "company": company,
                            "location": location,
                            "blog": blog,
                        },
                    },
                )
            )

        exhausted = len(raw_items) < per_page or (page * per_page) >= min(total_count, 1000)
        return CollectionBatch(
            platform=self.platform_key,
            status="ok",
            items=artifacts,
            next_page=page + 1,
            exhausted=exhausted,
        )
