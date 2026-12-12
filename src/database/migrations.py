"""Versioned, idempotent SQLAlchemy schema migrations preserving existing data."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from sqlalchemy import Engine, inspect, text

from src.database.models import Base


@dataclass(frozen=True)
class MigrationStep:
    """Single versioned migration step."""

    version: str
    description: str
    apply: Callable[[Engine], None]


def _add_missing_columns(
    engine: Engine,
    table_name: str,
    columns: list[tuple[str, str]],
) -> None:
    """Add missing columns to an existing table without touching existing rows."""
    inspector = inspect(engine)
    if not inspector.has_table(table_name):
        return
    existing = {col["name"] for col in inspector.get_columns(table_name)}
    with engine.begin() as conn:
        for col_name, col_ddl in columns:
            if col_name not in existing:
                conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_ddl}"))


def _migration_001_m25_verification_and_evidence(engine: Engine) -> None:
    _add_missing_columns(
        engine,
        "evidence_records",
        [
            ("claim_status", "VARCHAR(32) DEFAULT 'unknown'"),
            ("confidence_score", "FLOAT DEFAULT 0.5"),
            ("source_timestamp", "VARCHAR(64)"),
        ],
    )
    _add_missing_columns(
        engine,
        "candidate_profiles",
        [
            ("verification_tier", "VARCHAR(64) DEFAULT 'general_academic_profile'"),
            ("verification_evidence_summary", "TEXT"),
            ("confidence_score", "FLOAT DEFAULT 0.5"),
            ("claim_status", "VARCHAR(32) DEFAULT 'unknown'"),
            ("research_interests", "JSON DEFAULT '[]'"),
            ("disciplines", "JSON DEFAULT '[]'"),
        ],
    )
    _add_missing_columns(
        engine,
        "research_experiences",
        [
            ("experience_status", "VARCHAR(32) DEFAULT 'reported'"),
            ("research_topic", "VARCHAR(255)"),
            ("funding_summary", "VARCHAR(255)"),
            ("application_pathway", "VARCHAR(128)"),
            ("selection_process", "TEXT"),
            ("academic_requirements", "TEXT"),
            ("technical_skills", "JSON DEFAULT '[]'"),
            ("project_experience", "JSON DEFAULT '[]'"),
            ("confidence_score", "FLOAT DEFAULT 0.5"),
        ],
    )
    _add_missing_columns(
        engine,
        "opportunities",
        [
            ("duration_text", "VARCHAR(128)"),
            ("laboratory_name", "VARCHAR(255)"),
            ("supervisor_name", "VARCHAR(255)"),
            ("research_topic", "VARCHAR(255)"),
            ("application_pathway", "VARCHAR(128)"),
            ("selection_process", "TEXT"),
            ("academic_requirements", "TEXT"),
            ("required_skills", "JSON DEFAULT '[]'"),
            ("claim_status", "VARCHAR(32) DEFAULT 'unknown'"),
            ("confidence_score", "FLOAT DEFAULT 0.5"),
        ],
    )


def _migration_002_m3_user_onboarding_and_profiles(engine: Engine) -> None:
    _add_missing_columns(
        engine,
        "user_profiles",
        [
            ("full_name", "VARCHAR(255)"),
            ("email", "VARCHAR(255)"),
            ("country_of_residence", "VARCHAR(128)"),
            ("nationality", "VARCHAR(128)"),
            ("expected_graduation_year", "INTEGER"),
            ("major_specialisation", "VARCHAR(255)"),
            ("relevant_coursework", "JSON DEFAULT '[]'"),
            ("academic_achievements", "JSON DEFAULT '[]'"),
            ("scholarships_awards", "JSON DEFAULT '[]'"),
            ("previous_research_experience", "JSON DEFAULT '[]'"),
            ("publications", "JSON DEFAULT '[]'"),
            ("research_projects", "JSON DEFAULT '[]'"),
            ("research_experience_level", "VARCHAR(64) DEFAULT 'none'"),
            ("linkedin_url", "VARCHAR(1024)"),
            ("google_scholar_url", "VARCHAR(1024)"),
            ("researchgate_url", "VARCHAR(1024)"),
            ("publication_links", "JSON DEFAULT '[]'"),
            ("standardized_skills", "JSON DEFAULT '[]'"),
            ("discipline_keys", "JSON DEFAULT '[]'"),
            ("eligibility_profile", "JSON DEFAULT '{}'"),
            ("funding_requirement", "VARCHAR(64) DEFAULT 'any'"),
            ("preferred_countries", "JSON DEFAULT '[]'"),
            ("source_attribution", "JSON DEFAULT '{}'"),
            ("profile_completion_pct", "FLOAT DEFAULT 0.0"),
            ("readiness_report", "JSON"),
            ("privacy_settings", "JSON DEFAULT '{}'"),
            ("is_active", "BOOLEAN DEFAULT 1"),
        ],
    )


def _migration_003_m4_matching_and_opportunity_intel(engine: Engine) -> None:
    _add_missing_columns(
        engine,
        "opportunities",
        [
            ("application_instructions", "TEXT"),
            ("source_type", "VARCHAR(32) DEFAULT 'official'"),
            ("last_verified_at", "DATETIME"),
            ("is_expired", "BOOLEAN DEFAULT 0"),
        ],
    )


MIGRATIONS: list[MigrationStep] = [
    MigrationStep(
        version="001_m25_verification_and_evidence",
        description="Add Milestone 2.5 candidate verification tiers, evidence intelligence, and claim status columns",
        apply=_migration_001_m25_verification_and_evidence,
    ),
    MigrationStep(
        version="002_m3_user_onboarding_and_profiles",
        description="Add Milestone 3 user onboarding, CV intelligence, readiness, and Phase 4 matching fields",
        apply=_migration_002_m3_user_onboarding_and_profiles,
    ),
    MigrationStep(
        version="003_m4_matching_and_opportunity_intel",
        description="Add Milestone 4 opportunity intelligence fields and match persistence tables",
        apply=_migration_003_m4_matching_and_opportunity_intel,
    ),
]


def run_migrations(engine: Engine) -> list[str]:
    """Ensure all tables exist and apply any pending schema migrations."""
    Base.metadata.create_all(bind=engine)
    applied: list[str] = []

    with engine.begin() as conn:
        rows = conn.execute(text("SELECT version FROM schema_migrations")).fetchall()
        existing_versions = {row[0] for row in rows}

    for step in MIGRATIONS:
        if step.version in existing_versions:
            continue
        step.apply(engine)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO schema_migrations (version, description, applied_at) "
                    "VALUES (:version, :description, CURRENT_TIMESTAMP)"
                ),
                {"version": step.version, "description": step.description},
            )
        applied.append(step.version)

    return applied
