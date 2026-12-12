"""Indexed web search collector (Brave / Tavily / SerpAPI) for walled platforms."""

from __future__ import annotations

import httpx

from src.collectors.base import BaseCollector, CollectedArtifact, CollectionBatch
from src.discovery.query_generator import DiscoveryQuery


class WebSearchCollector(BaseCollector):
    """Collects public search results for indexed platforms when a search API key is configured."""

    platform_key = "linkedin"  # Overridden per target platform key when invoked

    def __init__(self, source_manager, platform_key: str = "linkedin") -> None:
        super().__init__(source_manager)
        self.platform_key = platform_key

    def _active_provider(self) -> tuple[str, str] | None:
        s = self.config.settings
        if s.brave_search_api_key.strip():
            return ("brave", s.brave_search_api_key.strip())
        if s.tavily_api_key.strip():
            return ("tavily", s.tavily_api_key.strip())
        if s.serpapi_key.strip():
            return ("serpapi", s.serpapi_key.strip())
        return None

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

        provider_info = self._active_provider()
        if provider_info is None:
            return CollectionBatch(
                platform=self.platform_key,
                status="skipped_missing_credentials",
                status_reason=(
                    f"Indexed search for '{self.platform_key}' requires BRAVE_SEARCH_API_KEY, "
                    "TAVILY_API_KEY, or SERPAPI_KEY in .env (direct scraping of walled platforms is disabled)."
                ),
                next_page=page,
                exhausted=True,
            )

        provider, api_key = provider_info
        artifacts: list[CollectedArtifact] = []
        try:
            if provider == "brave":
                resp = self.source_manager.get(
                    self.platform_key,
                    "https://api.search.brave.com/res/v1/web/search",
                    params={
                        "q": query.query_text,
                        "count": min(max(1, limit), 20),
                        "offset": max(0, page - 1),
                    },
                    headers={"X-Subscription-Token": api_key, "Accept": "application/json"},
                    check_robots=False,
                )
                results = ((resp.json().get("web") or {}).get("results")) or []
                for item in results:
                    url = item.get("url")
                    if not url or not self.source_manager.mark_seen_url(url):
                        continue
                    artifacts.append(
                        CollectedArtifact(
                            platform=self.platform_key,
                            source_url=url,
                            title=item.get("title") or url,
                            supporting_text=item.get("description") or "",
                            discipline=query.discipline,
                            artifact_kind="candidate_profile",
                            confidence_level="low",
                            verification_status="self_reported",
                            canonical_key=url,
                            raw_data=item,
                        )
                    )
            elif provider == "serpapi":
                resp = self.source_manager.get(
                    self.platform_key,
                    "https://serpapi.com/search.json",
                    params={
                        "q": query.query_text,
                        "api_key": api_key,
                        "num": min(max(1, limit), 20),
                        "start": (max(1, page) - 1) * min(max(1, limit), 20),
                    },
                    check_robots=False,
                )
                results = resp.json().get("organic_results") or []
                for item in results:
                    url = item.get("link")
                    if not url or not self.source_manager.mark_seen_url(url):
                        continue
                    artifacts.append(
                        CollectedArtifact(
                            platform=self.platform_key,
                            source_url=url,
                            title=item.get("title") or url,
                            supporting_text=item.get("snippet") or "",
                            discipline=query.discipline,
                            artifact_kind="candidate_profile",
                            confidence_level="low",
                            verification_status="self_reported",
                            canonical_key=url,
                            raw_data=item,
                        )
                    )
            else:
                # Tavily uses POST JSON API via SourceManager for rate limits & retries
                resp = self.source_manager.post(
                    self.platform_key,
                    "https://api.tavily.com/search",
                    json={
                        "api_key": api_key,
                        "query": query.query_text,
                        "max_results": min(max(1, limit), 20),
                    },
                )
                for item in resp.json().get("results") or []:
                    url = item.get("url")
                    if not url or not self.source_manager.mark_seen_url(url):
                        continue
                    artifacts.append(
                        CollectedArtifact(
                            platform=self.platform_key,
                            source_url=url,
                            title=item.get("title") or url,
                            supporting_text=item.get("content") or "",
                            discipline=query.discipline,
                            artifact_kind="candidate_profile",
                            confidence_level="low",
                            verification_status="self_reported",
                            canonical_key=url,
                            raw_data=item,
                        )
                    )
        except httpx.HTTPError as exc:
            return CollectionBatch(
                platform=self.platform_key,
                status="error",
                status_reason=f"{provider} search request failed: {exc}",
                next_page=page,
            )

        return CollectionBatch(
            platform=self.platform_key,
            status="ok",
            items=artifacts,
            next_page=page + 1,
            exhausted=len(artifacts) < limit,
        )
