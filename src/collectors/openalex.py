"""OpenAlex REST API collector for scholarly works, authors, institutions, and grants."""

from __future__ import annotations

from typing import Any

import httpx

from src.collectors.base import BaseCollector, CollectedArtifact, CollectionBatch
from src.discovery.query_generator import DiscoveryQuery


def reconstruct_openalex_abstract(inverted_index: dict[str, list[int]] | None) -> str:
    """Rebuild plain abstract text from OpenAlex abstract_inverted_index."""
    if not inverted_index:
        return ""
    positions: dict[int, str] = {}
    for word, indices in inverted_index.items():
        for idx in indices:
            positions[idx] = word
    if not positions:
        return ""
    return " ".join(positions[i] for i in sorted(positions.keys()))


class OpenAlexCollector(BaseCollector):
    """Collects works, authors, affiliations, and grant metadata from OpenAlex."""

    platform_key = "openalex"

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
            or "https://api.openalex.org"
        )
        per_page = min(max(1, limit), 50)
        params: dict[str, object] = {
            "search": query.query_text,
            "per-page": per_page,
            "page": page,
        }
        if self.config.settings.rii_contact_email:
            params["mailto"] = self.config.settings.rii_contact_email
        if self.config.settings.openalex_api_key:
            params["api_key"] = self.config.settings.openalex_api_key

        try:
            resp = self.source_manager.get(
                self.platform_key,
                f"{base_url}/works",
                params=params,
                check_robots=False,
            )
            payload = resp.json()
        except httpx.HTTPError as exc:
            hint = ""
            if "429" in str(exc) and not self.config.settings.openalex_api_key:
                hint = " (OpenAlex now enforces rate limits/API keys for search; configure free OPENALEX_API_KEY in .env)"
            return CollectionBatch(
                platform=self.platform_key,
                status="error",
                status_reason=f"OpenAlex API request failed: {exc}{hint}",
                next_page=page,
            )

        results = payload.get("results") or []
        meta = payload.get("meta") or {}
        total_count = int(meta.get("count") or 0)
        artifacts: list[CollectedArtifact] = []

        for work in results:
            source_url = work.get("doi") or work.get("id")
            if not source_url or not self.source_manager.mark_seen_url(source_url):
                if source_url:
                    self.source_manager.record_deduplicated(self.platform_key)
                continue

            title = work.get("display_name") or work.get("title") or source_url
            abstract = reconstruct_openalex_abstract(work.get("abstract_inverted_index"))
            authorships = work.get("authorships") or []
            grants = work.get("grants") or []

            authors_summary: list[dict[str, Any]] = []
            institutions_summary: list[dict[str, Any]] = []
            for auth in authorships:
                author = auth.get("author") or {}
                insts = auth.get("institutions") or []
                raw_affs = auth.get("raw_affiliation_strings") or []
                inst_names = [i.get("display_name") for i in insts if i.get("display_name")]
                authors_summary.append(
                    {
                        "name": author.get("display_name"),
                        "openalex_id": author.get("id"),
                        "orcid": author.get("orcid"),
                        "author_position": auth.get("author_position"),
                        "institutions": inst_names,
                        "raw_affiliations": raw_affs,
                    }
                )
                for inst in insts:
                    if inst.get("display_name"):
                        institutions_summary.append(
                            {
                                "name": inst.get("display_name"),
                                "country_code": inst.get("country_code"),
                                "type": inst.get("type"),
                                "ror": inst.get("ror"),
                                "openalex_id": inst.get("id"),
                            }
                        )

            funder_names = [g.get("funder_display_name") for g in grants if g.get("funder_display_name")]
            supporting_parts = [
                f"Work: {title} ({work.get('publication_year') or 'unknown year'})",
                f"Institutions: {', '.join(dict.fromkeys(i['name'] for i in institutions_summary[:4]))}"
                if institutions_summary
                else "",
                f"Funders: {', '.join(dict.fromkeys(funder_names))}" if funder_names else "",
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
                    canonical_key=work.get("id") or source_url,
                    raw_data={
                        "openalex_id": work.get("id"),
                        "doi": work.get("doi"),
                        "title": title,
                        "publication_year": work.get("publication_year"),
                        "abstract": abstract,
                        "authors": authors_summary,
                        "institutions": institutions_summary,
                        "grants": grants,
                        "topics": [
                            t.get("display_name")
                            for t in (work.get("topics") or [])
                            if t.get("display_name")
                        ],
                    },
                )
            )

        exhausted = len(results) < per_page or (page * per_page) >= total_count
        return CollectionBatch(
            platform=self.platform_key,
            status="ok",
            items=artifacts,
            next_page=page + 1,
            exhausted=exhausted,
        )
