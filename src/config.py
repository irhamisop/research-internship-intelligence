"""Typed configuration loader for environment settings and YAML domain configs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


DEFAULT_PROJECT_ROOT = Path(__file__).resolve().parent.parent


class AppSettings(BaseSettings):
    """Runtime settings loaded from environment variables and optional .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    rii_env: str = Field(default="development", alias="RII_ENV")
    rii_log_level: str = Field(default="INFO", alias="RII_LOG_LEVEL")
    rii_default_currency: str = Field(default="USD", alias="RII_DEFAULT_CURRENCY")
    rii_database_url: str = Field(default="sqlite:///./data/rii.db", alias="RII_DATABASE_URL")
    rii_api_host: str = Field(default="127.0.0.1", alias="RII_API_HOST")
    rii_api_port: int = Field(default=8000, alias="RII_API_PORT")
    rii_user_agent: str = Field(
        default="research-internship-intelligence/0.1.0",
        alias="RII_USER_AGENT",
    )
    rii_contact_email: str = Field(default="", alias="RII_CONTACT_EMAIL")

    github_token: str = Field(default="", alias="GITHUB_TOKEN")
    youtube_api_key: str = Field(default="", alias="YOUTUBE_API_KEY")
    reddit_client_id: str = Field(default="", alias="REDDIT_CLIENT_ID")
    reddit_client_secret: str = Field(default="", alias="REDDIT_CLIENT_SECRET")
    reddit_user_agent: str = Field(
        default="research-internship-intelligence/0.1.0",
        alias="REDDIT_USER_AGENT",
    )
    openalex_api_key: str = Field(default="", alias="OPENALEX_API_KEY")
    brave_search_api_key: str = Field(default="", alias="BRAVE_SEARCH_API_KEY")
    serpapi_key: str = Field(default="", alias="SERPAPI_KEY")
    tavily_api_key: str = Field(default="", alias="TAVILY_API_KEY")

    instagram_access_token: str = Field(default="", alias="INSTAGRAM_ACCESS_TOKEN")
    instagram_business_account_id: str = Field(default="", alias="INSTAGRAM_BUSINESS_ACCOUNT_ID")
    instagram_app_id: str = Field(default="", alias="INSTAGRAM_APP_ID")
    instagram_app_secret: str = Field(default="", alias="INSTAGRAM_APP_SECRET")
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")

    # Security & authentication settings
    rii_jwt_secret: str = Field(default="", alias="RII_JWT_SECRET")
    rii_jwt_algorithm: str = Field(default="HS256", alias="RII_JWT_ALGORITHM")
    rii_jwt_expire_minutes: int = Field(default=60, ge=1, le=1440, alias="RII_JWT_EXPIRE_MINUTES")
    rii_cors_origins: str = Field(
        default="http://localhost:8501,http://127.0.0.1:8501",
        alias="RII_CORS_ORIGINS",
    )
    rii_single_process_beta: bool = Field(default=True, alias="RII_SINGLE_PROCESS_BETA")
    rii_web_concurrency: int = Field(default=1, ge=1, alias="RII_WEB_CONCURRENCY")
    rii_max_upload_bytes: int = Field(default=5 * 1024 * 1024, ge=1024, alias="RII_MAX_UPLOAD_BYTES")
    rii_max_docx_uncompressed_bytes: int = Field(
        default=10 * 1024 * 1024, ge=1024, alias="RII_MAX_DOCX_UNCOMPRESSED_BYTES"
    )
    rii_rate_limit_enabled: bool = Field(default=True, alias="RII_RATE_LIMIT_ENABLED")
    rii_rate_limit_auth_per_minute: int = Field(
        default=15, ge=1, alias="RII_RATE_LIMIT_AUTH_PER_MINUTE"
    )
    rii_rate_limit_default_per_minute: int = Field(
        default=120, ge=1, alias="RII_RATE_LIMIT_DEFAULT_PER_MINUTE"
    )


class PlatformConfig(BaseModel):
    """Configuration for a single public data source."""

    name: str
    enabled: bool = True
    access_method: str
    base_url: str | None = None
    requires_auth: bool = False
    optional_env_vars: list[str] = Field(default_factory=list)
    requests_per_minute: int = Field(default=15, ge=1)
    respect_robots_txt: bool = True
    notes: str = ""


class PlatformsFile(BaseModel):
    """Root schema for config/platforms.yaml."""

    platforms: dict[str, PlatformConfig]


class SearchQueriesFile(BaseModel):
    """Root schema for config/search_queries.yaml."""

    internship_terms: list[str]
    pathway_keywords: list[str]
    subreddits: list[str] = Field(default_factory=list)
    query_templates: dict[str, str] = Field(default_factory=dict)


class DisciplineConfig(BaseModel):
    """A configurable academic discipline entry."""

    key: str
    name: str
    keywords: list[str] = Field(default_factory=list)


class DisciplinesFile(BaseModel):
    """Root schema for config/disciplines.yaml."""

    allow_custom_disciplines: bool = True
    disciplines: list[DisciplineConfig]


class FundingCategorySpec(BaseModel):
    """Definition of one funding category (A-G)."""

    code: str
    label: str
    description: str
    required_signals: list[str] = Field(default_factory=list)


