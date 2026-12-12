"""FastAPI backend service for Research Internship Intelligence."""

from __future__ import annotations

import base64
import binascii
import math
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src import __version__
from src.api.auth import (
    LoginRequest,
    RegisterRequest,
    TokenResponse,
    authenticate_user_from_claims,
    create_access_token,
    find_user_by_email,
    get_token_claims,
    hash_password,
    resolve_jwt_secret,
    user_public_summary,
    verify_password,
)
from src.api.security import (
    InMemoryRateLimiter,
    SecurityHeadersAndRateLimitMiddleware,
    enforce_single_process_beta,
    parse_cors_origins,
)
from src.config import ProjectConfig, load_config
from src.database.connection import DatabaseManager, get_database_manager
from src.database.models import (
    Application,
    ApplicationStatus,
    FundingCategory,
    Institution,
    Laboratory,
    Professor,
    RevokedToken,
    UserDocument,
    UserProfile,
    WorkArrangement,
)
from src.database.repository import Repository
from src.discovery.search_engine import DiscoveryEngine
from src.discovery.source_manager import SourceManager
from src.matching.engine import MatchFilters, MatchingEngine, build_opportunity_intelligence
from src.profiles.service import OnboardingRequest, ProfileUpdateRequest, UserProfileService


class DocumentUploadPayload(BaseModel):
    filename: str
    document_type: str = "cv"
    content_text: str | None = None
    content_base64: str | None = None
    mime_type: str | None = None


class DocumentReviewPayload(BaseModel):
    corrections: dict[str, Any] = Field(default_factory=dict)
    apply_to_profile: bool = True


class ExternalProfileConnectPayload(BaseModel):
    platform: str
    profile_url: str


class PrivacyUpdatePayload(BaseModel):
    store_cv_raw_text: bool | None = None
    allow_public_enrichment: bool | None = None
    allow_profile_for_matching: bool | None = None


class MatchRunPayload(BaseModel):
    discipline: str | None = None
    region: str | None = None
    country: str | None = None
    work_arrangement: WorkArrangement | None = None
    funding_category: FundingCategory | None = None
    eligibility_status: str | None = None
    exclude_ineligible: bool = False
    include_expired: bool = True
    official_only: bool = False
    min_score: float = Field(default=0.0, ge=0.0, le=100.0)
    prioritize_eligible: bool = True
    limit: int = Field(default=50, ge=1, le=200)


class ScoringWeightsPayload(BaseModel):
    weights: dict[str, float] = Field(default_factory=dict)


class AdminUserStatusPayload(BaseModel):
    is_active: bool


class ApplicationCreatePayload(BaseModel):
    opportunity_id: int | None = None
    professor_id: int | None = None
    institution_name: str | None = None
    programme_name: str | None = None
    opportunity_url: str | None = None
    status: ApplicationStatus = ApplicationStatus.DISCOVERED
    notes: str | None = None


class ApplicationUpdatePayload(BaseModel):
    status: ApplicationStatus | None = None
    notes: str | None = None
    final_result: str | None = None


