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
    rollback: Callable[[Engine], None] | None = None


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


def _migration_004_m42_auth_and_security(engine: Engine) -> None:
    """Add authentication columns, safe email uniqueness index, and revoked_tokens table."""
    _add_missing_columns(
        engine,
        "user_profiles",
        [
            ("password_hash", "VARCHAR(255)"),
            ("role", "VARCHAR(32) DEFAULT 'student'"),
            ("token_version", "INTEGER DEFAULT 1"),
        ],
    )

    inspector = inspect(engine)
    if inspector.has_table("user_profiles"):
        with engine.begin() as conn:
            duplicates = conn.execute(
                text(
                    "SELECT LOWER(TRIM(email)) AS norm_email, COUNT(*) AS cnt "
                    "FROM user_profiles "
                    "WHERE email IS NOT NULL AND TRIM(email) != '' "
                    "GROUP BY LOWER(TRIM(email)) "
                    "HAVING COUNT(*) > 1"
                )
            ).fetchall()
            if duplicates:
                dup_list = ", ".join(f"{row[0]} ({row[1]})" for row in duplicates)
                raise RuntimeError(
                    "Cannot add email uniqueness constraint: duplicate non-null emails exist "
                    f"in user_profiles: {dup_list}. Resolve duplicates manually without deleting "
                    "or silently merging accounts."
                )

            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_user_profiles_email_lower "
                    "ON user_profiles (LOWER(TRIM(email))) "
                    "WHERE email IS NOT NULL AND TRIM(email) != ''"
                )
            )

    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS revoked_tokens ("
                "jti VARCHAR(64) PRIMARY KEY, "
                "user_profile_id INTEGER REFERENCES user_profiles(id) ON DELETE CASCADE, "
                "revoked_at DATETIME, "
                "expires_at DATETIME"
                ")"
            )
        )


def _rollback_004_m42_auth_and_security(engine: Engine) -> None:
    """Reverse migration 004: drop email unique index, revoked_tokens, and auth columns."""
    inspector = inspect(engine)
    with engine.begin() as conn:
        conn.execute(text("DROP INDEX IF EXISTS uq_user_profiles_email_lower"))
        conn.execute(text("DROP TABLE IF EXISTS revoked_tokens"))
        if inspector.has_table("user_profiles"):
            existing = {col["name"] for col in inspector.get_columns("user_profiles")}
            for col_name in ("token_version", "role", "password_hash"):
                if col_name in existing:
                    conn.execute(text(f"ALTER TABLE user_profiles DROP COLUMN {col_name}"))


def _migration_005_m43_multidisciplinary_opportunities(engine: Engine) -> None:
    """Add multi-discipline, multi-source URLs, and first_discovered_at to opportunities."""
    _add_missing_columns(
        engine,
        "opportunities",
        [
            ("disciplines", "JSON DEFAULT '[]'"),
            ("source_urls", "JSON DEFAULT '[]'"),
            ("first_discovered_at", "DATETIME"),
        ],
    )
    inspector = inspect(engine)
    if inspector.has_table("opportunities"):
        with engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE opportunities "
                    "SET first_discovered_at = COALESCE(first_discovered_at, last_verified_at, created_at) "
                    "WHERE first_discovered_at IS NULL"
                )
            )


def _rollback_005_m43_multidisciplinary_opportunities(engine: Engine) -> None:
    """Reverse migration 005."""
    inspector = inspect(engine)
    if inspector.has_table("opportunities"):
        existing = {col["name"] for col in inspector.get_columns("opportunities")}
        with engine.begin() as conn:
            for col_name in ("first_discovered_at", "source_urls", "disciplines"):
                if col_name in existing:
                    conn.execute(text(f"ALTER TABLE opportunities DROP COLUMN {col_name}"))


def _migration_006_m45_opportunity_lab_link(engine: Engine) -> None:
    """Add laboratory_id FK to opportunities for Milestone 4.5 lab-opportunity linking."""
    _add_missing_columns(
        engine,
        "opportunities",
        [("laboratory_id", "INTEGER REFERENCES laboratories(id) ON DELETE SET NULL")],
    )


def _rollback_006_m45_opportunity_lab_link(engine: Engine) -> None:
    """Reverse migration 006."""
    inspector = inspect(engine)
    if not inspector.has_table("opportunities"):
        return
    cols = inspector.get_columns("opportunities")
    existing = {col["name"] for col in cols}
    if "laboratory_id" not in existing:
        return
    if engine.dialect.name != "sqlite":
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE opportunities DROP COLUMN laboratory_id"))
        return

    # SQLite cannot DROP COLUMN when it appears in a FOREIGN KEY definition; rebuild table without it.
    keep_cols = [c["name"] for c in cols if c["name"] != "laboratory_id"]
    col_list = ", ".join(keep_cols)
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys=OFF"))
        conn.execute(text("DROP INDEX IF EXISTS ix_opportunities_laboratory_id"))
        col_defs: list[str] = []
        for c in cols:
            if c["name"] == "laboratory_id":
                continue
            nullable = "" if c["nullable"] else " NOT NULL"
            pk = " PRIMARY KEY" if c.get("primary_key") else ""
            default = f" DEFAULT {c['default']}" if c.get("default") is not None else ""
            col_defs.append(f"{c['name']} {c['type']}{pk}{nullable}{default}")
        conn.execute(text(f"CREATE TABLE opportunities__m45_bak ({', '.join(col_defs)})"))
        conn.execute(text(f"INSERT INTO opportunities__m45_bak ({col_list}) SELECT {col_list} FROM opportunities"))
        conn.execute(text("DROP TABLE opportunities"))
        conn.execute(text("ALTER TABLE opportunities__m45_bak RENAME TO opportunities"))
        conn.execute(text("PRAGMA foreign_keys=ON"))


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
    MigrationStep(
        version="004_m42_auth_and_security",
        description="Add Milestone 4.2 authentication columns, case-insensitive email uniqueness, and token revocation",
        apply=_migration_004_m42_auth_and_security,
        rollback=_rollback_004_m42_auth_and_security,
    ),
    MigrationStep(
        version="005_m43_multidisciplinary_opportunities",
        description="Add Milestone 4.3 multi-discipline, multi-source URL, and discovery timestamp columns",
        apply=_migration_005_m43_multidisciplinary_opportunities,
        rollback=_rollback_005_m43_multidisciplinary_opportunities,
    ),
    MigrationStep(
        version="006_m45_opportunity_lab_link",
        description="Add Milestone 4.5 laboratory_id foreign key on opportunities",
        apply=_migration_006_m45_opportunity_lab_link,
        rollback=_rollback_006_m45_opportunity_lab_link,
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


def rollback_migration(engine: Engine, version: str | None = None) -> str | None:
    """Roll back the specified migration (or latest applied migration) if reversible."""
    with engine.begin() as conn:
        rows = conn.execute(
            text("SELECT version FROM schema_migrations ORDER BY applied_at DESC, version DESC")
        ).fetchall()
    applied_versions = [row[0] for row in rows]
    if not applied_versions:
        return None

    target_version = version or applied_versions[0]
    if target_version not in applied_versions:
        return None

    step_map = {step.version: step for step in MIGRATIONS}
    step = step_map.get(target_version)
    if step is None or step.rollback is None:
        raise RuntimeError(f"Migration '{target_version}' does not support rollback.")

    step.rollback(engine)
    with engine.begin() as conn:
        conn.execute(
            text("DELETE FROM schema_migrations WHERE version = :version"),
            {"version": target_version},
        )
    return target_version
