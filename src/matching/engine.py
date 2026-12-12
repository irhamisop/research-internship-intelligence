"""End-to-end Milestone 4 opportunity matching, eligibility, ranking, and supervisor engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.config import ProjectConfig
from src.database.models import (
    EvidenceRecord,
    FundingCategory,
    Institution,
    Laboratory,
    Opportunity,
    OpportunityMatch,
    Professor,
    SupervisorMatch,
    UserProfile,
    WorkArrangement,
)
from src.database.repository import Repository
from src.matching.discipline_matcher import match_discipline_and_research
from src.matching.eligibility import (
    ELIGIBLE,
    INELIGIBLE,
    LIKELY_ELIGIBLE,
    analyze_eligibility,
    is_opportunity_expired,
)
from src.matching.explanations import build_match_explanation_and_gaps
from src.matching.funding_matcher import match_funding
from src.matching.geography_matcher import match_geography
from src.matching.scoring import compute_scores
from src.matching.skill_matcher import match_skills
from src.matching.supervisor_matcher import (
    SupervisorAlignmentResult,
    match_supervisor_or_lab,
    score_opportunity_supervisor_alignment,
)

_FUNDING_LABELS: dict[str, str] = {
    "A": "fully_funded",
    "B": "funded_research",
    "C": "partially_funded",
    "D": "paid",
    "E": "unpaid_supported",
    "F": "unpaid",
    "G": "unknown",
}

_ELIGIBILITY_RANK_PRIORITY: dict[str, int] = {
    ELIGIBLE: 4,
    LIKELY_ELIGIBLE: 3,
    "eligibility_uncertain": 2,
    "insufficient_information": 1,
    INELIGIBLE: 0,
}


@dataclass
class MatchFilters:
    """Optional filters and ranking preferences for opportunity matching."""

    discipline: str | None = None
    region: str | None = None
    country: str | None = None
    work_arrangement: WorkArrangement | str | None = None
    funding_category: FundingCategory | str | None = None
    eligibility_status: str | None = None
    exclude_ineligible: bool = False
    include_expired: bool = True
    official_only: bool = False
    min_score: float = 0.0
    prioritize_eligible: bool = True
    limit: int = 50


def _detect_conflicting_evidence(records: list[EvidenceRecord]) -> list[dict[str, Any]]:
    """Flag fields where multiple evidence records report different excerpts or verification states."""
    by_field: dict[str, list[EvidenceRecord]] = {}
    for rec in records:
        by_field.setdefault(rec.field_name, []).append(rec)

    conflicts: list[dict[str, Any]] = []
    for field_name, items in by_field.items():
        if len(items) < 2:
            continue
        statuses = {item.claim_status for item in items}
        excerpts = {item.supporting_text.strip().lower() for item in items if item.supporting_text}
        if len(statuses) > 1 or len(excerpts) > 1:
            conflicts.append(
                {
                    "field_name": field_name,
                    "record_count": len(items),
                    "claim_statuses": sorted(statuses),
                    "sources": [
                        {
                            "platform": item.platform,
                            "source_url": item.source_url,
                            "verification_status": item.verification_status.value,
                            "supporting_text": item.supporting_text[:200],
                        }
                        for item in items
                    ],
                }
            )
    return conflicts


def build_opportunity_intelligence(
    session: Session,
    opportunity: Opportunity,
    *,
    reference_date: date | None = None,
) -> dict[str, Any]:
    """Assemble structured opportunity intelligence, funding breakdown, and evidence provenance."""
    repo = Repository(session)
    evidence = repo.get_evidence_for_entity("opportunity", opportunity.id)
    institution = (
        session.get(Institution, opportunity.institution_id)
        if opportunity.institution_id is not None
        else None
    )
    laboratory = (
        session.get(Laboratory, opportunity.laboratory_id)
        if getattr(opportunity, "laboratory_id", None) is not None
        else None
    )
    professor = (
        session.get(Professor, opportunity.professor_id)
        if opportunity.professor_id is not None
        else None
    )
    expired = is_opportunity_expired(opportunity, reference_date=reference_date)
    cat_code = (
        opportunity.funding_category.value
        if isinstance(opportunity.funding_category, FundingCategory)
        else str(opportunity.funding_category or "G")
    )
    work_mode = (
        opportunity.work_arrangement.value
        if isinstance(opportunity.work_arrangement, WorkArrangement)
        else str(opportunity.work_arrangement or "unknown")
    )
    conflicts = _detect_conflicting_evidence(evidence)

    return {
        "opportunity_id": opportunity.id,
        "title": opportunity.title,
        "programme_name": opportunity.programme_name,
        "discipline": opportunity.discipline,
        "disciplines": opportunity.disciplines or [opportunity.discipline],
        "research_areas": opportunity.research_areas or [],
        "description": opportunity.description,
        "institution_name": institution.name if institution else None,
        "laboratory_id": laboratory.id if laboratory else None,
        "laboratory_name": laboratory.name if laboratory else opportunity.laboratory_name,
        "laboratory": (
            {
                "id": laboratory.id,
                "name": laboratory.name,
                "website": laboratory.website,
                "research_areas": laboratory.research_areas or [],
                "accepts_undergraduates_evidence": laboratory.accepts_undergraduates_evidence,
            }
            if laboratory
            else None
        ),
        "professor_id": professor.id if professor else None,
        "supervisor_name": professor.full_name if professor else opportunity.supervisor_name,
        "professor": (
            {
                "id": professor.id,
                "full_name": professor.full_name,
                "accepting_status": professor.accepting_status,
                "research_areas": professor.research_areas or [],
                "lab_website": professor.lab_website,
                "official_contact_url": professor.official_contact_url,
            }
            if professor
            else None
        ),
        "country": opportunity.country,
        "region": opportunity.region,
        "city": opportunity.city,
        "work_arrangement": work_mode,
        "open_to_international": opportunity.open_to_international,
        "undergraduate_eligible": opportunity.undergraduate_eligible,
        "graduate_eligible": opportunity.graduate_eligible,
        "academic_requirements": opportunity.academic_requirements,
        "required_skills": opportunity.required_skills or [],
        "duration_text": opportunity.duration_text,
        "official_url": opportunity.official_url,
        "source_urls": opportunity.source_urls or ([opportunity.official_url] if opportunity.official_url else []),
        "application_deadline": opportunity.application_deadline,
        "application_instructions": opportunity.application_instructions,
        "required_documents": opportunity.required_documents or [],
        "source_type": opportunity.source_type or "official",
        "is_official_source": (opportunity.source_type or "official") == "official",
        "first_discovered_at": (
            opportunity.first_discovered_at.isoformat() if opportunity.first_discovered_at else None
        ),
        "last_verified_at": (
            opportunity.last_verified_at.isoformat() if opportunity.last_verified_at else None
        ),
        "is_expired": expired,
        "claim_status": opportunity.claim_status,
        "confidence_score": opportunity.confidence_score,
        "funding_breakdown": {
            "category": cat_code,
            "funding_label": _FUNDING_LABELS.get(cat_code, "unknown"),
            "is_funding_confirmed": cat_code != "G",
            "monthly_stipend": opportunity.monthly_stipend,
            "total_compensation": opportunity.total_compensation,
            "currency": opportunity.currency,
            "accommodation_covered": opportunity.accommodation_covered,
            "meals_covered": opportunity.meals_covered,
            "international_flights_covered": opportunity.international_flights_covered,
            "insurance_covered": opportunity.insurance_covered,
            "visa_assistance": opportunity.visa_assistance,
            "programme_fees_covered": opportunity.programme_fees_covered,
            "estimated_out_of_pocket": opportunity.estimated_out_of_pocket,
        },
        "evidence_provenance": [
            {
                "id": ev.id,
                "field_name": ev.field_name,
                "platform": ev.platform,
                "source_url": ev.source_url,
                "supporting_text": ev.supporting_text,
                "verification_status": ev.verification_status.value,
                "confidence_level": ev.confidence_level.value,
                "claim_status": ev.claim_status,
                "retrieved_at": ev.retrieved_at.isoformat(),
            }
            for ev in evidence
        ],
        "conflicting_evidence": conflicts,
    }


class MatchingEngine:
    """Coordinates eligibility, compatibility scoring, ranking, gap analysis, and supervisor matching."""

    def __init__(self, session: Session, config: ProjectConfig) -> None:
        self.session = session
        self.config = config
        self.repo = Repository(session)

    def _require_matchable_user(self, user_id: int) -> UserProfile:
        user = self.repo.get_user_profile(user_id)
        if user is None:
            raise ValueError(f"User profile {user_id} not found.")
        if not user.is_active:
            raise PermissionError("User profile is inactive and cannot be used for matching.")
        if not (user.privacy_settings or {}).get("allow_profile_for_matching", True):
            raise PermissionError("User privacy settings prohibit using profile for matching.")
        return user

    def evaluate_opportunity(
        self,
        user: UserProfile,
        opportunity: Opportunity,
        *,
        reference_date: date | None = None,
        persist: bool = True,
    ) -> dict[str, Any]:
        """Evaluate a single (UserProfile, Opportunity) pair with full explainability."""
        eligibility = analyze_eligibility(user, opportunity, reference_date=reference_date)
        discipline_res = match_discipline_and_research(user, opportunity, self.config)
        skill_res = match_skills(user, opportunity)
        geo_res = match_geography(user, opportunity)
        funding_res = match_funding(user, opportunity)

        professor = (
            self.session.get(Professor, opportunity.professor_id)
            if opportunity.professor_id is not None
            else None
        )
        institution = (
            self.session.get(Institution, opportunity.institution_id)
            if opportunity.institution_id is not None
            else None
        )
        laboratory = (
            self.session.get(Laboratory, opportunity.laboratory_id)
            if getattr(opportunity, "laboratory_id", None) is not None
            else (
                self.session.get(Laboratory, professor.laboratory_id)
                if professor is not None and professor.laboratory_id is not None
                else None
            )
        )

        sup_score, sup_conf, sup_expl = score_opportunity_supervisor_alignment(
            user,
            opportunity,
            professor=professor,
            laboratory=laboratory,
            institution=institution,
        )

        scores = compute_scores(
            user=user,
            opportunity=opportunity,
            config=self.config,
            eligibility=eligibility,
            discipline_res=discipline_res,
            skill_res=skill_res,
            geo_res=geo_res,
            funding_res=funding_res,
            supervisor_score=sup_score,
            supervisor_conf=sup_conf,
        )

        explanations, gap_analysis, recommendations = build_match_explanation_and_gaps(
            user=user,
            opportunity=opportunity,
            eligibility=eligibility,
            scores=scores,
            discipline_res=discipline_res,
            skill_res=skill_res,
            geo_res=geo_res,
            funding_res=funding_res,
            supervisor_explanation=sup_expl,
        )

        if persist:
            self.repo.upsert_opportunity_match(
                OpportunityMatch(
                    user_profile_id=user.id,
                    opportunity_id=opportunity.id,
                    eligibility_status=eligibility.status,
                    overall_score=scores.overall_score,
                    confidence_score=scores.confidence_score,
                    match_classification=scores.match_classification,
                    dimension_scores=scores.to_dict(),
                    eligibility_details=eligibility.to_dict(),
                    explanation=explanations,
                    skill_gaps=gap_analysis,
                    recommendations=recommendations,
                )
            )

        intel = build_opportunity_intelligence(
            self.session, opportunity, reference_date=reference_date
        )

        return {
            "user_id": user.id,
            "opportunity_id": opportunity.id,
            "eligibility": eligibility.to_dict(),
            "scores": scores.to_dict(),
            "explanations": explanations,
            "skill_gaps": gap_analysis,
            "recommendations": recommendations,
            "opportunity": intel,
        }

    def rank_opportunities(
        self,
        user_id: int,
        *,
        filters: MatchFilters | None = None,
        reference_date: date | None = None,
        persist: bool = True,
    ) -> dict[str, Any]:
        """Evaluate, filter, and rank opportunities for a user profile."""
        user = self._require_matchable_user(user_id)
        f = filters or MatchFilters()

        work_mode_enum: WorkArrangement | None = None
        if isinstance(f.work_arrangement, WorkArrangement):
            work_mode_enum = f.work_arrangement
        elif isinstance(f.work_arrangement, str) and f.work_arrangement.strip():
            work_mode_enum = WorkArrangement(f.work_arrangement.strip().lower())

        funding_enum: FundingCategory | None = None
        if isinstance(f.funding_category, FundingCategory):
            funding_enum = f.funding_category
        elif isinstance(f.funding_category, str) and f.funding_category.strip():
            funding_enum = FundingCategory(f.funding_category.strip().upper())

        opps = self.repo.list_opportunities(
            discipline=f.discipline,
            region=f.region,
            country=f.country,
            work_arrangement=work_mode_enum,
            funding_category=funding_enum,
            limit=500,
        )

        evaluated: list[dict[str, Any]] = []
        for opp in opps:
            if f.official_only and (opp.source_type or "official") != "official":
                continue
            item = self.evaluate_opportunity(
                user, opp, reference_date=reference_date, persist=persist
            )
            elig_status = item["eligibility"]["status"]
            is_exp = item["eligibility"]["is_expired"]

            if not f.include_expired and is_exp:
                continue
            if f.exclude_ineligible and elig_status == INELIGIBLE:
                continue
            if f.eligibility_status and elig_status != f.eligibility_status:
                continue
            if item["scores"]["overall_score"] < f.min_score:
                continue
            evaluated.append(item)

        if f.prioritize_eligible:
            evaluated.sort(
                key=lambda x: (
                    -_ELIGIBILITY_RANK_PRIORITY.get(x["eligibility"]["status"], 0),
                    -x["scores"]["overall_score"],
                    -x["scores"]["confidence_score"],
                    x["opportunity_id"],
                )
            )
        else:
            evaluated.sort(
                key=lambda x: (
                    -x["scores"]["overall_score"],
                    -x["scores"]["confidence_score"],
                    x["opportunity_id"],
                )
            )

        ranked = evaluated[: f.limit]
        for idx, item in enumerate(ranked, start=1):
            item["rank"] = idx

        return {
            "user_id": user.id,
            "total_evaluated": len(opps),
            "total_matched": len(evaluated),
            "returned": len(ranked),
            "weights_used": (
                ranked[0]["scores"]["weights_used"] if ranked else {}
            ),
            "matches": ranked,
        }

    def match_supervisors_and_labs(
        self,
        user_id: int,
        *,
        country: str | None = None,
        accepting_only: bool = False,
        min_score: float = 0.0,
        limit: int = 25,
        persist: bool = True,
    ) -> dict[str, Any]:
        """Match user profile against discovered Professors and Laboratories."""
        user = self._require_matchable_user(user_id)

        all_opps = list(self.session.scalars(select(Opportunity)).all())
        opps_by_prof: dict[int, list[Opportunity]] = {}
        opps_by_lab_name: dict[str, list[Opportunity]] = {}
        for opp in all_opps:
            if opp.professor_id is not None:
                opps_by_prof.setdefault(opp.professor_id, []).append(opp)
            if opp.laboratory_name:
                opps_by_lab_name.setdefault(opp.laboratory_name.strip().lower(), []).append(opp)

        results: list[SupervisorAlignmentResult] = []

        professors = list(self.session.scalars(select(Professor)).all())
        for prof in professors:
            inst = (
                self.session.get(Institution, prof.institution_id)
                if prof.institution_id is not None
                else None
            )
            if country and (not inst or (inst.country or "").lower() != country.lower()):
                continue
            linked = opps_by_prof.get(prof.id, [])
            res = match_supervisor_or_lab(
                user, professor=prof, institution=inst, linked_opportunities=linked
            )
            if accepting_only and res.accepting_evidence_status != "accepting_documented":
                continue
            if res.alignment_score < min_score:
                continue
            results.append(res)
            if persist:
                self.repo.upsert_supervisor_match(
                    SupervisorMatch(
                        user_profile_id=user.id,
                        professor_id=prof.id,
                        laboratory_id=prof.laboratory_id,
                        alignment_score=res.alignment_score,
                        confidence_score=res.confidence_score,
                        accepting_evidence_status=res.accepting_evidence_status,
                        explanation={
                            "summary": res.explanation,
                            "matched_topics": res.matched_topics,
                            "matched_methods": res.matched_methods,
                            "relevant_publications": res.relevant_publications,
                            "documented_programmes": res.documented_programmes,
                            "outreach_context": res.outreach_context,
                        },
                    )
                )

        labs = list(self.session.scalars(select(Laboratory)).all())
        for lab in labs:
            inst = self.session.get(Institution, lab.institution_id)
            if country and (not inst or (inst.country or "").lower() != country.lower()):
                continue
            linked = opps_by_lab_name.get(lab.name.strip().lower(), [])
            res = match_supervisor_or_lab(
                user, laboratory=lab, institution=inst, linked_opportunities=linked
            )
            if accepting_only and res.accepting_evidence_status != "accepting_documented":
                continue
            if res.alignment_score < min_score:
                continue
            results.append(res)
            if persist:
                self.repo.upsert_supervisor_match(
                    SupervisorMatch(
                        user_profile_id=user.id,
                        professor_id=None,
                        laboratory_id=lab.id,
                        alignment_score=res.alignment_score,
                        confidence_score=res.confidence_score,
                        accepting_evidence_status=res.accepting_evidence_status,
                        explanation={
                            "summary": res.explanation,
                            "matched_topics": res.matched_topics,
                            "matched_methods": res.matched_methods,
                            "documented_programmes": res.documented_programmes,
                            "outreach_context": res.outreach_context,
                        },
                    )
                )

        results.sort(
            key=lambda r: (
                0 if r.accepting_evidence_status == "accepting_documented" else 1,
                -r.alignment_score,
                -r.confidence_score,
                r.name,
            )
        )
        top = results[:limit]

        return {
            "user_id": user.id,
            "total_matched": len(results),
            "returned": len(top),
            "matches": [
                {
                    "entity_type": r.entity_type,
                    "professor_id": r.professor_id,
                    "laboratory_id": r.laboratory_id,
                    "name": r.name,
                    "institution_name": r.institution_name,
                    "alignment_score": r.alignment_score,
                    "confidence_score": r.confidence_score,
                    "accepting_evidence_status": r.accepting_evidence_status,
                    "matched_topics": r.matched_topics,
                    "matched_methods": r.matched_methods,
                    "relevant_publications": r.relevant_publications,
                    "documented_programmes": r.documented_programmes,
                    "explanation": r.explanation,
                    "outreach_context": r.outreach_context,
                }
                for r in top
            ],
        }
