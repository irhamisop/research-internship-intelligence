"""Repository pattern encapsulating persistence, provenance, and deletion."""

from __future__ import annotations

from typing import Any

from sqlalchemy import case, delete, func, select
from sqlalchemy.orm import Session

from src.discovery.source_manager import canonicalize_url

from src.database.models import (
    Application,
    CandidateProfile,
    DiscoveredSourceRecord,
    DiscoveryCheckpoint,
    EvidenceRecord,
    FundingCategory,
    Institution,
    Laboratory,
    Opportunity,
    OpportunityMatch,
    OutreachDraft,
    Professor,
    ResearchExperience,
    ResearchJourney,
    SupervisorMatch,
    UserProfile,
    WorkArrangement,
)


class Repository:
    """Data-access layer operating on an active SQLAlchemy Session."""

    def __init__(self, session: Session) -> None:
        self.session = session

    # ------------------------------------------------------------------
    # Evidence & Provenance
    # ------------------------------------------------------------------
    def add_evidence(self, evidence: EvidenceRecord) -> EvidenceRecord:
        self.session.add(evidence)
        self.session.flush()
        return evidence

    def add_evidence_if_new(self, evidence: EvidenceRecord) -> tuple[EvidenceRecord, bool]:
        """Insert evidence only if an identical (entity_type, entity_id, field_name, source_url) does not exist."""
        stmt = select(EvidenceRecord).where(
            EvidenceRecord.entity_type == evidence.entity_type,
            EvidenceRecord.entity_id == evidence.entity_id,
            EvidenceRecord.field_name == evidence.field_name,
            EvidenceRecord.source_url == evidence.source_url,
        )
        existing = self.session.scalar(stmt)
        if existing is not None:
            return existing, False
        self.session.add(evidence)
        self.session.flush()
        return evidence, True

    def get_evidence_for_entity(self, entity_type: str, entity_id: int) -> list[EvidenceRecord]:
        stmt = (
            select(EvidenceRecord)
            .where(
                EvidenceRecord.entity_type == entity_type,
                EvidenceRecord.entity_id == entity_id,
            )
            .order_by(EvidenceRecord.retrieved_at.desc())
        )
        return list(self.session.scalars(stmt).all())

    # ------------------------------------------------------------------
    # Candidate Profiles, Experiences & Journeys (Phase 1)
    # ------------------------------------------------------------------
    def add_candidate(self, candidate: CandidateProfile) -> CandidateProfile:
        self.session.add(candidate)
        self.session.flush()
        return candidate

    def get_candidate(self, candidate_id: int) -> CandidateProfile | None:
        return self.session.get(CandidateProfile, candidate_id)

    def list_candidates(
        self,
        *,
        country: str | None = None,
        limit: int = 50,
    ) -> list[CandidateProfile]:
        stmt = select(CandidateProfile)
        if country:
            stmt = stmt.where(func.lower(CandidateProfile.country) == country.lower())
        stmt = stmt.order_by(CandidateProfile.id.asc()).limit(limit)
        return list(self.session.scalars(stmt).all())

    def add_experience(self, experience: ResearchExperience) -> ResearchExperience:
        self.session.add(experience)
        self.session.flush()
        return experience

    def add_journey(self, journey: ResearchJourney) -> ResearchJourney:
        self.session.add(journey)
        self.session.flush()
        return journey

    def list_journeys(self, *, discipline: str | None = None, limit: int = 50) -> list[ResearchJourney]:
        stmt = select(ResearchJourney)
        if discipline:
            stmt = stmt.where(func.lower(ResearchJourney.discipline) == discipline.lower())
        stmt = stmt.order_by(ResearchJourney.id.asc()).limit(limit)
        return list(self.session.scalars(stmt).all())

    def delete_candidate_profile(self, candidate_id: int) -> bool:
        """Delete a candidate profile, cascaded experiences/journeys, and provenance records."""
        candidate = self.session.get(CandidateProfile, candidate_id)
        if candidate is None:
            return False

        exp_ids = [exp.id for exp in candidate.experiences]
        journey_ids = [j.id for j in candidate.journeys]

        self.session.execute(
            delete(EvidenceRecord).where(
                EvidenceRecord.entity_type == "candidate",
                EvidenceRecord.entity_id == candidate_id,
            )
        )
        if exp_ids:
            self.session.execute(
                delete(EvidenceRecord).where(
                    EvidenceRecord.entity_type == "experience",
                    EvidenceRecord.entity_id.in_(exp_ids),
                )
            )
        if journey_ids:
            self.session.execute(
                delete(EvidenceRecord).where(
                    EvidenceRecord.entity_type == "journey",
                    EvidenceRecord.entity_id.in_(journey_ids),
                )
            )

        self.session.delete(candidate)
        self.session.flush()
        return True

    # ------------------------------------------------------------------
    # Institutions, Laboratories & Professors (Phase 5)
    # ------------------------------------------------------------------
    def add_institution(self, institution: Institution) -> Institution:
        self.session.add(institution)
        self.session.flush()
        return institution

    def list_institutions(self, *, country: str | None = None, limit: int = 50) -> list[Institution]:
        stmt = select(Institution)
        if country:
            stmt = stmt.where(func.lower(Institution.country) == country.lower())
        stmt = stmt.order_by(Institution.name.asc()).limit(limit)
        return list(self.session.scalars(stmt).all())

    def add_laboratory(self, lab: Laboratory) -> Laboratory:
        self.session.add(lab)
        self.session.flush()
        return lab

    def upsert_laboratory(self, lab: Laboratory) -> tuple[Laboratory, bool]:
        stmt = select(Laboratory).where(
            Laboratory.institution_id == lab.institution_id,
            func.lower(Laboratory.name) == lab.name.strip().lower(),
        )
        existing = self.session.scalar(stmt)
        if existing is not None:
            existing.research_areas = list(
                dict.fromkeys([*(existing.research_areas or []), *(lab.research_areas or [])])
            )
            if not existing.website and lab.website:
                existing.website = lab.website
            if not existing.accepts_undergraduates_evidence and lab.accepts_undergraduates_evidence:
                existing.accepts_undergraduates_evidence = lab.accepts_undergraduates_evidence
            self.session.flush()
            return existing, False
        self.session.add(lab)
        self.session.flush()
        return lab, True

    def list_laboratories(self, *, limit: int = 100) -> list[Laboratory]:
        stmt = select(Laboratory).order_by(Laboratory.name.asc()).limit(limit)
        return list(self.session.scalars(stmt).all())

    def get_laboratory(self, lab_id: int) -> Laboratory | None:
        return self.session.get(Laboratory, lab_id)

    def get_professor(self, prof_id: int) -> Professor | None:
        return self.session.get(Professor, prof_id)

    def add_professor(self, professor: Professor) -> Professor:
        self.session.add(professor)
        self.session.flush()
        return professor

    def upsert_professor(self, professor: Professor) -> tuple[Professor, bool]:
        stmt = select(Professor).where(
            func.lower(Professor.full_name) == professor.full_name.strip().lower(),
            Professor.institution_id == professor.institution_id,
        )
        existing = self.session.scalar(stmt)
        if existing is not None:
            existing.research_areas = list(
                dict.fromkeys([*(existing.research_areas or []), *(professor.research_areas or [])])
            )
            if existing.laboratory_id is None and professor.laboratory_id is not None:
                existing.laboratory_id = professor.laboratory_id
            if not existing.department and professor.department:
                existing.department = professor.department
            if not existing.lab_website and professor.lab_website:
                existing.lab_website = professor.lab_website
            if not existing.official_contact_url and professor.official_contact_url:
                existing.official_contact_url = professor.official_contact_url
            if existing.accepting_status == "unknown" and professor.accepting_status != "unknown":
                existing.accepting_status = professor.accepting_status
            if not existing.undergrad_supervision_evidence and professor.undergrad_supervision_evidence:
                existing.undergrad_supervision_evidence = professor.undergrad_supervision_evidence
            self.session.flush()
            return existing, False
        self.session.add(professor)
        self.session.flush()
        return professor, True

    def list_professors(self, *, limit: int = 50) -> list[Professor]:
        stmt = select(Professor).order_by(Professor.full_name.asc()).limit(limit)
        return list(self.session.scalars(stmt).all())

    # ------------------------------------------------------------------
    # Opportunities & Filtering (Phases 3, 4, 6)
    # ------------------------------------------------------------------
    def add_opportunity(self, opportunity: Opportunity) -> Opportunity:
        self.session.add(opportunity)
        self.session.flush()
        return opportunity

    def list_opportunities(
        self,
        *,
        discipline: str | None = None,
        region: str | None = None,
        country: str | None = None,
        work_arrangement: WorkArrangement | None = None,
        funding_category: FundingCategory | None = None,
        international_only: bool = False,
        include_expired: bool = True,
        laboratory_id: int | None = None,
        professor_id: int | None = None,
        limit: int = 50,
    ) -> list[Opportunity]:
        stmt = select(Opportunity)
        if region:
            stmt = stmt.where(func.lower(Opportunity.region) == region.lower())
        if country:
            stmt = stmt.where(func.lower(Opportunity.country) == country.lower())
        if work_arrangement:
            stmt = stmt.where(Opportunity.work_arrangement == work_arrangement)
        if funding_category:
            stmt = stmt.where(Opportunity.funding_category == funding_category)
        if international_only:
            stmt = stmt.where(Opportunity.open_to_international.is_(True))
        if not include_expired:
            stmt = stmt.where(Opportunity.is_expired.is_(False))
        if laboratory_id is not None:
            stmt = stmt.where(Opportunity.laboratory_id == laboratory_id)
        if professor_id is not None:
            stmt = stmt.where(Opportunity.professor_id == professor_id)
        stmt = stmt.order_by(Opportunity.id.asc())
        rows = list(self.session.scalars(stmt).all())
        if discipline:
            target = discipline.strip().lower()
            rows = [
                o
                for o in rows
                if o.discipline.lower() == target
                or any(str(d).lower() == target for d in (o.disciplines or []))
            ]
        return rows[:limit]

    # ------------------------------------------------------------------
    # User Profiles, Outreach & Application Tracking (Phases 2, 7, 8)
    # ------------------------------------------------------------------
    def add_user_profile(self, profile: UserProfile) -> UserProfile:
        self.session.add(profile)
        self.session.flush()
        return profile

    def get_user_profile(self, user_id: int) -> UserProfile | None:
        return self.session.get(UserProfile, user_id)

    def delete_user_profile(self, user_id: int) -> bool:
        profile = self.session.get(UserProfile, user_id)
        if profile is None:
            return False
        self.session.delete(profile)
        self.session.flush()
        return True

    def add_outreach_draft(self, draft: OutreachDraft) -> OutreachDraft:
        self.session.add(draft)
        self.session.flush()
        return draft

    def add_application(self, application: Application) -> Application:
        self.session.add(application)
        self.session.flush()
        return application

    def list_applications(self, user_profile_id: int, *, limit: int = 100) -> list[Application]:
        stmt = (
            select(Application)
            .where(Application.user_profile_id == user_profile_id)
            .order_by(Application.updated_at.desc(), Application.id.desc())
            .limit(limit)
        )
        return list(self.session.scalars(stmt).all())

    def get_application(self, application_id: int) -> Application | None:
        return self.session.get(Application, application_id)

    def get_counts(self) -> dict[str, int]:
        """Return record counts across core tables for diagnostics and status views."""
        models = {
            "candidates": CandidateProfile,
            "experiences": ResearchExperience,
            "journeys": ResearchJourney,
            "institutions": Institution,
            "laboratories": Laboratory,
            "professors": Professor,
            "opportunities": Opportunity,
            "opportunity_matches": OpportunityMatch,
            "supervisor_matches": SupervisorMatch,
            "user_profiles": UserProfile,
            "evidence_records": EvidenceRecord,
            "applications": Application,
            "discovered_sources": DiscoveredSourceRecord,
            "discovery_checkpoints": DiscoveryCheckpoint,
        }
        return {
            name: int(self.session.scalar(select(func.count()).select_from(model)) or 0)
            for name, model in models.items()
        }

    # ------------------------------------------------------------------
    # Incremental Collection Checkpoints & Deduplication (Milestone 2)
    # ------------------------------------------------------------------
    def get_or_create_checkpoint(
        self, platform: str, query_key: str, query_text: str
    ) -> DiscoveryCheckpoint:
        stmt = select(DiscoveryCheckpoint).where(
            DiscoveryCheckpoint.platform == platform,
            DiscoveryCheckpoint.query_key == query_key,
        )
        checkpoint = self.session.scalar(stmt)
        if checkpoint is not None:
            return checkpoint
        checkpoint = DiscoveryCheckpoint(
            platform=platform,
            query_key=query_key,
            query_text=query_text,
            next_page=1,
            total_fetched=0,
            exhausted=False,
            last_status="pending",
        )
        self.session.add(checkpoint)
        self.session.flush()
        return checkpoint

    def has_source_url(self, source_url: str) -> bool:
        stmt = select(DiscoveredSourceRecord.id).where(
            DiscoveredSourceRecord.source_url == source_url
        )
        return self.session.scalar(stmt) is not None

    def record_discovered_source(
        self,
        *,
        platform: str,
        source_url: str,
        content_hash: str,
        title: str | None = None,
        canonical_key: str | None = None,
        raw_payload: dict[str, Any] | None = None,
    ) -> tuple[DiscoveredSourceRecord, bool]:
        """Persist a raw source record if its source_url has not already been collected."""
        stmt = select(DiscoveredSourceRecord).where(
            DiscoveredSourceRecord.source_url == source_url
        )
        existing = self.session.scalar(stmt)
        if existing is not None:
            return existing, False
        record = DiscoveredSourceRecord(
            platform=platform,
            source_url=source_url,
            canonical_key=canonical_key,
            title=title,
            content_hash=content_hash,
            raw_payload=raw_payload or {},
        )
        self.session.add(record)
        self.session.flush()
        return record, True

    def list_discovered_sources(
        self, *, platform: str | None = None, limit: int = 100
    ) -> list[DiscoveredSourceRecord]:
        stmt = select(DiscoveredSourceRecord)
        if platform:
            stmt = stmt.where(DiscoveredSourceRecord.platform == platform)
        stmt = stmt.order_by(DiscoveredSourceRecord.retrieved_at.desc()).limit(limit)
        return list(self.session.scalars(stmt).all())

    def upsert_institution(self, institution: Institution) -> tuple[Institution, bool]:
        """Return existing institution by case-insensitive name or insert a new one."""
        stmt = select(Institution).where(
            func.lower(Institution.name) == institution.name.strip().lower()
        )
        existing = self.session.scalar(stmt)
        if existing is not None:
            if not existing.country and institution.country:
                existing.country = institution.country
            if not existing.official_website and institution.official_website:
                existing.official_website = institution.official_website
            merged_specs = list(
                dict.fromkeys([*(existing.specialisations or []), *(institution.specialisations or [])])
            )
            existing.specialisations = merged_specs
            self.session.flush()
            return existing, False
        self.session.add(institution)
        self.session.flush()
        return institution, True

    @staticmethod
    def _normalize_url(url: str | None) -> str:
        if not url:
            return ""
        return canonicalize_url(url)

    @staticmethod
    def _normalize_title(title: str | None) -> str:
        return " ".join((title or "").strip().lower().split())

    @staticmethod
    def _source_strength(opp: Opportunity) -> tuple[int, float]:
        ranks = {"official": 3, "academic": 2, "aggregator": 2, "secondary": 1, "social": 1}
        rank = ranks.get((opp.source_type or "secondary").lower(), 1)
        return (rank, float(opp.confidence_score or 0.0))

    def upsert_candidate(
        self,
        candidate: CandidateProfile,
        *,
        primary_link_key: str | None = None,
        primary_link_url: str | None = None,
    ) -> tuple[CandidateProfile, bool]:
        """Deduplicate candidate profiles by canonical profile link URL or (full_name, institution)."""
        existing: CandidateProfile | None = None
        norm_primary = self._normalize_url(primary_link_url)
        if norm_primary:
            for item in self.session.scalars(select(CandidateProfile)).all():
                item_urls = [self._normalize_url(v) for v in (item.profile_links or {}).values()]
                if norm_primary in item_urls or self._normalize_url(item.personal_website) == norm_primary:
                    existing = item
                    break
        if existing is None and candidate.full_name:
            stmt = select(CandidateProfile).where(
                func.lower(CandidateProfile.full_name) == candidate.full_name.strip().lower(),
                func.lower(func.coalesce(CandidateProfile.current_institution, ""))
                == (candidate.current_institution or "").strip().lower(),
            )
            existing = self.session.scalar(stmt)

        if existing is not None:
            tier_rank = {
                "confirmed_internship_recipient": 7,
                "current_research_intern": 6,
                "reported_internship_experience": 5,
                "internship_applicant": 4,
                "researcher_with_publications": 3,
                "student_with_research_projects": 2,
                "general_academic_profile": 1,
            }
            merged_links = {**(existing.profile_links or {}), **(candidate.profile_links or {})}
            if primary_link_key and primary_link_url:
                merged_links[primary_link_key] = primary_link_url
            existing.profile_links = merged_links
            for list_field in (
                "programming_languages",
                "engineering_tools",
                "lab_techniques",
                "simulation_software",
                "research_methodologies",
                "other_skills",
                "github_repositories",
                "universities_attended",
                "research_interests",
                "disciplines",
            ):
                setattr(
                    existing,
                    list_field,
                    list(dict.fromkeys([*(getattr(existing, list_field) or []), *(getattr(candidate, list_field) or [])])),
                )
            existing_pub_urls = {p.get("url") for p in (existing.publications or []) if isinstance(p, dict)}
            existing.publications = [
                *(existing.publications or []),
                *[p for p in (candidate.publications or []) if isinstance(p, dict) and p.get("url") not in existing_pub_urls],
            ]
            existing_proj_urls = {p.get("url") for p in (existing.projects or []) if isinstance(p, dict)}
            existing.projects = [
                *(existing.projects or []),
                *[p for p in (candidate.projects or []) if isinstance(p, dict) and p.get("url") not in existing_proj_urls],
            ]
            if not existing.personal_website and candidate.personal_website:
                existing.personal_website = candidate.personal_website
            if not existing.country and candidate.country:
                existing.country = candidate.country
            if not existing.current_institution and candidate.current_institution:
                existing.current_institution = candidate.current_institution
            if existing.primary_pathway == "unknown" and candidate.primary_pathway != "unknown":
                existing.primary_pathway = candidate.primary_pathway
            if tier_rank.get(candidate.verification_tier, 0) > tier_rank.get(existing.verification_tier, 0):
                existing.verification_tier = candidate.verification_tier
                existing.verification_evidence_summary = candidate.verification_evidence_summary
                existing.claim_status = candidate.claim_status
                existing.confidence_score = max(existing.confidence_score, candidate.confidence_score)
            self.session.flush()
            return existing, False

        self.session.add(candidate)
        self.session.flush()
        return candidate, True

    def add_experience_if_new(
        self, experience: ResearchExperience
    ) -> tuple[ResearchExperience, bool]:
        stmt = select(ResearchExperience).where(
            ResearchExperience.candidate_id == experience.candidate_id,
            func.lower(ResearchExperience.institution) == experience.institution.strip().lower(),
            func.lower(ResearchExperience.internship_title)
            == experience.internship_title.strip().lower(),
            ResearchExperience.year == experience.year,
        )
        existing = self.session.scalar(stmt)
        if existing is not None:
            return existing, False
        self.session.add(experience)
        self.session.flush()
        return experience, True

    def upsert_opportunity(self, opportunity: Opportunity) -> tuple[Opportunity, bool]:
        incoming_urls = {
            u
            for u in [
                self._normalize_url(opportunity.official_url),
                *(self._normalize_url(s) for s in (opportunity.source_urls or [])),
            ]
            if u
        }
        if incoming_urls:
            opportunity.source_urls = list(
                dict.fromkeys([*(self._normalize_url(s) for s in (opportunity.source_urls or []) if s), *sorted(incoming_urls)])
            )
        if opportunity.discipline and opportunity.discipline not in (opportunity.disciplines or []):
            opportunity.disciplines = [opportunity.discipline, *(opportunity.disciplines or [])]

        existing: Opportunity | None = None
        all_opps = list(self.session.scalars(select(Opportunity)).all())
        if incoming_urls:
            for item in all_opps:
                item_urls = {
                    u
                    for u in [
                        self._normalize_url(item.official_url),
                        *(self._normalize_url(s) for s in (item.source_urls or [])),
                    ]
                    if u
                }
                if incoming_urls & item_urls:
                    existing = item
                    break

        if existing is None:
            norm_title = self._normalize_title(opportunity.title)
            for item in all_opps:
                if self._normalize_title(item.title) != norm_title:
                    continue
                if opportunity.institution_id is not None and item.institution_id is not None:
                    if opportunity.institution_id == item.institution_id:
                        existing = item
                        break
                else:
                    existing = item
                    break

        if existing is not None:
            existing_strength = self._source_strength(existing)
            incoming_strength = self._source_strength(opportunity)
            incoming_stronger = incoming_strength > existing_strength

            # Enrich missing fields; only overwrite non-empty fields if incoming source is strictly stronger
            for scalar_field in (
                "duration_text",
                "laboratory_name",
                "supervisor_name",
                "research_topic",
                "application_deadline",
                "application_pathway",
                "selection_process",
                "academic_requirements",
                "application_instructions",
                "region",
                "country",
                "description",
            ):
                inc_val = getattr(opportunity, scalar_field)
                cur_val = getattr(existing, scalar_field)
                if inc_val and (not cur_val or incoming_stronger):
                    setattr(existing, scalar_field, inc_val)

            if opportunity.official_url and (not existing.official_url or incoming_stronger):
                existing.official_url = opportunity.official_url

            if opportunity.laboratory_id is not None and (
                existing.laboratory_id is None or incoming_stronger
            ):
                existing.laboratory_id = opportunity.laboratory_id
            if opportunity.professor_id is not None and (
                existing.professor_id is None or incoming_stronger
            ):
                existing.professor_id = opportunity.professor_id

            for bool_field in (
                "open_to_international",
                "undergraduate_eligible",
                "graduate_eligible",
            ):
                inc_b = getattr(opportunity, bool_field)
                cur_b = getattr(existing, bool_field)
                if inc_b is not None and (cur_b is None or incoming_stronger):
                    setattr(existing, bool_field, inc_b)

            if (
                opportunity.work_arrangement is not None
                and opportunity.work_arrangement != WorkArrangement.UNKNOWN
                and (existing.work_arrangement == WorkArrangement.UNKNOWN or incoming_stronger)
            ):
                existing.work_arrangement = opportunity.work_arrangement

            if opportunity.is_expired and not existing.is_expired:
                existing.is_expired = True

            existing.required_documents = list(
                dict.fromkeys([*(existing.required_documents or []), *(opportunity.required_documents or [])])
            )

            if (
                existing.funding_category == FundingCategory.G
                and opportunity.funding_category != FundingCategory.G
            ) or (
                incoming_stronger
                and opportunity.funding_category != FundingCategory.G
            ):
                existing.funding_category = opportunity.funding_category
                existing.monthly_stipend = opportunity.monthly_stipend
                existing.currency = opportunity.currency
                existing.accommodation_covered = opportunity.accommodation_covered
                existing.international_flights_covered = opportunity.international_flights_covered
                existing.visa_assistance = opportunity.visa_assistance

            if incoming_stronger:
                existing.source_type = opportunity.source_type or existing.source_type
                if opportunity.confidence_score is not None:
                    existing.confidence_score = opportunity.confidence_score
                if opportunity.confidence_level is not None:
                    existing.confidence_level = opportunity.confidence_level

            # Merge multi-discipline tags, source URLs, research areas, and skills
            existing.disciplines = list(
                dict.fromkeys([
                    *(existing.disciplines or ([existing.discipline] if existing.discipline else [])),
                    *(opportunity.disciplines or ([opportunity.discipline] if opportunity.discipline else [])),
                ])
            )
            existing.source_urls = list(
                dict.fromkeys([
                    *(existing.source_urls or ([self._normalize_url(existing.official_url)] if existing.official_url else [])),
                    *(opportunity.source_urls or []),
                ])
            )
            existing.research_areas = list(
                dict.fromkeys([*(existing.research_areas or []), *(opportunity.research_areas or [])])
            )
            existing.required_skills = list(
                dict.fromkeys([*(existing.required_skills or []), *(opportunity.required_skills or [])])
            )
            if opportunity.first_discovered_at and (
                existing.first_discovered_at is None
                or opportunity.first_discovered_at.replace(tzinfo=None)
                < existing.first_discovered_at.replace(tzinfo=None)
            ):
                existing.first_discovered_at = opportunity.first_discovered_at
            if opportunity.last_verified_at and (
                existing.last_verified_at is None
                or opportunity.last_verified_at.replace(tzinfo=None)
                > existing.last_verified_at.replace(tzinfo=None)
            ):
                existing.last_verified_at = opportunity.last_verified_at
            self.session.flush()
            return existing, False

        self.session.add(opportunity)
        self.session.flush()
        return opportunity, True

    # ------------------------------------------------------------------
    # Milestone 4: Opportunity & Supervisor Matches
    # ------------------------------------------------------------------
    def get_opportunity(self, opportunity_id: int) -> Opportunity | None:
        return self.session.get(Opportunity, opportunity_id)

    def upsert_opportunity_match(self, match: OpportunityMatch) -> OpportunityMatch:
        stmt = select(OpportunityMatch).where(
            OpportunityMatch.user_profile_id == match.user_profile_id,
            OpportunityMatch.opportunity_id == match.opportunity_id,
        )
        existing = self.session.scalar(stmt)
        if existing is not None:
            existing.eligibility_status = match.eligibility_status
            existing.overall_score = match.overall_score
            existing.confidence_score = match.confidence_score
            existing.match_classification = match.match_classification
            existing.dimension_scores = match.dimension_scores
            existing.eligibility_details = match.eligibility_details
            existing.explanation = match.explanation
            existing.skill_gaps = match.skill_gaps
            existing.recommendations = match.recommendations
            self.session.flush()
            return existing
        self.session.add(match)
        self.session.flush()
        return match

    def list_opportunity_matches(
        self,
        user_id: int,
        *,
        eligibility_status: str | None = None,
        min_score: float = 0.0,
        prioritize_eligible: bool = True,
        limit: int = 50,
    ) -> list[OpportunityMatch]:
        stmt = select(OpportunityMatch).where(
            OpportunityMatch.user_profile_id == user_id,
            OpportunityMatch.overall_score >= min_score,
        )
        if eligibility_status:
            stmt = stmt.where(OpportunityMatch.eligibility_status == eligibility_status)
        if prioritize_eligible:
            elig_priority = case(
                (OpportunityMatch.eligibility_status == "eligible", 4),
                (OpportunityMatch.eligibility_status == "likely_eligible", 3),
                (OpportunityMatch.eligibility_status == "eligibility_uncertain", 2),
                (OpportunityMatch.eligibility_status == "insufficient_information", 1),
                else_=0,
            )
            stmt = stmt.order_by(
                elig_priority.desc(),
                OpportunityMatch.overall_score.desc(),
                OpportunityMatch.confidence_score.desc(),
                OpportunityMatch.opportunity_id.asc(),
            )
        else:
            stmt = stmt.order_by(
                OpportunityMatch.overall_score.desc(),
                OpportunityMatch.confidence_score.desc(),
                OpportunityMatch.opportunity_id.asc(),
            )
        stmt = stmt.limit(limit)
        return list(self.session.scalars(stmt).all())

    def upsert_supervisor_match(self, match: SupervisorMatch) -> SupervisorMatch:
        stmt = select(SupervisorMatch).where(
            SupervisorMatch.user_profile_id == match.user_profile_id,
            SupervisorMatch.professor_id == match.professor_id,
            SupervisorMatch.laboratory_id == match.laboratory_id,
        )
        existing = self.session.scalar(stmt)
        if existing is not None:
            existing.alignment_score = match.alignment_score
            existing.confidence_score = match.confidence_score
            existing.accepting_evidence_status = match.accepting_evidence_status
            existing.explanation = match.explanation
            self.session.flush()
            return existing
        self.session.add(match)
        self.session.flush()
        return match

    def list_supervisor_matches(
        self, user_id: int, *, min_score: float = 0.0, limit: int = 50
    ) -> list[SupervisorMatch]:
        stmt = (
            select(SupervisorMatch)
            .where(
                SupervisorMatch.user_profile_id == user_id,
                SupervisorMatch.alignment_score >= min_score,
            )
            .order_by(SupervisorMatch.alignment_score.desc(), SupervisorMatch.id.asc())
            .limit(limit)
        )
        return list(self.session.scalars(stmt).all())
