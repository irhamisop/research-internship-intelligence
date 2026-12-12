"""Standardised skill taxonomy, discipline mapping, and research experience classification (Phase 4 bridge)."""

from __future__ import annotations

import re
from typing import Any

from src.config import ProjectConfig

# Canonical skill -> (category, aliases)
SKILL_TAXONOMY: dict[str, tuple[str, tuple[str, ...]]] = {
    "Python": ("programming_language", ("python", "py")),
    "C++": ("programming_language", ("c++", "cpp")),
    "C": ("programming_language", ("c language",)),
    "MATLAB": ("programming_language", ("matlab",)),
    "R": ("programming_language", ("r language", "rstudio")),
    "Julia": ("programming_language", ("julia",)),
    "Rust": ("programming_language", ("rust",)),
    "Java": ("programming_language", ("java",)),
    "JavaScript": ("programming_language", ("javascript", "js")),
    "TypeScript": ("programming_language", ("typescript", "ts")),
    "PyTorch": ("scientific_software", ("pytorch", "torch")),
    "TensorFlow": ("scientific_software", ("tensorflow", "tf")),
    "ROS": ("engineering_software", ("ros", "robot operating system")),
    "ROS2": ("engineering_software", ("ros2", "ros 2")),
    "SolidWorks": ("engineering_software", ("solidworks", "cad", "solid works")),
    "AutoCAD": ("engineering_software", ("autocad",)),
    "Fusion 360": ("engineering_software", ("fusion 360", "fusion360")),
    "ANSYS": ("engineering_software", ("ansys", "fea", "finite element")),
    "COMSOL": ("engineering_software", ("comsol", "comsol multiphysics")),
    "OpenFOAM": ("engineering_software", ("openfoam", "cfd")),
    "MuJoCo": ("engineering_software", ("mujoco",)),
    "Gazebo": ("engineering_software", ("gazebo",)),
    "Simulink": ("engineering_software", ("simulink",)),
    "Git": ("software_tool", ("git", "github")),
    "Docker": ("software_tool", ("docker", "containers")),
    "CUDA": ("scientific_software", ("cuda", "gpu computing")),
    "LaTeX": ("research_tool", ("latex", "tex")),
    "PCR": ("lab_technique", ("pcr", "qpcr", "rt-pcr")),
    "CRISPR": ("lab_technique", ("crispr", "cas9")),
    "Western Blot": ("lab_technique", ("western blot", "immunoblot")),
    "Flow Cytometry": ("lab_technique", ("flow cytometry", "facs")),
    "SEM/TEM": ("lab_technique", ("sem", "tem", "electron microscopy")),
    "NMR": ("lab_technique", ("nmr", "nuclear magnetic resonance")),
    "XRD": ("lab_technique", ("xrd", "x-ray diffraction")),
    "Statistical Modeling": ("research_methodology", ("statistical modeling", "econometrics", "regression")),
    "Systematic Review": ("research_methodology", ("systematic review", "literature review", "meta-analysis")),
    "Experimental Design": ("research_methodology", ("experimental design", "doe", "ablation")),
}


def normalize_skills(raw_skills: list[str]) -> list[str]:
    """Map raw skill strings to canonical taxonomy names while preserving unknown skills."""
    canonical: list[str] = []
    seen_lower: set[str] = set()

    for raw in raw_skills:
        cleaned = raw.strip()
        if not cleaned:
            continue
        low = cleaned.lower()
        matched_name: str | None = None
        for canon, (_cat, aliases) in SKILL_TAXONOMY.items():
            if low == canon.lower() or low in aliases:
                matched_name = canon
                break
        final_name = matched_name or cleaned
        if final_name.lower() not in seen_lower:
            seen_lower.add(final_name.lower())
            canonical.append(final_name)
    return canonical


def map_disciplines(raw_disciplines: list[str], config: ProjectConfig | None = None) -> list[str]:
    """Map free-text discipline names to standardized discipline keys."""
    keys: list[str] = []
    for item in raw_disciplines:
        cleaned = item.strip()
        if not cleaned:
            continue
        if config is not None:
            resolved = config.resolve_discipline(cleaned)
            key = resolved.key
        else:
            key = "_".join(cleaned.lower().split())
        if key not in keys:
            keys.append(key)
    return keys


def classify_research_experience_level(
    *,
    has_publications: bool,
    publications_count: int,
    has_prior_research: bool,
    prior_experience_count: int,
    worked_with_labs: bool,
    projects_count: int,
) -> str:
    """Classify a user's research experience level for structured matching readiness."""
    if has_publications or publications_count > 0:
        return "published_researcher"
    if (has_prior_research or prior_experience_count > 0) and worked_with_labs:
        return "experienced_researcher"
    if has_prior_research or prior_experience_count > 0 or worked_with_labs:
        return "early_research"
    if projects_count > 0:
        return "project_only"
    return "none"


def build_eligibility_profile(
    *,
    educational_level: str,
    country_of_residence: str | None,
    nationality: str | None,
    expected_graduation_year: int | None,
    gpa: str | None,
) -> dict[str, Any]:
    """Build structured eligibility metadata for future Milestone 4 matching."""
    lvl = educational_level.lower()
    is_undergrad = bool(
        re.search(r"\b(undergrad(?:uate)?|bachelor(?:'s)?|bsc|beng|b\.?tech|ba)\b", lvl)
    )
    is_grad = bool(
        re.search(r"\b(master(?:'s)?|msc|meng|phd|doctoral|graduate|postgrad(?:uate)?)\b", lvl)
    )
    return {
        "educational_level": educational_level,
        "undergraduate": is_undergrad,
        "graduate": is_grad,
        "country_of_residence": country_of_residence,
        "nationality": nationality,
        "expected_graduation_year": expected_graduation_year,
        "gpa": gpa,
    }
