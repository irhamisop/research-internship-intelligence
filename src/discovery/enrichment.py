"""Milestone 4.4 & 4.5: Official-source opportunity, laboratory, and supervisor enrichment."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import yaml
from sqlalchemy import select

from src.collectors.base import CollectedArtifact
from src.collectors.html_utils import parse_public_html
from src.config import ProjectConfig
from src.database.connection import DatabaseManager
from src.database.models import Opportunity
from src.database.repository import Repository
from src.discovery.source_manager import SourceManager, canonicalize_url
from src.extraction.evidence_extractor import build_evidence
from src.extraction.internship_extractor import (
    extract_laboratory_and_professor,
    extract_opportunity,
    extract_public_professors,
)
from src.matching.eligibility import is_opportunity_expired

_SUBPAGE_KEYWORDS = (
    "eligib",
    "apply",
    "application",
    "faq",
    "fund",
    "stipend",
    "people",
    "faculty",
    "team",
    "staff",
    "research",
)


@dataclass
class EnrichmentStats:
    """Telemetry from an opportunity enrichment pass."""

    opportunities_scanned: int = 0
    opportunities_enriched: int = 0
    subpages_fetched: int = 0
    laboratories_linked: int = 0
    professors_added_or_linked: int = 0
    evidence_added: int = 0
    expired_flagged: int = 0
    errors: list[str] = field(default_factory=list)


def _load_seed_lookup(config_dir: Path) -> dict[str, tuple[str, dict[str, Any]]]:
    seed_path = config_dir / "seed_sources.yaml"
    if not seed_path.exists():
        return {}
    raw = yaml.safe_load(seed_path.read_text(encoding="utf-8")) or {}
    lookup: dict[str, tuple[str, dict[str, Any]]] = {}
    for section, kind in (("university_programmes", "university_page"), ("laboratory_pages", "lab_page")):
        for entry in raw.get(section) or []:
            if isinstance(entry, dict) and entry.get("url"):
                lookup[canonicalize_url(str(entry["url"]))] = (kind, entry)
    return lookup


def _select_subpages(base_url: str, links: list[str], *, max_subpages: int = 2) -> list[str]:
    base_host = (urlparse(base_url).hostname or "").lower()
    base_canon = canonicalize_url(base_url)
    picked: list[str] = []
    seen = {base_canon}
    for link in links:
        parsed = urlparse(link)
        if (parsed.hostname or "").lower() != base_host:
            continue
        if any(ext in parsed.path.lower() for ext in (".pdf", ".zip", ".jpg", ".png", ".mp4")):
            continue
        canon = canonicalize_url(link)
        if canon in seen:
            continue
        low = f"{parsed.path} {parsed.query}".lower()
        if any(kw in low for kw in _SUBPAGE_KEYWORDS):
            seen.add(canon)
            picked.append(link)
        if len(picked) >= max_subpages:
            break
    return picked


class OpportunityEnrichmentService:
    """Re-fetches official pages via SourceManager to enrich stored opportunities, labs, and supervisors."""

    def __init__(
        self,
        config: ProjectConfig,
        db_manager: DatabaseManager,
        source_manager: SourceManager | None = None,
    ) -> None:
        self.config = config
        self.db_manager = db_manager
        self.owns_source_manager = source_manager is None
        self.source_manager = source_manager or SourceManager(config)
        self._seed_lookup = _load_seed_lookup(config.config_dir)

    def enrich_all(
        self,
        *,
        opportunity_ids: list[int] | None = None,
        limit: int = 50,
        max_subpages: int = 2,
    ) -> EnrichmentStats:
        stats = EnrichmentStats()
        try:
            with self.db_manager.session_scope() as session:
                repo = Repository(session)
                stmt = select(Opportunity).order_by(Opportunity.id.asc())
                if opportunity_ids:
                    stmt = stmt.where(Opportunity.id.in_(opportunity_ids))
                opportunities = list(session.scalars(stmt.limit(limit)).all())

                for opp in opportunities:
                    stats.opportunities_scanned += 1
                    self._enrich_single(repo, opp, stats, max_subpages=max_subpages)
        finally:
            if self.owns_source_manager:
                self.source_manager.close()
        return stats

    def _enrich_single(
        self,
        repo: Repository,
        opp: Opportunity,
        stats: EnrichmentStats,
        *,
        max_subpages: int,
    ) -> None:
        url = opp.official_url
        if not url:
            return

        canon = canonicalize_url(url)
        kind, seed_meta = self._seed_lookup.get(canon, ("university_page", {}))
        platform_key = "lab_sites" if kind == "lab_page" else "university_sites"
        if not self.source_manager.is_enabled(platform_key):
            platform_key = "university_sites" if self.source_manager.is_enabled("university_sites") else "lab_sites"

        try:
            resp = self.source_manager.get(platform_key, url, check_robots=True)
        except (PermissionError, httpx.HTTPError, RuntimeError) as exc:
            stats.errors.append(f"{url}: {exc}")
            # Still check deadline expiration deterministically from stored data
            if is_opportunity_expired(opp) and not opp.is_expired:
                opp.is_expired = True
                stats.expired_flagged += 1
            return

        parsed = parse_public_html(url, resp.text, max_text_chars=10000)
        combined_parts = [parsed.meta_description, parsed.clean_text]
        all_headings = list(parsed.headings)
        fetched_urls = [canon]

        for sub_url in _select_subpages(url, parsed.links, max_subpages=max_subpages):
            try:
                sub_resp = self.source_manager.get(platform_key, sub_url, check_robots=True)
                sub_parsed = parse_public_html(sub_url, sub_resp.text, max_text_chars=6000)
                stats.subpages_fetched += 1
                combined_parts.append(sub_parsed.clean_text)
                all_headings.extend(sub_parsed.headings)
                fetched_urls.append(canonicalize_url(sub_url))
            except (PermissionError, httpx.HTTPError, RuntimeError):
                continue

        combined_text = " ".join(p for p in combined_parts if p).strip()
        artifact = CollectedArtifact(
            platform=platform_key,
            source_url=url,
            title=opp.title or parsed.title,
            supporting_text=(parsed.meta_description or parsed.clean_text[:500]),
            discipline=opp.discipline,
            artifact_kind=kind,
            confidence_level="high",
            verification_status="directly_verified",
            canonical_key=canon,
            retrieved_at=datetime.now(UTC),
            raw_data={
                "seed_metadata": seed_meta,
                "page_title": parsed.title,
                "meta_description": parsed.meta_description,
                "headings": list(dict.fromkeys(all_headings))[:10],
                "text_excerpt": combined_text[:16000],
            },
        )

        enriched_opp = extract_opportunity(artifact, institution_id=opp.institution_id)
        if enriched_opp is None:
            return
        enriched_opp.source_urls = list(dict.fromkeys([*(opp.source_urls or []), *fetched_urls]))

        lab, primary_prof = extract_laboratory_and_professor(
            artifact, institution_id=opp.institution_id
        )
        saved_lab_id: int | None = opp.laboratory_id
        if lab is not None:
            saved_lab, _ = repo.upsert_laboratory(lab)
            saved_lab_id = saved_lab.id
            if opp.laboratory_id is None:
                stats.laboratories_linked += 1
            enriched_opp.laboratory_id = saved_lab_id

        extra_profs = extract_public_professors(
            combined_text,
            institution_id=opp.institution_id,
            laboratory_id=saved_lab_id,
            source_url=url,
            discipline=opp.discipline,
            research_areas=list(dict.fromkeys(all_headings))[:5],
        )
        all_profs = ([primary_prof] if primary_prof is not None else []) + extra_profs
        saved_prof_id: int | None = opp.professor_id
        for prof in all_profs:
            if prof.institution_id is None and opp.institution_id is None:
                continue
            if prof.laboratory_id is None and saved_lab_id is not None:
                prof.laboratory_id = saved_lab_id
            saved_prof, prof_created = repo.upsert_professor(prof)
            if prof_created:
                stats.professors_added_or_linked += 1
            if saved_prof_id is None:
                saved_prof_id = saved_prof.id
            repo.add_evidence_if_new(
                build_evidence(
                    entity_type="professor",
                    entity_id=saved_prof.id,
                    field_name="research_areas",
                    artifact=artifact,
                )
            )
        if saved_prof_id is not None:
            enriched_opp.professor_id = saved_prof_id

        saved_opp, _ = repo.upsert_opportunity(enriched_opp)
        if is_opportunity_expired(saved_opp) and not saved_opp.is_expired:
            saved_opp.is_expired = True
        if saved_opp.is_expired:
            stats.expired_flagged += 1
        stats.opportunities_enriched += 1

        # Record field-level evidence provenance for populated fields
        ev_fields = ["funding_category", "disciplines", "official_url"]
        if saved_opp.application_deadline:
            ev_fields.append("application_deadline")
        if saved_opp.academic_requirements:
            ev_fields.append("academic_requirements")
        if saved_opp.required_skills:
            ev_fields.append("required_skills")
        if saved_opp.open_to_international is not None:
            ev_fields.append("open_to_international")

        for field_name in ev_fields:
            _, ev_new = repo.add_evidence_if_new(
                build_evidence(
                    entity_type="opportunity",
                    entity_id=saved_opp.id,
                    field_name=field_name,
                    artifact=artifact,
                )
            )
            if ev_new:
                stats.evidence_added += 1
