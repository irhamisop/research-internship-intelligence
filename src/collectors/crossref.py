"""Crossref REST API collector for DOI metadata, affiliations, and funders."""

from __future__ import annotations

from typing import Any

import httpx
from bs4 import BeautifulSoup

from src.collectors.base import BaseCollector, CollectedArtifact, CollectionBatch
from src.discovery.query_generator import DiscoveryQuery


def _clean_jats_abstract(raw_abstract: str | None) -> str:
    if not raw_abstract:
        return ""
    return BeautifulSoup(raw_abstract, "html.parser").get_text(" ", strip=True)


class CrossrefCollector(BaseCollector):
    """Collects scholarly publication and funder records via Crossref API."""

    platform_key = "crossref"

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

        base_url = (
            self.source_manager.get_platform(self.platform_key).base_url
            or "https://api.crossref.org"
        )
        rows = min(max(1, limit), 50)
        offset = (max(1, page) - 1) * rows
        params: dict[str, object] = {
            "query": query.query_text,
            "rows": rows,
            "offset": offset,
        }
        if self.config.settings.rii_contact_email:
            params["mailto"] = self.config.settings.rii_contact_email

        try:
            resp = self.source_manager.get(
                self.platform_key,
                f"{base_url}/works",
                params=params,
                check_robots=False,
            )
            payload = resp.json()
        except httpx.HTTPError as exc:
            return CollectionBatch(
                platform=self.platform_key,
                status="error",
                status_reason=f"Crossref API request failed: {exc}",
                next_page=page,
            )

        message = payload.get("message") or {}
        items = message.get("items") or []
        total_results = int(message.get("total-results") or 0)
        artifacts: list[CollectedArtifact] = []

        for work in items:
            doi = work.get("DOI")
            source_url = work.get("URL") or (f"https://doi.org/{doi}" if doi else "")
            if not source_url or not self.source_manager.mark_seen_url(source_url):
                if source_url:
                    self.source_manager.record_deduplicated(self.platform_key)
                continue

            titles = work.get("title") or []
            title = titles[0] if titles else source_url
            abstract = _clean_jats_abstract(work.get("abstract"))

            authors_summary: list[dict[str, Any]] = []
            for author in work.get("author") or []:
                full_name = " ".join(
                    p for p in [author.get("given"), author.get("family")] if p
                ).strip()
                affs = [a.get("name") for a in (author.get("affiliation") or []) if a.get("name")]
                if full_name:
                    authors_summary.append(
                        {
                            "name": full_name,
                            "orcid": author.get("ORCID"),
                            "affiliations": affs,
                        }
                    )

            funders = [
                {
                    "name": f.get("name"),
                    "doi": f.get("DOI"),
                    "award": f.get("award") or [],
                }
                for f in (work.get("funder") or [])
                if f.get("name")
            ]

            pub_year: int | None = None
            for date_field in ("published-print", "published-online", "issued"):
                date_parts = (work.get(date_field) or {}).get("date-parts") or []
                if date_parts and date_parts[0]:
                    pub_year = int(date_parts[0][0])
                    break

            supporting_parts = [
                f"DOI Work: {title} ({pub_year or 'unknown year'})",
                f"Funders: {', '.join(f['name'] for f in funders)}" if funders else "",
                f"Abstract: {abstract[:300]}" if abstract else "",
            ]

            artifacts.append(
                CollectedArtifact(
                    platform=self.platform_key,
                    source_url=source_url,
                    title=title,
                    supporting_text=" | ".join(p for p in supporting_parts if p),
                    discipline=query.discipline,
                    artifact_kind="publication",
                    confidence_level="high",
                    verification_status="directly_verified",
                    canonical_key=f"doi:{doi}" if doi else source_url,
                    raw_data={
                        "doi": doi,
                        "title": title,
                        "publication_year": pub_year,
                        "abstract": abstract,
                        "authors": authors_summary,
                        "funders": funders,
                        "container_title": (work.get("container-title") or [None])[0],
                    },
                )
            )

        exhausted = len(items) < rows or (offset + rows) >= total_results
        return CollectionBatch(
            platform=self.platform_key,
            status="ok",
            items=artifacts,
            next_page=page + 1,
            exhausted=exhausted,
        )
