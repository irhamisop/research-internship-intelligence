"""Discovery engine orchestrating query generation, paginated collection, extraction, and DB storage."""

from __future__ import annotations

from dataclasses import dataclass, field

from src.collectors.base import BaseCollector, CollectedArtifact, CollectionBatch
from src.collectors.crossref import CrossrefCollector
from src.collectors.github import GitHubCollector
from src.collectors.instagram import InstagramCollector, validate_instagram_url
from src.collectors.lab_sites import LabSitesCollector
from src.collectors.openalex import OpenAlexCollector
from src.collectors.portfolios import PortfoliosCollector
from src.collectors.reddit import RedditCollector
from src.collectors.university_sites import UniversitySitesCollector
from src.collectors.video_transcriber import SpeechToTextBackend
from src.collectors.web_search import WebSearchCollector
from src.collectors.youtube import YouTubeCollector
from src.config import ProjectConfig
from src.database.connection import DatabaseManager
from src.database.models import CandidateProfile, Institution
from src.database.repository import Repository
from src.discovery.query_generator import QueryGenerator
from src.discovery.source_manager import SourceManager, content_sha256
from src.extraction.evidence_extractor import build_evidence
from src.extraction.instagram_extractor import (
    build_opportunity_from_instagram,
    cross_reference_instagram_findings,
    extract_instagram_intelligence,
)
from src.extraction.internship_extractor import (
    extract_institutions,
    extract_laboratory_and_professor,
    extract_opportunity,
)
from src.extraction.profile_extractor import extract_candidates_and_experiences


@dataclass
class PlatformRunStats:
    """Summary of one platform's activity during a discovery run."""

    platform: str
    status: str = "ok"
    status_reason: str | None = None
    queries_executed: int = 0
    raw_items: int = 0
    new_sources: int = 0
    duplicates_skipped: int = 0
    candidates_added: int = 0
    experiences_added: int = 0
    institutions_added: int = 0
    opportunities_added: int = 0
    evidence_added: int = 0


@dataclass
class DiscoveryRunSummary:
    """Full summary returned after running DiscoveryEngine.run()."""

    platforms: dict[str, PlatformRunStats] = field(default_factory=dict)

    @property
    def total_new_sources(self) -> int:
        return sum(p.new_sources for p in self.platforms.values())

    @property
    def total_candidates(self) -> int:
        return sum(p.candidates_added for p in self.platforms.values())


