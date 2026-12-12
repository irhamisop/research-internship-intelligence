"""Personal website and portfolio collector (for public researcher pages & CVs)."""

from __future__ import annotations

from urllib.parse import urlparse

import httpx

from src.collectors.base import BaseCollector, CollectedArtifact, CollectionBatch
from src.collectors.html_utils import parse_public_html
from src.discovery.query_generator import DiscoveryQuery


def normalize_portfolio_url(raw_url: str) -> str | None:
    """Validate and normalize a public personal website URL from profile metadata."""
    cleaned = raw_url.strip()
    if not cleaned:
        return None
    if not cleaned.startswith(("http://", "https://")):
        cleaned = f"https://{cleaned}"
    parsed = urlparse(cleaned)
    if not parsed.netloc or "." not in parsed.netloc:
        return None
    # Skip social logins/walled sites here; those have their own policies.
    blocked_hosts = ("linkedin.com", "facebook.com", "instagram.com", "x.com", "twitter.com")
    if any(host in parsed.netloc.lower() for host in blocked_hosts):
        return None
    return cleaned


class PortfoliosCollector(BaseCollector):
    """Fetches permitted public personal portfolios discovered via GitHub/OpenAlex or user URLs."""

    platform_key = "portfolios"

    def collect_from_urls(
        self,
        urls: list[str],
        *,
        discipline: str | None = None,
    ) -> CollectionBatch:
        if not self.source_manager.is_enabled(self.platform_key):
            return CollectionBatch(platform=self.platform_key, status="disabled")

        artifacts: list[CollectedArtifact] = []
        errors: list[str] = []

        for raw_url in urls:
            url = normalize_portfolio_url(raw_url)
            if not url or not self.source_manager.mark_seen_url(url):
                if url:
                    self.source_manager.record_deduplicated(self.platform_key)
                continue

            try:
                resp = self.source_manager.get(self.platform_key, url, check_robots=True)
            except (PermissionError, httpx.HTTPError) as exc:
                errors.append(f"{url}: {exc}")
                continue

            content_type = resp.headers.get("content-type", "").lower()
            if "html" not in content_type and "text" not in content_type:
                continue

            parsed = parse_public_html(url, resp.text)
            artifacts.append(
                CollectedArtifact(
                    platform=self.platform_key,
                    source_url=url,
                    title=parsed.title,
                    supporting_text=parsed.meta_description or parsed.clean_text[:500],
                    discipline=discipline,
                    artifact_kind="portfolio_page",
                    confidence_level="medium",
                    verification_status="self_reported",
                    canonical_key=url,
                    raw_data={
                        "page_title": parsed.title,
                        "meta_description": parsed.meta_description,
                        "headings": parsed.headings,
                        "text_excerpt": parsed.clean_text,
                        "links": parsed.links,
                    },
                )
            )

        status = "ok" if artifacts or not errors else "error"
        return CollectionBatch(
            platform=self.platform_key,
            status=status,
            status_reason="; ".join(errors[:3]) if errors else None,
            items=artifacts,
            next_page=2,
            exhausted=True,
        )

    def collect(
        self,
        query: DiscoveryQuery,
        *,
        page: int = 1,
        cursor: str | None = None,
        limit: int = 10,
    ) -> CollectionBatch:
        # Portfolios are typically discovered from GitHub owner blog links or user-supplied URLs.
        return CollectionBatch(
            platform=self.platform_key,
            status="ok",
            status_reason="No standalone portfolio URLs supplied for this query; enriched via GitHub owner blogs.",
            items=[],
            next_page=page + 1,
            exhausted=True,
        )
