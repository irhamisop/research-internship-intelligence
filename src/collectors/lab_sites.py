"""Public research laboratory website collector."""

from __future__ import annotations

from typing import Any

import httpx

from src.collectors.base import BaseCollector, CollectedArtifact, CollectionBatch
from src.collectors.html_utils import parse_public_html
from src.collectors.university_sites import _load_seed_entries
from src.discovery.query_generator import DiscoveryQuery
from src.discovery.source_manager import canonicalize_url


class LabSitesCollector(BaseCollector):
    """Collects public research lab pages, member rosters, and undergraduate research calls."""

    platform_key = "lab_sites"

    def collect_urls(
        self,
        urls: list[dict[str, Any]],
        *,
        discipline: str | None = None,
    ) -> CollectionBatch:
        if not self.source_manager.is_enabled(self.platform_key):
            return CollectionBatch(platform=self.platform_key, status="disabled")

        artifacts: list[CollectedArtifact] = []
        errors: list[str] = []

        for entry in urls:
            url = str(entry.get("url", "")).strip()
            if not url or not self.source_manager.mark_seen_url(url):
                if url:
                    self.source_manager.record_deduplicated(self.platform_key)
                continue

            try:
                resp = self.source_manager.get(self.platform_key, url, check_robots=True)
            except (PermissionError, httpx.HTTPError) as exc:
                errors.append(f"{url}: {exc}")
                continue

            parsed = parse_public_html(url, resp.text)
            supporting = parsed.meta_description or parsed.clean_text[:500]
            artifacts.append(
                CollectedArtifact(
                    platform=self.platform_key,
                    source_url=url,
                    title=entry.get("title") or parsed.title,
                    supporting_text=supporting,
                    discipline=entry.get("discipline") or discipline,
                    artifact_kind="lab_page",
                    confidence_level="high",
                    verification_status="directly_verified",
                    canonical_key=canonicalize_url(url),
                    raw_data={
                        "seed_metadata": entry,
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
        entries = _load_seed_entries(self.config.config_dir, "laboratory_pages")
        if query.discipline:
            q_disc = query.discipline.lower()
            matching = [
                e
                for e in entries
                if q_disc in " ".join([str(e.get("discipline", "")), *(str(d) for d in (e.get("disciplines") or []))]).lower()
                or "interdisciplinary" in str(e.get("discipline", "")).lower()
            ]
            if matching:
                entries = matching
        start = (max(1, page) - 1) * limit
        slice_entries = entries[start : start + limit]
        batch = self.collect_urls(slice_entries, discipline=query.discipline)
        batch.next_page = page + 1
        batch.exhausted = (start + limit) >= len(entries)
        return batch
