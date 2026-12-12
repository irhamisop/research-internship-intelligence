"""Explainable research readiness assessment with documented 8-dimension methodology."""

from __future__ import annotations

from typing import Any

from src.database.models import UserProfile

METHODOLOGY_DOCUMENTATION = {
    "version": "1.0",
    "total_max_score": 100,
    "description": (
        "Deterministic, evidence-backed 8-dimension rubric evaluating research internship "
        "readiness without arbitrary or opaque scoring."
    ),
    "dimensions": {
        "academic_preparation": {"max_score": 15, "criteria": "Degree/level, major, GPA (optional), coursework, academic awards."},
        "research_experience": {"max_score": 20, "criteria": "Documented prior research roles or research assistantships."},
        "technical_skills": {"max_score": 15, "criteria": "Programming languages, engineering/scientific software, methodologies."},
        "relevant_projects": {"max_score": 15, "criteria": "Completed technical or research projects."},
        "publications": {"max_score": 10, "criteria": "Authored papers, preprints, or workshop outputs (optional for undergrads)."},
        "research_interests": {"max_score": 10, "criteria": "Clarity of target disciplines and specific research topics."},
        "portfolio_strength": {"max_score": 10, "criteria": "Verifiable public links (GitHub, Scholar, personal site, ResearchGate, LinkedIn)."},
        "laboratory_experience": {"max_score": 5, "criteria": "Hands-on lab techniques or laboratory group collaboration."},
    },
    "tiers": {
        "highly_competitive": ">= 80",
        "competitive": "60 - 79",
        "developing": "35 - 59",
        "foundational": "< 35",
    },
}