class FundingCategoriesFile(BaseModel):
    """Root schema for config/funding_categories.yaml."""

    default_currency: str = "USD"
    categories: dict[str, FundingCategorySpec]
    financial_fields: list[str] = Field(default_factory=list)


class ScoringWeights(BaseModel):
    """Matching rubric weights summing to 100."""

    research_interest_alignment: int = Field(default=25, ge=0, le=100)
    academic_eligibility: int = Field(default=20, ge=0, le=100)
    technical_skills_match: int = Field(default=15, ge=0, le=100)
    funding_suitability: int = Field(default=15, ge=0, le=100)
    geographic_suitability: int = Field(default=10, ge=0, le=100)
    work_arrangement_suitability: int = Field(default=10, ge=0, le=100)
    application_feasibility: int = Field(default=5, ge=0, le=100)

    @model_validator(mode="after")
    def check_total_weight(self) -> "ScoringWeights":
        total = (
            self.research_interest_alignment
            + self.academic_eligibility
            + self.technical_skills_match
            + self.funding_suitability
            + self.geographic_suitability
            + self.work_arrangement_suitability
            + self.application_feasibility
        )
        if total != 100:
            raise ValueError(f"Scoring weights must sum to 100, got {total}")
        return self


class ScoringThresholds(BaseModel):
    """Score thresholds for opportunity classifications."""

    excellent_match: int = 85
    strong_match: int = 70
    possible_match: int = 50
    stretch_opportunity: int = 30


class ScoringFile(BaseModel):
    """Root schema for config/scoring.yaml."""

    weights: ScoringWeights
    thresholds: ScoringThresholds
    prioritize_research_fit_over_prestige: bool = True


class InstagramTranscriptionConfig(BaseModel):
    """Settings for Reel/video audio transcription."""

    enabled: bool = True
    max_video_mb: int = Field(default=25, ge=1)
    openai_stt_model: str = "whisper-1"
    local_whisper_model: str = "base"


class InstagramFile(BaseModel):
    """Root schema for config/instagram.yaml."""

    search_terms: list[str] = Field(default_factory=list)
    hashtag_groups: dict[str, list[str]] = Field(default_factory=dict)
    discipline_hashtags: dict[str, list[str]] = Field(default_factory=dict)
    transcription: InstagramTranscriptionConfig = Field(
        default_factory=InstagramTranscriptionConfig
    )


class ProjectConfig(BaseModel):
    """Unified, validated configuration bundle for the application."""

    root_dir: Path
    config_dir: Path
    settings: AppSettings
    platforms: dict[str, PlatformConfig]
    search_queries: SearchQueriesFile
    disciplines: DisciplinesFile
    funding: FundingCategoriesFile
    scoring: ScoringFile
    instagram: InstagramFile = Field(default_factory=InstagramFile)

    def enabled_platforms(self) -> dict[str, PlatformConfig]:
        """Return only currently enabled data platforms."""
        return {key: cfg for key, cfg in self.platforms.items() if cfg.enabled}

    def get_discipline(self, query_name: str) -> DisciplineConfig | None:
        """Look up a configured discipline by key or case-insensitive name."""
        normalized = query_name.strip().lower()
        for item in self.disciplines.disciplines:
            if item.key.lower() == normalized or item.name.lower() == normalized:
                return item
        return None

    def resolve_discipline(self, name: str) -> DisciplineConfig:
        """Return a configured discipline or create a custom one when allowed."""
        found = self.get_discipline(name)
        if found is not None:
            return found
        if not self.disciplines.allow_custom_disciplines:
            raise ValueError(f"Unknown discipline '{name}' and custom disciplines are disabled")
        cleaned = name.strip()
        key = "_".join(cleaned.lower().split())
        return DisciplineConfig(key=key, name=cleaned, keywords=[cleaned.lower()])


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Missing configuration file: {path}")
    with path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Expected mapping in YAML file {path}")
    return data


def load_config(
    config_dir: Path | None = None,
    settings: AppSettings | None = None,
) -> ProjectConfig:
    """Load and validate all YAML configurations alongside runtime settings."""
    root = DEFAULT_PROJECT_ROOT
    resolved_config_dir = config_dir or (root / "config")
    runtime_settings = settings or AppSettings()

    platforms_raw = PlatformsFile(**_load_yaml(resolved_config_dir / "platforms.yaml"))
    queries_raw = SearchQueriesFile(**_load_yaml(resolved_config_dir / "search_queries.yaml"))
    disciplines_raw = DisciplinesFile(**_load_yaml(resolved_config_dir / "disciplines.yaml"))
    funding_raw = FundingCategoriesFile(
        **_load_yaml(resolved_config_dir / "funding_categories.yaml")
    )
    scoring_raw = ScoringFile(**_load_yaml(resolved_config_dir / "scoring.yaml"))
    ig_path = resolved_config_dir / "instagram.yaml"
    instagram_raw = (
        InstagramFile(**_load_yaml(ig_path)) if ig_path.exists() else InstagramFile()
    )

    return ProjectConfig(
        root_dir=root,
        config_dir=resolved_config_dir,
        settings=runtime_settings,
        platforms=platforms_raw.platforms,
        search_queries=queries_raw,
        disciplines=disciplines_raw,
        funding=funding_raw,
        scoring=scoring_raw,
        instagram=instagram_raw,
    )
