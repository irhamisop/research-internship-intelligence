"""Tests for YAML configuration loading and schema validation."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from src.config import ScoringWeights, load_config


def test_load_default_config_succeeds() -> None:
    cfg = load_config()
    assert len(cfg.platforms) >= 10
    assert "github" in cfg.platforms
    assert "openalex" in cfg.platforms
    assert "crossref" in cfg.platforms
    assert cfg.disciplines.allow_custom_disciplines is True
    assert len(cfg.disciplines.disciplines) >= 15
    assert set(cfg.funding.categories.keys()) == {"A", "B", "C", "D", "E", "F", "G"}


def test_custom_discipline_resolution() -> None:
    cfg = load_config()
    existing = cfg.resolve_discipline("Robotics")
    assert existing.key == "robotics"

    custom = cfg.resolve_discipline("Computational Paleontology")
    assert custom.key == "computational_paleontology"
    assert custom.name == "Computational Paleontology"


def test_scoring_weights_must_sum_to_100() -> None:
    with pytest.raises(ValidationError, match="sum to 100"):
        ScoringWeights(
            research_interest_alignment=50,
            academic_eligibility=50,
            technical_skills_match=10,
            funding_suitability=0,
            geographic_suitability=0,
            work_arrangement_suitability=0,
            application_feasibility=0,
        )


def test_enabled_platforms_respects_toggle() -> None:
    cfg = load_config()
    cfg.platforms["youtube"].enabled = False
    enabled = cfg.enabled_platforms()
    assert "youtube" not in enabled
    assert "github" in enabled