def analyze_research_readiness(profile: UserProfile) -> dict[str, Any]:
    """Evaluate a UserProfile across 8 documented dimensions with full explanations."""
    dimensions: list[dict[str, Any]] = []
    strengths: list[str] = []
    weaknesses: list[str] = []
    missing_qualifications: list[str] = []
    skill_gaps: list[str] = []
    areas_for_improvement: list[str] = []
    recommendations: list[str] = []

    # 1. Academic preparation (15)
    acad_score = 0
    acad_reasons: list[str] = []
    if profile.educational_level:
        acad_score += 4
        acad_reasons.append(f"Educational level specified ({profile.educational_level})")
    if profile.institution:
        acad_score += 3
        acad_reasons.append(f"University recorded ({profile.institution})")
    if profile.major_specialisation or profile.degree:
        acad_score += 3
        acad_reasons.append(f"Degree/major specified ({profile.major_specialisation or profile.degree})")
    if profile.gpa:
        acad_score += 2
        acad_reasons.append(f"Academic GPA provided ({profile.gpa})")
    if profile.relevant_coursework:
        acad_score += 2
        acad_reasons.append(f"{len(profile.relevant_coursework)} relevant courses listed")
    if profile.academic_achievements or profile.scholarships_awards:
        acad_score += 1
        acad_reasons.append("Academic achievements or scholarships documented")
    acad_score = min(acad_score, 15)
    dimensions.append({
        "dimension": "Academic preparation",
        "score": acad_score,
        "max_score": 15,
        "explanation": "; ".join(acad_reasons) or "Minimal academic background provided.",
    })
    if acad_score >= 11:
        strengths.append("Strong documented academic foundation and coursework.")
    else:
        weaknesses.append("Incomplete academic preparation details.")
        if not profile.relevant_coursework:
            missing_qualifications.append("Relevant advanced coursework not listed.")
            recommendations.append("Add key upper-division or graduate coursework relevant to your target labs.")

    # 2. Research experience (20)
    exp_count = len(profile.previous_research_experience or [])
    if exp_count >= 2:
        exp_score = 20
        exp_expl = f"{exp_count} prior research experiences documented."
    elif exp_count == 1 or profile.has_prior_research:
        exp_score = 13
        exp_expl = "1 prior research experience documented."
    else:
        exp_score = 0
        exp_expl = "No prior formal research experience documented."
    dimensions.append({
        "dimension": "Research experience",
        "score": exp_score,
        "max_score": 20,
        "explanation": exp_expl,
    })
    if exp_score >= 13:
        strengths.append("Demonstrated prior research experience.")
    else:
        weaknesses.append("No prior formal research experience recorded.")
        areas_for_improvement.append("Gain initial research exposure via a semester project, thesis, or faculty-supervised independent study.")
        recommendations.append("Target entry-level summer research programmes and faculty labs that welcome first-time undergraduate researchers.")

    # 3. Technical skills (15)
    all_skills = list(dict.fromkeys([
        *(profile.programming_languages or []),
        *(profile.engineering_software or []),
        *(profile.simulation_tools or []),
        *(profile.research_methodologies or []),
        *(profile.other_capabilities or []),
    ]))
    if len(all_skills) >= 6:
        skill_score = 15
    elif len(all_skills) >= 3:
        skill_score = 10
    elif len(all_skills) >= 1:
        skill_score = 5
    else:
        skill_score = 0
    dimensions.append({
        "dimension": "Technical skills",
        "score": skill_score,
        "max_score": 15,
        "explanation": f"{len(all_skills)} technical skills/methodologies documented." if all_skills else "No technical skills listed yet.",
    })
    if skill_score >= 10:
        strengths.append(f"Solid technical toolkit ({', '.join(all_skills[:5])}).")
    else:
        skill_gaps.append("Limited documented programming, software, or research methodology skills.")
        recommendations.append("Document core programming languages, domain software (e.g. PyTorch, CAD, FEA, R), and research methodologies.")

    # 4. Relevant projects (15)
    proj_count = len(profile.research_projects or []) + len(profile.completed_projects or [])
    if proj_count >= 3:
        proj_score = 15
    elif proj_count >= 1:
        proj_score = 9
    else:
        proj_score = 0
    dimensions.append({
        "dimension": "Relevant projects",
        "score": proj_score,
        "max_score": 15,
        "explanation": f"{proj_count} completed or ongoing research/technical projects documented." if proj_count else "No projects documented.",
    })
    if proj_score >= 9:
        strengths.append("Hands-on project portfolio demonstrating applied capability.")
    else:
        weaknesses.append("No research or technical projects documented.")
        recommendations.append("Complete and document 1-2 reproducible technical or research projects with clear outcomes.")

    # 5. Publications (10)
    pub_count = len(profile.publications or []) + len(profile.publication_links or [])
    if pub_count >= 2:
        pub_score = 10
        pub_expl = f"{pub_count} publications/preprints listed."
    elif pub_count == 1 or profile.has_publications:
        pub_score = 7
        pub_expl = "1 publication or preprint listed."
    else:
        pub_score = 0
        pub_expl = "No publications listed (common for early-stage undergraduates)."
    dimensions.append({
        "dimension": "Publications",
        "score": pub_score,
        "max_score": 10,
        "explanation": pub_expl,
    })
    if pub_score > 0:
        strengths.append("Peer-reviewed or preprint publication record.")
    else:
        areas_for_improvement.append("Consider writing a technical report, workshop paper, or preprint from a capstone/research project.")

    # 6. Research interests (10)
    disc_count = len(profile.disciplines_of_interest or [])
    topic_count = len(profile.research_topics or [])
    int_score = (5 if disc_count > 0 else 0) + (5 if topic_count > 0 else 0)
    dimensions.append({
        "dimension": "Research interests",
        "score": int_score,
        "max_score": 10,
        "explanation": f"{disc_count} discipline(s) and {topic_count} specific research topic(s) defined.",
    })
    if int_score == 10:
        strengths.append("Clear, focused research interests and target disciplines.")
    else:
        areas_for_improvement.append("Specify concrete research topics and subfields to improve supervisor and programme alignment.")

    # 7. Portfolio strength (10)
    links = [
        profile.github_url,
        profile.linkedin_url,
        profile.google_scholar_url,
        profile.portfolio_url,
        profile.researchgate_url,
    ]
    link_count = sum(1 for l in links if l)
    if link_count >= 3:
        port_score = 10
    elif link_count >= 1:
        port_score = 6
    else:
        port_score = 0
    dimensions.append({
        "dimension": "Portfolio strength",
        "score": port_score,
        "max_score": 10,
        "explanation": f"{link_count} public portfolio/academic link(s) provided.",
    })
    if port_score < 6:
        weaknesses.append("No public portfolio or academic profile links provided.")
        recommendations.append("Link a public GitHub repository, personal website, or academic profile so supervisors can verify your work.")

    # 8. Laboratory experience (5)
    lab_count = len(profile.lab_experience or [])
    if profile.worked_with_labs or lab_count > 0:
        lab_score = 5
        lab_expl = f"Laboratory experience documented ({lab_count} lab technique(s)/entry(ies))."
    else:
        lab_score = 0
        lab_expl = "No laboratory techniques or lab collaboration documented."
    dimensions.append({
        "dimension": "Relevant laboratory experience",
        "score": lab_score,
        "max_score": 5,
        "explanation": lab_expl,
    })
    if lab_score == 0 and any(
        d.lower() in ("biology", "chemistry", "biomedical engineering", "materials science", "physics", "robotics")
        for d in (profile.disciplines_of_interest or [])
    ):
        skill_gaps.append("Laboratory/experimental experience is valuable for your target experimental discipline.")

    total_score = sum(d["score"] for d in dimensions)
    if total_score >= 80:
        tier = "highly_competitive"
    elif total_score >= 60:
        tier = "competitive"
    elif total_score >= 35:
        tier = "developing"
    else:
        tier = "foundational"

    return {
        "overall_score": total_score,
        "max_score": 100,
        "readiness_tier": tier,
        "dimensions": dimensions,
        "strengths": strengths,
        "weaknesses": weaknesses,
        "missing_qualifications": missing_qualifications,
        "skill_gaps": skill_gaps,
        "areas_for_improvement": areas_for_improvement,
        "recommendations": recommendations,
        "methodology": METHODOLOGY_DOCUMENTATION,
    }