def create_app(
    config: ProjectConfig | None = None,
    db_manager: DatabaseManager | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    cfg = config or load_config()
    jwt_secret = resolve_jwt_secret(cfg.settings)
    enforce_single_process_beta(cfg.settings)
    cors_origins = parse_cors_origins(cfg.settings.rii_cors_origins)
    manager = db_manager or get_database_manager(cfg.settings.rii_database_url)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        manager.create_tables()
        yield

    application = FastAPI(
        title="Research Internship Intelligence API",
        version=__version__,
        description=(
            "Open-source API for evidence-backed research internship discovery, "
            "funding verification, matching, and application tracking."
        ),
        lifespan=lifespan,
    )
    application.state.config = cfg
    application.state.db_manager = manager
    application.state.jwt_secret = jwt_secret

    rate_limiter = (
        InMemoryRateLimiter(
            auth_per_minute=cfg.settings.rii_rate_limit_auth_per_minute,
            default_per_minute=cfg.settings.rii_rate_limit_default_per_minute,
        )
        if cfg.settings.rii_rate_limit_enabled
        else None
    )
    application.add_middleware(
        SecurityHeadersAndRateLimitMiddleware,
        rate_limiter=rate_limiter,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    def get_db() -> Any:
        with manager.session_scope() as session:
            yield session

    def get_current_user(
        claims: dict[str, Any] = Depends(get_token_claims),
        session: Session = Depends(get_db),
    ) -> UserProfile:
        return authenticate_user_from_claims(session, claims)

    def require_admin(current_user: UserProfile = Depends(get_current_user)) -> UserProfile:
        if (current_user.role or "student") != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Administrator privileges required",
            )
        return current_user

    def verify_user_access(user_id: int, current_user: UserProfile) -> None:
        if current_user.id != user_id and (current_user.role or "student") != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to access this user's resources",
            )

    @application.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__, "env": cfg.settings.rii_env}

    # ------------------------------------------------------------------
    # Milestone 4.2: Authentication & Account Lifecycle
    # ------------------------------------------------------------------
    @application.post("/auth/register", status_code=201, response_model=TokenResponse)
    def register(
        payload: RegisterRequest,
        session: Session = Depends(get_db),
    ) -> TokenResponse:
        existing = find_user_by_email(session, payload.email)
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email already exists",
            )
        user = UserProfile(
            email=payload.email,
            password_hash=hash_password(payload.password),
            full_name=payload.full_name,
            educational_level=payload.educational_level,
            role="student",
            is_active=True,
            token_version=1,
            privacy_settings={
                "store_cv_raw_text": True,
                "allow_public_enrichment": True,
                "allow_profile_for_matching": True,
            },
        )
        session.add(user)
        try:
            session.flush()
        except IntegrityError as exc:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email already exists",
            ) from exc

        token, _jti, _exp = create_access_token(
            user,
            secret=jwt_secret,
            algorithm=cfg.settings.rii_jwt_algorithm,
            expire_minutes=cfg.settings.rii_jwt_expire_minutes,
        )
        return TokenResponse(
            access_token=token,
            expires_in=cfg.settings.rii_jwt_expire_minutes * 60,
            user=user_public_summary(user),
        )

    @application.post("/auth/login", response_model=TokenResponse)
    def login(
        payload: LoginRequest,
        session: Session = Depends(get_db),
    ) -> TokenResponse:
        user = find_user_by_email(session, payload.email)
        if user is None or not verify_password(payload.password, user.password_hash):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User account is inactive",
            )
        token, _jti, _exp = create_access_token(
            user,
            secret=jwt_secret,
            algorithm=cfg.settings.rii_jwt_algorithm,
            expire_minutes=cfg.settings.rii_jwt_expire_minutes,
        )
        return TokenResponse(
            access_token=token,
            expires_in=cfg.settings.rii_jwt_expire_minutes * 60,
            user=user_public_summary(user),
        )

    @application.post("/auth/logout")
    def logout(
        claims: dict[str, Any] = Depends(get_token_claims),
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> dict[str, bool]:
        jti = claims.get("jti")
        exp_ts = claims.get("exp")
        expires_at = (
            datetime.fromtimestamp(int(exp_ts), tz=UTC)
            if exp_ts is not None
            else datetime.now(UTC)
        )
        if jti and session.get(RevokedToken, jti) is None:
            session.add(
                RevokedToken(
                    jti=jti,
                    user_profile_id=current_user.id,
                    expires_at=expires_at,
                )
            )
            session.flush()
        return {"logged_out": True}

    @application.get("/auth/me")
    def auth_me(current_user: UserProfile = Depends(get_current_user)) -> dict[str, Any]:
        return user_public_summary(current_user)

    @application.get("/config/summary")
    def config_summary() -> dict[str, Any]:
        return {
            "enabled_platforms": list(cfg.enabled_platforms().keys()),
            "total_platforms": len(cfg.platforms),
            "disciplines_count": len(cfg.disciplines.disciplines),
            "allow_custom_disciplines": cfg.disciplines.allow_custom_disciplines,
            "default_currency": cfg.funding.default_currency,
            "scoring_weights": cfg.scoring.weights.model_dump(),
        }

    @application.get("/stats")
    def stats(
        session: Session = Depends(get_db),
        _admin: UserProfile = Depends(require_admin),
    ) -> dict[str, int]:
        return Repository(session).get_counts()

    @application.get("/admin/users")
    def admin_list_users(
        limit: int = Query(default=50, ge=1, le=200),
        session: Session = Depends(get_db),
        _admin: UserProfile = Depends(require_admin),
    ) -> list[dict[str, Any]]:
        users = session.scalars(select(UserProfile).limit(limit)).all()
        return [user_public_summary(u) for u in users]

    @application.patch("/admin/users/{user_id}/status")
    def admin_update_user_status(
        user_id: int,
        payload: AdminUserStatusPayload,
        session: Session = Depends(get_db),
        _admin: UserProfile = Depends(require_admin),
    ) -> dict[str, Any]:
        user = session.get(UserProfile, user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User profile not found")
        user.is_active = payload.is_active
        if not payload.is_active:
            user.token_version = int(user.token_version or 1) + 1
        session.flush()
        return user_public_summary(user)

    @application.get("/platforms")
    def list_platforms() -> list[dict[str, Any]]:
        return [
            {"key": key, **platform.model_dump()}
            for key, platform in cfg.platforms.items()
        ]

    @application.get("/disciplines")
    def list_disciplines() -> dict[str, Any]:
        return {
            "allow_custom_disciplines": cfg.disciplines.allow_custom_disciplines,
            "disciplines": [d.model_dump() for d in cfg.disciplines.disciplines],
        }

    @application.get("/funding-categories")
    def list_funding_categories() -> dict[str, Any]:
        return {
            code: spec.model_dump()
            for code, spec in cfg.funding.categories.items()
        }

    @application.get("/candidates")
    def list_candidates(
        country: str | None = None,
        limit: int = Query(default=50, ge=1, le=200),
        session: Session = Depends(get_db),
        _admin: UserProfile = Depends(require_admin),
    ) -> list[dict[str, Any]]:
        candidates = Repository(session).list_candidates(country=country, limit=limit)
        return [
            {
                "id": c.id,
                "full_name": c.full_name,
                "current_institution": c.current_institution,
                "degree": c.degree,
                "academic_level": c.academic_level,
                "country": c.country,
                "primary_pathway": c.primary_pathway,
                "verification_tier": c.verification_tier,
                "claim_status": c.claim_status,
                "confidence_score": c.confidence_score,
            }
            for c in candidates
        ]

    @application.delete("/candidates/{candidate_id}")
    def delete_candidate(
        candidate_id: int,
        session: Session = Depends(get_db),
        _admin: UserProfile = Depends(require_admin),
    ) -> dict[str, bool]:
        deleted = Repository(session).delete_candidate_profile(candidate_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Candidate profile not found")
        return {"deleted": True}

    @application.get("/opportunities")
    def list_opportunities(
        discipline: str | None = None,
        region: str | None = None,
        country: str | None = None,
        work_arrangement: WorkArrangement | None = None,
        funding_category: FundingCategory | None = None,
        international_only: bool = False,
        include_expired: bool = True,
        laboratory_id: int | None = None,
        professor_id: int | None = None,
        limit: int = Query(default=50, ge=1, le=200),
        session: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        repo = Repository(session)
        opps = repo.list_opportunities(
            discipline=discipline,
            region=region,
            country=country,
            work_arrangement=work_arrangement,
            funding_category=funding_category,
            international_only=international_only,
            include_expired=include_expired,
            laboratory_id=laboratory_id,
            professor_id=professor_id,
            limit=limit,
        )
        from src.matching.eligibility import is_opportunity_expired

        return [
            {
                "id": o.id,
                "title": o.title,
                "programme_name": o.programme_name,
                "discipline": o.discipline,
                "disciplines": o.disciplines or [o.discipline],
                "institution_id": o.institution_id,
                "institution_name": o.institution.name if o.institution else None,
                "laboratory_id": o.laboratory_id,
                "laboratory_name": o.laboratory.name if o.laboratory else o.laboratory_name,
                "professor_id": o.professor_id,
                "supervisor_name": o.professor.full_name if o.professor else o.supervisor_name,
                "region": o.region,
                "country": o.country,
                "work_arrangement": o.work_arrangement.value,
                "open_to_international": o.open_to_international,
                "undergraduate_eligible": o.undergraduate_eligible,
                "graduate_eligible": o.graduate_eligible,
                "funding_category": o.funding_category.value,
                "monthly_stipend": o.monthly_stipend,
                "currency": o.currency,
                "application_deadline": o.application_deadline,
                "duration_text": o.duration_text,
                "required_skills": o.required_skills or [],
                "is_expired": is_opportunity_expired(o),
                "official_url": o.official_url,
                "source_urls": o.source_urls or ([o.official_url] if o.official_url else []),
            }
            for o in opps
        ]

    @application.get("/laboratories")
    def list_laboratories(
        limit: int = Query(default=100, ge=1, le=200),
        session: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        labs = Repository(session).list_laboratories(limit=limit)
        return [
            {
                "id": lab.id,
                "institution_id": lab.institution_id,
                "institution_name": lab.institution.name if lab.institution else None,
                "name": lab.name,
                "research_areas": lab.research_areas or [],
                "website": lab.website,
                "accepts_undergraduates_evidence": lab.accepts_undergraduates_evidence,
                "opportunity_count": len(lab.opportunities or []),
                "professor_count": len(lab.professors or []),
            }
            for lab in labs
        ]

    @application.get("/professors")
    def list_professors(
        limit: int = Query(default=100, ge=1, le=200),
        session: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        profs = Repository(session).list_professors(limit=limit)
        return [
            {
                "id": prof.id,
                "institution_id": prof.institution_id,
                "institution_name": prof.institution.name if prof.institution else None,
                "laboratory_id": prof.laboratory_id,
                "laboratory_name": prof.laboratory.name if prof.laboratory else None,
                "full_name": prof.full_name,
                "department": prof.department,
                "research_areas": prof.research_areas or [],
                "lab_website": prof.lab_website,
                "official_contact_url": prof.official_contact_url,
                "accepting_status": prof.accepting_status,
                "undergrad_supervision_evidence": prof.undergrad_supervision_evidence,
            }
            for prof in profs
        ]

    @application.get("/sources")
    def list_sources(
        platform: str | None = None,
        limit: int = Query(default=50, ge=1, le=200),
        session: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        sources = Repository(session).list_discovered_sources(platform=platform, limit=limit)
        return [
            {
                "id": s.id,
                "platform": s.platform,
                "source_url": s.source_url,
                "title": s.title,
                "retrieved_at": s.retrieved_at.isoformat(),
            }
            for s in sources
        ]

    @application.post("/discover")
    def trigger_discovery(
        discipline: str | None = None,
        platform: str | None = None,
        limit: int = Query(default=10, ge=1, le=50),
        max_queries_per_platform: int = Query(default=2, ge=1, le=20),
        _admin: UserProfile = Depends(require_admin),
    ) -> dict[str, Any]:
        if platform and platform not in cfg.platforms:
            raise HTTPException(status_code=400, detail=f"Unknown platform '{platform}'")
        engine = DiscoveryEngine(cfg, manager)
        summary = engine.run(
            disciplines=[cfg.resolve_discipline(discipline).name] if discipline else None,
            platforms=[platform] if platform else None,
            per_query_limit=limit,
            max_queries_per_platform=max_queries_per_platform,
        )
        return {
            "total_new_sources": summary.total_new_sources,
            "total_candidates": summary.total_candidates,
            "platforms": {
                k: {
                    "status": v.status,
                    "status_reason": v.status_reason,
                    "new_sources": v.new_sources,
                    "duplicates_skipped": v.duplicates_skipped,
                }
                for k, v in summary.platforms.items()
            },
        }

    # ------------------------------------------------------------------
    # Milestone 3 & Phase 4: User Onboarding, CV Intelligence & Profiles
    # ------------------------------------------------------------------
    @application.post("/users/onboard", status_code=200)
    def onboard_user(
        payload: OnboardingRequest,
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        svc = UserProfileService(session, cfg)
        try:
            profile = svc.apply_onboarding(current_user, payload)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return svc.generate_profile_summary(profile.id) or {}

    @application.get("/users/{user_id}/profile")
    def get_user_profile(
        user_id: int,
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        verify_user_access(user_id, current_user)
        summary = UserProfileService(session, cfg).generate_profile_summary(user_id)
        if summary is None:
            raise HTTPException(status_code=404, detail="User profile not found")
        return summary

    @application.patch("/users/{user_id}/profile")
    def update_user_profile(
        user_id: int,
        payload: ProfileUpdateRequest,
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        verify_user_access(user_id, current_user)
        svc = UserProfileService(session, cfg)
        updated = svc.update_profile(user_id, payload)
        if updated is None:
            raise HTTPException(status_code=404, detail="User profile not found")
        return svc.generate_profile_summary(user_id) or {}

    @application.get("/users/{user_id}/readiness")
    def get_user_readiness(
        user_id: int,
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        verify_user_access(user_id, current_user)
        summary = UserProfileService(session, cfg).generate_profile_summary(user_id)
        if summary is None:
            raise HTTPException(status_code=404, detail="User profile not found")
        return summary["research_readiness"]

    @application.post("/users/{user_id}/documents", status_code=201)
    def upload_user_document(
        user_id: int,
        payload: DocumentUploadPayload,
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        verify_user_access(user_id, current_user)
        safe_filename = Path(payload.filename).name.strip()
        if not safe_filename or safe_filename != payload.filename.strip():
            raise HTTPException(status_code=400, detail="Invalid filename")
        allowed_extensions = {".txt", ".md", ".csv", ".json", ".docx", ".pdf"}
        if Path(safe_filename).suffix.lower() not in allowed_extensions:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file extension. Allowed: {sorted(allowed_extensions)}",
            )

        max_upload_bytes = cfg.settings.rii_max_upload_bytes
        if payload.content_base64:
            max_b64_len = math.ceil(max_upload_bytes * 4 / 3) + 4
            if len(payload.content_base64) > max_b64_len:
                raise HTTPException(
                    status_code=413,
                    detail=f"Uploaded document exceeds maximum size of {max_upload_bytes} bytes",
                )
            try:
                raw_bytes = base64.b64decode(payload.content_base64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise HTTPException(status_code=400, detail="Invalid base64 document content") from exc
        elif payload.content_text is not None:
            raw_bytes = payload.content_text.encode("utf-8")
        else:
            raise HTTPException(status_code=400, detail="Provide content_text or content_base64")

        if len(raw_bytes) > max_upload_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"Uploaded document exceeds maximum size of {max_upload_bytes} bytes",
            )

        svc = UserProfileService(session, cfg)
        try:
            doc = svc.upload_and_parse_document(
                user_id,
                filename=safe_filename,
                content_bytes=raw_bytes,
                document_type=payload.document_type,
                mime_type=payload.mime_type,
            )
        except ValueError as exc:
            msg = str(exc)
            if "not found" in msg.lower():
                raise HTTPException(status_code=404, detail=msg) from exc
            raise HTTPException(status_code=413, detail=msg) from exc
        return {
            "document_id": doc.id,
            "filename": doc.filename,
            "document_type": doc.document_type,
            "extraction_status": doc.extraction_status,
            "reviewed_by_user": doc.reviewed_by_user,
            "extracted_data": doc.extracted_data,
        }

    @application.post("/users/{user_id}/documents/{document_id}/review")
    def review_user_document(
        user_id: int,
        document_id: int,
        payload: DocumentReviewPayload,
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        verify_user_access(user_id, current_user)
        svc = UserProfileService(session, cfg)
        try:
            doc, _profile = svc.review_and_apply_document(
                user_id,
                document_id,
                corrections=payload.corrections,
                apply_to_profile=payload.apply_to_profile,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {
            "document_id": doc.id,
            "extraction_status": doc.extraction_status,
            "reviewed_by_user": doc.reviewed_by_user,
            "profile": svc.generate_profile_summary(user_id),
        }

    @application.get("/users/{user_id}/documents")
    def list_user_documents(
        user_id: int,
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        verify_user_access(user_id, current_user)
        if UserProfileService(session, cfg).get_profile(user_id) is None:
            raise HTTPException(status_code=404, detail="User profile not found")
        docs = session.scalars(
            select(UserDocument).where(UserDocument.user_profile_id == user_id)
        ).all()
        return [
            {
                "id": d.id,
                "filename": d.filename,
                "document_type": d.document_type,
                "extraction_status": d.extraction_status,
                "reviewed_by_user": d.reviewed_by_user,
                "uploaded_at": d.uploaded_at.isoformat(),
            }
            for d in docs
        ]

    @application.delete("/users/{user_id}/documents/{document_id}")
    def delete_user_document(
        user_id: int,
        document_id: int,
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> dict[str, bool]:
        verify_user_access(user_id, current_user)
        doc = session.get(UserDocument, document_id)
        if doc is None or doc.user_profile_id != user_id:
            raise HTTPException(status_code=404, detail="Document not found")
        session.delete(doc)
        session.flush()
        return {"deleted": True}

    @application.post("/users/{user_id}/external-profiles/connect")
    def connect_external_profile(
        user_id: int,
        payload: ExternalProfileConnectPayload,
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        verify_user_access(user_id, current_user)
        svc = UserProfileService(session, cfg)
        sm = SourceManager(cfg)
        try:
            ext = svc.connect_external_profile(
                user_id,
                platform=payload.platform,
                profile_url=payload.profile_url,
                source_manager=sm,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        finally:
            sm.close()
        return {
            "id": ext.id,
            "platform": ext.platform,
            "profile_url": ext.profile_url,
            "verification_status": ext.verification_status,
            "verification_reason": ext.verification_reason,
            "imported_data": ext.imported_data,
        }

    @application.delete("/users/{user_id}/external-profiles/{external_id}")
    def disconnect_external_profile(
        user_id: int,
        external_id: int,
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> dict[str, bool]:
        verify_user_access(user_id, current_user)
        ok = UserProfileService(session, cfg).disconnect_external_profile(user_id, external_id)
        if not ok:
            raise HTTPException(status_code=404, detail="External profile not found")
        return {"disconnected": True}

    @application.patch("/users/{user_id}/privacy")
    def update_user_privacy(
        user_id: int,
        payload: PrivacyUpdatePayload,
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        verify_user_access(user_id, current_user)
        updates = payload.model_dump(exclude_none=True)
        updated = UserProfileService(session, cfg).update_privacy_settings(user_id, updates)
        if updated is None:
            raise HTTPException(status_code=404, detail="User profile not found")
        return {"user_id": user_id, "privacy_settings": updated.privacy_settings}

    @application.get("/users/{user_id}/export")
    def export_user_data(
        user_id: int,
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        verify_user_access(user_id, current_user)
        data = UserProfileService(session, cfg).export_user_data(user_id)
        if data is None:
            raise HTTPException(status_code=404, detail="User profile not found")
        return data

    @application.delete("/users/{user_id}")
    def delete_user_account(
        user_id: int,
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> dict[str, bool]:
        verify_user_access(user_id, current_user)
        deleted = UserProfileService(session, cfg).delete_user_account(user_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="User profile not found")
        return {"deleted": True}

    @application.get("/users/{user_id}/matching-readiness")
    def get_matching_readiness(
        user_id: int,
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        verify_user_access(user_id, current_user)
        try:
            payload = UserProfileService(session, cfg).build_matching_readiness_payload(user_id)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if payload is None:
            raise HTTPException(status_code=404, detail="User profile not found")
        return payload

    # ------------------------------------------------------------------
    # Milestone 4: Opportunity Intelligence, Matching, Ranking & Supervisors
    # ------------------------------------------------------------------
    @application.get("/opportunities/{opportunity_id}")
    def get_opportunity_detail(
        opportunity_id: int, session: Session = Depends(get_db)
    ) -> dict[str, Any]:
        opp = Repository(session).get_opportunity(opportunity_id)
        if opp is None:
            raise HTTPException(status_code=404, detail="Opportunity not found")
        return build_opportunity_intelligence(session, opp)

    @application.patch("/users/{user_id}/scoring-weights")
    def update_user_scoring_weights(
        user_id: int,
        payload: ScoringWeightsPayload,
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        verify_user_access(user_id, current_user)
        repo = Repository(session)
        user = repo.get_user_profile(user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User profile not found")
        if not user.is_active:
            raise HTTPException(status_code=403, detail="User profile is inactive")
        valid_keys = set(cfg.scoring.weights.model_dump().keys())
        cleaned = {
            k: float(v)
            for k, v in payload.weights.items()
            if k in valid_keys
            and isinstance(v, (int, float))
            and not isinstance(v, bool)
            and math.isfinite(float(v))
            and float(v) >= 0
        }
        if not cleaned or sum(cleaned.values()) <= 0:
            raise HTTPException(status_code=400, detail="Provide valid positive scoring weights")
        user.custom_scoring_weights = cleaned
        session.flush()
        from src.matching.scoring import resolve_weights

        return {"user_id": user_id, "custom_scoring_weights": user.custom_scoring_weights, "normalized_weights": resolve_weights(user, cfg)}

    @application.post("/users/{user_id}/matches/run")
    def run_opportunity_matching(
        user_id: int,
        payload: MatchRunPayload | None = None,
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        verify_user_access(user_id, current_user)
        body = payload or MatchRunPayload()
        engine = MatchingEngine(session, cfg)
        filters = MatchFilters(
            discipline=body.discipline,
            region=body.region,
            country=body.country,
            work_arrangement=body.work_arrangement,
            funding_category=body.funding_category,
            eligibility_status=body.eligibility_status,
            exclude_ineligible=body.exclude_ineligible,
            include_expired=body.include_expired,
            official_only=body.official_only,
            min_score=body.min_score,
            prioritize_eligible=body.prioritize_eligible,
            limit=body.limit,
        )
        try:
            return engine.rank_opportunities(user_id, filters=filters, persist=True)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @application.get("/users/{user_id}/matches")
    def list_user_matches(
        user_id: int,
        eligibility_status: str | None = None,
        min_score: float = Query(default=0.0, ge=0.0, le=100.0),
        prioritize_eligible: bool = Query(default=True),
        limit: int = Query(default=50, ge=1, le=200),
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        verify_user_access(user_id, current_user)
        repo = Repository(session)
        user = repo.get_user_profile(user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User profile not found")
        if not user.is_active or not (user.privacy_settings or {}).get("allow_profile_for_matching", True):
            raise HTTPException(status_code=403, detail="User privacy settings prohibit matching")
        valid_statuses = {
            "eligible",
            "likely_eligible",
            "eligibility_uncertain",
            "ineligible",
            "insufficient_information",
        }
        if eligibility_status and eligibility_status not in valid_statuses:
            raise HTTPException(status_code=400, detail=f"Invalid eligibility_status '{eligibility_status}'")
        matches = repo.list_opportunity_matches(
            user_id,
            eligibility_status=eligibility_status,
            min_score=min_score,
            prioritize_eligible=prioritize_eligible,
            limit=limit,
        )
        return [
            {
                "id": m.id,
                "user_id": m.user_profile_id,
                "opportunity_id": m.opportunity_id,
                "eligibility_status": m.eligibility_status,
                "overall_score": m.overall_score,
                "confidence_score": m.confidence_score,
                "match_classification": m.match_classification,
                "dimension_scores": m.dimension_scores,
                "eligibility_details": m.eligibility_details,
                "explanation": m.explanation,
                "skill_gaps": m.skill_gaps,
                "recommendations": m.recommendations,
                "updated_at": m.updated_at.isoformat(),
            }
            for m in matches
        ]

    @application.get("/users/{user_id}/matches/{opportunity_id}")
    def get_single_opportunity_match(
        user_id: int,
        opportunity_id: int,
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        verify_user_access(user_id, current_user)
        engine = MatchingEngine(session, cfg)
        try:
            user = engine._require_matchable_user(user_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        opp = Repository(session).get_opportunity(opportunity_id)
        if opp is None:
            raise HTTPException(status_code=404, detail="Opportunity not found")
        return engine.evaluate_opportunity(user, opp, persist=True)

    @application.post("/users/{user_id}/supervisor-matches/run")
    def run_supervisor_matching(
        user_id: int,
        country: str | None = None,
        accepting_only: bool = False,
        min_score: float = Query(default=0.0, ge=0.0, le=100.0),
        limit: int = Query(default=25, ge=1, le=200),
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        verify_user_access(user_id, current_user)
        engine = MatchingEngine(session, cfg)
        try:
            return engine.match_supervisors_and_labs(
                user_id,
                country=country,
                accepting_only=accepting_only,
                min_score=min_score,
                limit=limit,
                persist=True,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @application.get("/users/{user_id}/supervisor-matches")
    def list_supervisor_matches(
        user_id: int,
        min_score: float = Query(default=0.0, ge=0.0, le=100.0),
        limit: int = Query(default=25, ge=1, le=200),
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        verify_user_access(user_id, current_user)
        repo = Repository(session)
        user = repo.get_user_profile(user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User profile not found")
        if not user.is_active or not (user.privacy_settings or {}).get("allow_profile_for_matching", True):
            raise HTTPException(status_code=403, detail="User privacy settings prohibit matching")
        matches = repo.list_supervisor_matches(user_id, min_score=min_score, limit=limit)
        return [
            {
                "id": m.id,
                "user_id": m.user_profile_id,
                "professor_id": m.professor_id,
                "laboratory_id": m.laboratory_id,
                "alignment_score": m.alignment_score,
                "confidence_score": m.confidence_score,
                "accepting_evidence_status": m.accepting_evidence_status,
                "explanation": m.explanation,
                "created_at": m.created_at.isoformat(),
            }
            for m in matches
        ]

    # ------------------------------------------------------------------
    # Student Application Tracking (Discover -> Match -> Apply)
    # ------------------------------------------------------------------
    @application.get("/users/{user_id}/applications")
    def list_user_applications(
        user_id: int,
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        verify_user_access(user_id, current_user)
        apps = Repository(session).list_applications(user_id)
        return [
            {
                "id": a.id,
                "user_id": a.user_profile_id,
                "opportunity_id": a.opportunity_id,
                "professor_id": a.professor_id,
                "institution_name": a.institution_name,
                "programme_name": a.programme_name,
                "opportunity_url": a.opportunity_url,
                "deadline": a.deadline,
                "funding_summary": a.funding_summary,
                "required_documents": a.required_documents or [],
                "status": a.status.value,
                "notes": a.notes,
                "final_result": a.final_result,
                "updated_at": a.updated_at.isoformat(),
            }
            for a in apps
        ]

    @application.post("/users/{user_id}/applications", status_code=201)
    def create_user_application(
        user_id: int,
        payload: ApplicationCreatePayload,
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        verify_user_access(user_id, current_user)
        repo = Repository(session)
        user = repo.get_user_profile(user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User profile not found")

        opp = repo.get_opportunity(payload.opportunity_id) if payload.opportunity_id else None
        if payload.opportunity_id is not None and opp is None:
            raise HTTPException(status_code=404, detail="Opportunity not found")

        # Return existing tracked application for the same opportunity instead of duplicating
        if opp is not None:
            existing = next(
                (a for a in repo.list_applications(user_id) if a.opportunity_id == opp.id),
                None,
            )
            if existing is not None:
                if payload.status != ApplicationStatus.DISCOVERED:
                    existing.status = payload.status
                if payload.notes:
                    existing.notes = payload.notes
                session.flush()
                return {
                    "id": existing.id,
                    "opportunity_id": existing.opportunity_id,
                    "institution_name": existing.institution_name,
                    "programme_name": existing.programme_name,
                    "opportunity_url": existing.opportunity_url,
                    "deadline": existing.deadline,
                    "status": existing.status.value,
                    "notes": existing.notes,
                    "updated_at": existing.updated_at.isoformat(),
                }

        inst_name = (
            (opp.institution.name if opp and opp.institution else None)
            or payload.institution_name
            or "Research Institution"
        )
        prog_name = (opp.title if opp else None) or payload.programme_name
        if not prog_name:
            raise HTTPException(status_code=400, detail="Provide opportunity_id or programme_name")

        manual_url = (payload.opportunity_url or "").strip() or None
        if manual_url is not None:
            from urllib.parse import urlparse

            parsed_u = urlparse(manual_url)
            if parsed_u.scheme.lower() not in ("http", "https") or not parsed_u.netloc:
                raise HTTPException(status_code=400, detail="opportunity_url must be a valid http(s) URL")

        funding_summary = None
        if opp is not None:
            funding_summary = f"Category {opp.funding_category.value}"
            if opp.monthly_stipend:
                funding_summary += f" ({opp.monthly_stipend} {opp.currency or ''}/month)".rstrip()

        app_record = repo.add_application(
            Application(
                user_profile_id=user_id,
                opportunity_id=opp.id if opp else None,
                professor_id=payload.professor_id or (opp.professor_id if opp else None),
                institution_name=inst_name,
                programme_name=prog_name,
                opportunity_url=(opp.official_url if opp else None) or manual_url,
                deadline=opp.application_deadline if opp else None,
                funding_summary=funding_summary,
                required_documents=(opp.required_documents or []) if opp else [],
                status=payload.status,
                notes=payload.notes,
            )
        )
        return {
            "id": app_record.id,
            "opportunity_id": app_record.opportunity_id,
            "institution_name": app_record.institution_name,
            "programme_name": app_record.programme_name,
            "opportunity_url": app_record.opportunity_url,
            "deadline": app_record.deadline,
            "status": app_record.status.value,
            "notes": app_record.notes,
            "updated_at": app_record.updated_at.isoformat(),
        }

    @application.patch("/users/{user_id}/applications/{app_id}")
    def update_user_application(
        user_id: int,
        app_id: int,
        payload: ApplicationUpdatePayload,
        current_user: UserProfile = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        verify_user_access(user_id, current_user)
        repo = Repository(session)
        app_record = repo.get_application(app_id)
        if app_record is None or app_record.user_profile_id != user_id:
            raise HTTPException(status_code=404, detail="Application not found")
        if payload.status is not None:
            app_record.status = payload.status
        if payload.notes is not None:
            app_record.notes = payload.notes
        if payload.final_result is not None:
            app_record.final_result = payload.final_result
        session.flush()
        return {
            "id": app_record.id,
            "opportunity_id": app_record.opportunity_id,
            "institution_name": app_record.institution_name,
            "programme_name": app_record.programme_name,
            "status": app_record.status.value,
            "notes": app_record.notes,
            "final_result": app_record.final_result,
            "updated_at": app_record.updated_at.isoformat(),
        }

    # ------------------------------------------------------------------
    # Frontend Static Web Application (Single-Origin Beta UI)
    # ------------------------------------------------------------------
    frontend_dir = cfg.root_dir / "frontend"
    if frontend_dir.exists() and (frontend_dir / "index.html").exists():
        application.mount("/static", StaticFiles(directory=str(frontend_dir)), name="static")

        @application.get("/", include_in_schema=False)
        def frontend_index() -> FileResponse:
            return FileResponse(str(frontend_dir / "index.html"))

    return application


def __getattr__(name: str) -> Any:
    """Lazily instantiate default ASGI app so importing create_app() does not require env secrets."""
    if name == "app":
        return create_app()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