class DiscoveryEngine:
    """Coordinates Milestone 2 end-to-end discovery, extraction, and incremental persistence."""

    def __init__(
        self,
        config: ProjectConfig,
        db_manager: DatabaseManager,
        source_manager: SourceManager | None = None,
        stt_backend: SpeechToTextBackend | None = None,
    ) -> None:
        self.config = config
        self.db_manager = db_manager
        self.owns_source_manager = source_manager is None
        self.source_manager = source_manager or SourceManager(config)
        self.stt_backend = stt_backend
        self.query_generator = QueryGenerator(config)

    def _build_collectors(self) -> dict[str, BaseCollector]:
        return {
            "github": GitHubCollector(self.source_manager),
            "openalex": OpenAlexCollector(self.source_manager),
            "crossref": CrossrefCollector(self.source_manager),
            "reddit": RedditCollector(self.source_manager),
            "youtube": YouTubeCollector(self.source_manager),
            "instagram": InstagramCollector(self.source_manager, stt_backend=self.stt_backend),
            "university_sites": UniversitySitesCollector(self.source_manager),
            "lab_sites": LabSitesCollector(self.source_manager),
            "portfolios": PortfoliosCollector(self.source_manager),
            "linkedin": WebSearchCollector(self.source_manager, "linkedin"),
            "google_scholar": WebSearchCollector(self.source_manager, "google_scholar"),
            "x_twitter": WebSearchCollector(self.source_manager, "x_twitter"),
            "researchgate": WebSearchCollector(self.source_manager, "researchgate"),
        }

    def run(
        self,
        *,
        disciplines: list[str] | None = None,
        platforms: list[str] | None = None,
        region: str | None = None,
        per_query_limit: int = 10,
        max_queries_per_platform: int = 2,
        portfolio_urls: list[str] | None = None,
        reset_checkpoints: bool = False,
    ) -> DiscoveryRunSummary:
        """Execute paginated, incremental discovery across enabled platforms."""
        summary = DiscoveryRunSummary()
        collectors = self._build_collectors()
        queries = self.query_generator.generate_queries(
            disciplines=disciplines,
            platforms=platforms,
            region=region,
            max_per_platform=max_queries_per_platform,
        )

        default_disc = disciplines[0] if disciplines else None
        instagram_urls = [u for u in (portfolio_urls or []) if validate_instagram_url(u) is not None]
        discovered_portfolio_urls: list[tuple[str, str | None]] = [
            (u, default_disc) for u in (portfolio_urls or []) if validate_instagram_url(u) is None
        ]

        try:
            with self.db_manager.session_scope() as session:
                repo = Repository(session)

                for query in queries:
                    collector = collectors.get(query.platform)
                    if collector is None:
                        continue
                    stats = summary.platforms.setdefault(
                        query.platform, PlatformRunStats(platform=query.platform)
                    )

                    checkpoint = repo.get_or_create_checkpoint(
                        query.platform, query.query_key, query.query_text
                    )
                    if reset_checkpoints:
                        checkpoint.next_page = 1
                        checkpoint.next_cursor = None
                        checkpoint.exhausted = False

                    if checkpoint.exhausted:
                        continue

                    batch: CollectionBatch = collector.collect(
                        query,
                        page=checkpoint.next_page,
                        cursor=checkpoint.next_cursor,
                        limit=per_query_limit,
                    )
                    stats.queries_executed += 1
                    stats.status = batch.status
                    if batch.status_reason:
                        stats.status_reason = batch.status_reason

                    checkpoint.next_page = batch.next_page
                    checkpoint.next_cursor = batch.next_cursor
                    checkpoint.exhausted = batch.exhausted
                    checkpoint.last_status = batch.status
                    checkpoint.last_error = batch.status_reason

                    if batch.status in ("skipped_missing_credentials", "disabled"):
                        # Mark exhausted for this run config so we don't spin through remaining queries.
                        checkpoint.exhausted = True
                        continue

                    for artifact in batch.items:
                        stats.raw_items += 1
                        self._persist_artifact(repo, artifact, stats)
                        if artifact.platform == "github":
                            blog = (artifact.raw_data.get("owner") or {}).get("blog")
                            if blog:
                                discovered_portfolio_urls.append((blog, artifact.discipline))

                    checkpoint.total_fetched += len(batch.items)

                # Process user-supplied public Instagram URLs when provided
                if instagram_urls and self.source_manager.is_enabled("instagram"):
                    ig_collector = collectors["instagram"]
                    assert isinstance(ig_collector, InstagramCollector)
                    ig_stats = summary.platforms.setdefault(
                        "instagram", PlatformRunStats(platform="instagram")
                    )
                    ig_batch = ig_collector.collect_urls(instagram_urls, discipline=default_disc)
                    ig_stats.queries_executed += 1
                    ig_stats.status = ig_batch.status
                    if ig_batch.status_reason:
                        ig_stats.status_reason = ig_batch.status_reason
                    for artifact in ig_batch.items:
                        ig_stats.raw_items += 1
                        self._persist_artifact(repo, artifact, ig_stats)

                # Enrich discovered personal websites/portfolios when portfolios collector is enabled
                if discovered_portfolio_urls and self.source_manager.is_enabled("portfolios"):
                    p_collector = collectors["portfolios"]
                    assert isinstance(p_collector, PortfoliosCollector)
                    p_stats = summary.platforms.setdefault(
                        "portfolios", PlatformRunStats(platform="portfolios")
                    )
                    urls_only = [u for u, _ in discovered_portfolio_urls[:10]]
                    p_batch = p_collector.collect_from_urls(
                        urls_only,
                        discipline=discovered_portfolio_urls[0][1],
                    )
                    p_stats.queries_executed += 1
                    p_stats.status = p_batch.status
                    if p_batch.status_reason:
                        p_stats.status_reason = p_batch.status_reason
                    for artifact in p_batch.items:
                        p_stats.raw_items += 1
                        self._persist_artifact(repo, artifact, p_stats)
        finally:
            if self.owns_source_manager:
                self.source_manager.close()

        return summary

    def _persist_artifact(
        self,
        repo: Repository,
        artifact: CollectedArtifact,
        stats: PlatformRunStats,
    ) -> None:
        if artifact.platform == "instagram":
            self._persist_instagram_artifact(repo, artifact, stats)
            return

        _, is_new_source = repo.record_discovered_source(
            platform=artifact.platform,
            source_url=artifact.source_url,
            content_hash=content_sha256(artifact.supporting_text),
            title=artifact.title,
            canonical_key=artifact.canonical_key,
            raw_payload=artifact.raw_data,
        )
        if not is_new_source:
            stats.duplicates_skipped += 1
            return
        stats.new_sources += 1

        # 1. Extract and upsert institutions
        first_inst_id: int | None = None
        for inst in extract_institutions(artifact):
            saved_inst, created = repo.upsert_institution(inst)
            if first_inst_id is None:
                first_inst_id = saved_inst.id
            if created:
                stats.institutions_added += 1
            _, ev_new = repo.add_evidence_if_new(
                build_evidence(
                    entity_type="institution",
                    entity_id=saved_inst.id,
                    field_name="name",
                    artifact=artifact,
                )
            )
            if ev_new:
                stats.evidence_added += 1

        # 2. Extract and upsert laboratory & professor (only when explicit evidence exists)
        saved_lab_id: int | None = None
        saved_prof_id: int | None = None
        lab, prof = extract_laboratory_and_professor(artifact, institution_id=first_inst_id)
        if lab is not None:
            saved_lab, _ = repo.upsert_laboratory(lab)
            saved_lab_id = saved_lab.id
            if prof is not None:
                prof.laboratory_id = saved_lab.id
        if prof is not None:
            saved_prof, _ = repo.upsert_professor(prof)
            saved_prof_id = saved_prof.id
            repo.add_evidence_if_new(
                build_evidence(
                    entity_type="professor",
                    entity_id=saved_prof.id,
                    field_name="research_areas",
                    artifact=artifact,
                )
            )

        # 3. Extract and upsert opportunities (with Funding A-G classification)
        opp = extract_opportunity(artifact, institution_id=first_inst_id)
        if opp is not None:
            if opp.laboratory_id is None and saved_lab_id is not None:
                opp.laboratory_id = saved_lab_id
            if opp.professor_id is None and saved_prof_id is not None:
                opp.professor_id = saved_prof_id
            saved_opp, opp_created = repo.upsert_opportunity(opp)
            if opp_created:
                stats.opportunities_added += 1
            for field_name in ("funding_category", "disciplines", "official_url"):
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

        # 3. Extract and upsert candidate profiles + research experiences
        for candidate, exp, link_key, link_url in extract_candidates_and_experiences(artifact):
            saved_cand, cand_created = repo.upsert_candidate(
                candidate,
                primary_link_key=link_key,
                primary_link_url=link_url,
            )
            if cand_created:
                stats.candidates_added += 1
            _, ev_new = repo.add_evidence_if_new(
                build_evidence(
                    entity_type="candidate",
                    entity_id=saved_cand.id,
                    field_name="profile",
                    artifact=artifact,
                )
            )
            if ev_new:
                stats.evidence_added += 1

            if exp is not None:
                exp.candidate_id = saved_cand.id
                saved_exp, exp_created = repo.add_experience_if_new(exp)
                if exp_created:
                    stats.experiences_added += 1
                _, ev_new = repo.add_evidence_if_new(
                    build_evidence(
                        entity_type="experience",
                        entity_id=saved_exp.id,
                        field_name="internship_title",
                        artifact=artifact,
                    )
                )
                if ev_new:
                    stats.evidence_added += 1

    def _persist_instagram_artifact(
        self,
        repo: Repository,
        artifact: CollectedArtifact,
        stats: PlatformRunStats,
    ) -> None:
        intel = extract_instagram_intelligence(artifact)
        username = artifact.raw_data.get("username")
        cross_reference_instagram_findings(repo.session, intel, username=username)
        artifact.raw_data["intelligence"] = intel.to_dict()

        saved_source, is_new_source = repo.record_discovered_source(
            platform="instagram",
            source_url=artifact.source_url,
            content_hash=content_sha256(artifact.supporting_text),
            title=artifact.title,
            canonical_key=artifact.canonical_key,
            raw_payload=artifact.raw_data,
        )
        if not is_new_source:
            stats.duplicates_skipped += 1
            return
        stats.new_sources += 1

        snippet = "; ".join(intel.evidence_snippets[:3]) or artifact.supporting_text
        _, ev_new = repo.add_evidence_if_new(
            build_evidence(
                entity_type="discovered_source",
                entity_id=saved_source.id,
                field_name="instagram_intelligence",
                artifact=artifact,
                supporting_text=snippet,
                confidence_override=intel.confidence_level.value,
                verification_override="self_reported",
            )
        )
        if ev_new:
            stats.evidence_added += 1

        if intel.classification == "irrelevant_content":
            return

        inst_id: int | None = None
        if intel.institution:
            saved_inst, inst_created = repo.upsert_institution(
                Institution(
                    name=intel.institution,
                    institution_type="university",
                    country=intel.country,
                    specialisations=[intel.discipline] if intel.discipline else [],
                )
            )
            inst_id = saved_inst.id
            if inst_created:
                stats.institutions_added += 1

        opp = build_opportunity_from_instagram(artifact, intel, institution_id=inst_id)
        if opp is not None:
            saved_opp, opp_created = repo.upsert_opportunity(opp)
            if opp_created:
                stats.opportunities_added += 1
            _, ev_opp = repo.add_evidence_if_new(
                build_evidence(
                    entity_type="opportunity",
                    entity_id=saved_opp.id,
                    field_name="funding_category",
                    artifact=artifact,
                    supporting_text=snippet,
                    confidence_override=intel.confidence_level.value,
                    verification_override="self_reported",
                )
            )
            if ev_opp:
                stats.evidence_added += 1

        # Only create a separate self-reported CandidateProfile when a specific placement/institution
        # is reported; never merge into existing profiles without verified cross-platform evidence.
        if (
            intel.classification in ("reported_internship_experience", "application_experience")
            and intel.institution
        ):
            tier = (
                "current_research_intern"
                if intel.experience_stage == "ongoing"
                else (
                    "internship_applicant"
                    if intel.classification == "application_experience"
                    else "reported_internship_experience"
                )
            )
            cand = CandidateProfile(
                full_name=f"@{username}" if username else None,
                current_institution=intel.institution,
                profile_links={"instagram": artifact.source_url},
                programming_languages=intel.required_skills,
                primary_pathway=intel.application_process or "unknown",
                pathway_details=f"[{intel.classification}] {snippet[:400]}",
                verification_tier=tier,
                verification_evidence_summary=(
                    f"Instagram {intel.analysis_mode} analysis ({intel.classification})."
                ),
                confidence_score=intel.confidence_score,
                claim_status="reported",
                disciplines=[intel.discipline] if intel.discipline else [],
            )
            saved_cand, cand_created = repo.upsert_candidate(
                cand,
                primary_link_key="instagram",
                primary_link_url=artifact.source_url,
            )
            if cand_created:
                stats.candidates_added += 1
            _, ev_cand = repo.add_evidence_if_new(
                build_evidence(
                    entity_type="candidate",
                    entity_id=saved_cand.id,
                    field_name="reported_experience",
                    artifact=artifact,
                    supporting_text=snippet,
                    confidence_override=intel.confidence_level.value,
                    verification_override="self_reported",
                    claim_status_override="reported",
                    confidence_score_override=intel.confidence_score,
                )
            )
            if ev_cand:
                stats.evidence_added += 1
