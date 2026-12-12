"""Command-line interface for Research Internship Intelligence."""

from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from src.config import ProjectConfig, load_config
from src.database.connection import DatabaseManager, get_database_manager
from src.database.models import FundingCategory, WorkArrangement
from src.database.repository import Repository
from src.discovery.enrichment import OpportunityEnrichmentService
from src.discovery.search_engine import DiscoveryEngine
from src.profiles.service import OnboardingRequest, UserProfileService
from src.reporting.discovery_report import render_discovery_markdown

app = typer.Typer(
    name="rii",
    help="Open-source Research Internship Intelligence CLI.",
    no_args_is_help=True,
)
console = Console()


def _load_runtime(database_url: str | None = None) -> tuple[ProjectConfig, DatabaseManager, str]:
    cfg = load_config()
    url = database_url or cfg.settings.rii_database_url
    manager = get_database_manager(url)
    manager.create_tables()
    return cfg, manager, url


@app.command("init-db")
def init_db(
    database_url: str | None = typer.Option(
        None, "--database-url", help="Override RII_DATABASE_URL for initialization."
    ),
) -> None:
    """Initialize database tables and display record counts."""
    _cfg, manager, url = _load_runtime(database_url)
    with manager.session_scope() as session:
        counts = Repository(session).get_counts()

    table = Table(title=f"Database Initialized ({url})")
    table.add_column("Table", style="cyan")
    table.add_column("Rows", justify="right", style="green")
    for name, count in counts.items():
        table.add_row(name, str(count))
    console.print(table)


@app.command("config")
def show_config(
    section: str = typer.Option(
        "all",
        "--section",
        help="Section to display: all, platforms, disciplines, funding, scoring, queries.",
    ),
) -> None:
    """Inspect validated YAML configuration and enabled sources."""
    cfg = load_config()

    if section in ("all", "platforms"):
        t = Table(title="Configured Platforms")
        t.add_column("Key", style="cyan")
        t.add_column("Enabled")
        t.add_column("Access Method")
        t.add_column("Req/Min", justify="right")
        for key, p in cfg.platforms.items():
            t.add_row(key, str(p.enabled), p.access_method, str(p.requests_per_minute))
        console.print(t)

    if section in ("all", "disciplines"):
        t = Table(
            title=f"Disciplines (custom allowed: {cfg.disciplines.allow_custom_disciplines})"
        )
        t.add_column("Key", style="cyan")
        t.add_column("Name")
        t.add_column("Sample Keywords")
        for d in cfg.disciplines.disciplines:
            t.add_row(d.key, d.name, ", ".join(d.keywords[:3]))
        console.print(t)

    if section in ("all", "funding"):
        t = Table(title=f"Funding Categories (default currency: {cfg.funding.default_currency})")
        t.add_column("Code", style="cyan")
        t.add_column("Label")
        t.add_column("Description")
        for code, f in cfg.funding.categories.items():
            t.add_row(code, f.label, f.description)
        console.print(t)

    if section in ("all", "scoring"):
        t = Table(title="Matching Scoring Weights (Total = 100)")
        t.add_column("Criterion", style="cyan")
        t.add_column("Weight", justify="right")
        for k, v in cfg.scoring.weights.model_dump().items():
            t.add_row(k, str(v))
        console.print(t)

    if section in ("all", "queries"):
        console.print(
            f"[cyan]Internship terms:[/cyan] {len(cfg.search_queries.internship_terms)} configured"
        )
        console.print(
            f"[cyan]Pathway keywords:[/cyan] {len(cfg.search_queries.pathway_keywords)} configured"
        )


@app.command("discover")
def discover(
    discipline: str | None = typer.Option(None, "--discipline", help="Discipline to search."),
    platform: str | None = typer.Option(None, "--platform", help="Specific platform key."),
    region: str | None = typer.Option(None, "--region", help="Target geographic region."),
    since: str | None = typer.Option(None, "--since", help="Earliest date filter (YYYY-MM-DD)."),
    limit: int = typer.Option(10, "--limit", min=1, max=100, help="Results per query."),
    queries_per_platform: int = typer.Option(
        2, "--queries-per-platform", min=1, max=50, help="Max queries to execute per platform."
    ),
    url: list[str] | None = typer.Option(
        None, "--url", help="Optional public portfolio or university URL(s) to include."
    ),
    reset_checkpoints: bool = typer.Option(
        False, "--reset-checkpoints", help="Restart pagination from page 1."
    ),
) -> None:
    """Run incremental public discovery across enabled platforms."""
    cfg, manager, _url_str = _load_runtime()
    if platform and platform not in cfg.platforms:
        console.print(f"[red]Unknown platform '{platform}'.[/red]")
        raise typer.Exit(code=2)
    if platform and not cfg.platforms[platform].enabled:
        console.print(f"[yellow]Platform '{platform}' is disabled in config/platforms.yaml.[/yellow]")
        raise typer.Exit(code=0)

    disciplines = [cfg.resolve_discipline(discipline).name] if discipline else None
    platforms = [platform] if platform else None
    engine = DiscoveryEngine(cfg, manager)
    summary = engine.run(
        disciplines=disciplines,
        platforms=platforms,
        region=region,
        per_query_limit=limit,
        max_queries_per_platform=queries_per_platform,
        portfolio_urls=url,
        reset_checkpoints=reset_checkpoints,
    )

    t = Table(title="Discovery Run Summary")
    t.add_column("Platform", style="cyan", no_wrap=True)
    t.add_column("Status", no_wrap=True)
    t.add_column("Q", justify="right", no_wrap=True)
    t.add_column("New", justify="right", style="green", no_wrap=True)
    t.add_column("Dup", justify="right", no_wrap=True)
    t.add_column("Cand", justify="right", no_wrap=True)
    t.add_column("Inst", justify="right", no_wrap=True)
    t.add_column("Opp", justify="right", no_wrap=True)
    t.add_column("Notes", max_width=45)
    for p_key, p_stats in summary.platforms.items():
        t.add_row(
            p_key,
            p_stats.status,
            str(p_stats.queries_executed),
            str(p_stats.new_sources),
            str(p_stats.duplicates_skipped),
            str(p_stats.candidates_added),
            str(p_stats.institutions_added),
            str(p_stats.opportunities_added),
            (p_stats.status_reason or "")[:90],
        )
    Console(width=140).print(t)


@app.command("enrich")
def enrich_opportunities(
    limit: int = typer.Option(50, "--limit", min=1, max=200, help="Max opportunities to enrich."),
    max_subpages: int = typer.Option(2, "--max-subpages", min=0, max=5, help="Same-origin subpages per opportunity."),
) -> None:
    """Enrich stored opportunities, laboratories, and supervisors from official URLs."""
    cfg, manager, _url_str = _load_runtime()
    service = OpportunityEnrichmentService(cfg, manager)
    stats = service.enrich_all(limit=limit, max_subpages=max_subpages)
    t = Table(title="Enrichment Run Summary")
    t.add_column("Scanned", justify="right")
    t.add_column("Enriched", justify="right", style="green")
    t.add_column("Subpages", justify="right")
    t.add_column("Labs Linked", justify="right")
    t.add_column("Profs Added/Linked", justify="right")
    t.add_column("Evidence Added", justify="right")
    t.add_column("Expired", justify="right")
    t.add_row(
        str(stats.opportunities_scanned),
        str(stats.opportunities_enriched),
        str(stats.subpages_fetched),
        str(stats.laboratories_linked),
        str(stats.professors_added_or_linked),
        str(stats.evidence_added),
        str(stats.expired_flagged),
    )
    Console(width=140).print(t)


@app.command("profiles")
def list_profiles(
    country: str | None = typer.Option(None, "--country", help="Filter by country."),
    limit: int = typer.Option(25, "--limit", min=1, max=200),
) -> None:
    """List discovered candidate profiles stored in the database."""
    _cfg, manager, _url = _load_runtime()
    with manager.session_scope() as session:
        candidates = Repository(session).list_candidates(country=country, limit=limit)

    if not candidates:
        console.print("No candidate profiles stored yet.")
        return

    t = Table(title="Candidate Profiles")
    t.add_column("ID", justify="right")
    t.add_column("Name")
    t.add_column("Institution")
    t.add_column("Country")
    t.add_column("Pathway")
    for c in candidates:
        t.add_row(
            str(c.id),
            c.full_name or "unavailable",
            c.current_institution or "unavailable",
            c.country or "unknown",
            c.primary_pathway,
        )
    console.print(t)


@app.command("journeys")
def list_journeys(
    discipline: str | None = typer.Option(None, "--discipline", help="Filter by discipline."),
    limit: int = typer.Option(25, "--limit", min=1, max=200),
) -> None:
    """List stored research application journeys."""
    _cfg, manager, _url = _load_runtime()
    with manager.session_scope() as session:
        journeys = Repository(session).list_journeys(discipline=discipline, limit=limit)

    if not journeys:
        console.print("No research journeys stored yet.")
        return

    t = Table(title="Research Journeys")
    t.add_column("ID", justify="right")
    t.add_column("Title")
    t.add_column("Institution")
    t.add_column("Discipline")
    t.add_column("Confidence")
    for j in journeys:
        t.add_row(
            str(j.id),
            j.title,
            j.target_institution or "unknown",
            j.discipline or "unknown",
            j.confidence_level.value,
        )
    console.print(t)


@app.command("institutions")
def list_institutions(
    country: str | None = typer.Option(None, "--country", help="Filter by country."),
    limit: int = typer.Option(25, "--limit", min=1, max=200),
) -> None:
    """List stored research institutions."""
    _cfg, manager, _url = _load_runtime()
    with manager.session_scope() as session:
        institutions = Repository(session).list_institutions(country=country, limit=limit)

    if not institutions:
        console.print("No institutions stored yet.")
        return

    t = Table(title="Research Institutions")
    t.add_column("ID", justify="right")
    t.add_column("Name")
    t.add_column("Type")
    t.add_column("Country")
    for inst in institutions:
        t.add_row(str(inst.id), inst.name, inst.institution_type, inst.country or "unknown")
    console.print(t)


@app.command("professors")
def list_professors(
    limit: int = typer.Option(25, "--limit", min=1, max=200),
) -> None:
    """List stored professors with verified supervision evidence."""
    _cfg, manager, _url = _load_runtime()
    with manager.session_scope() as session:
        professors = Repository(session).list_professors(limit=limit)

    if not professors:
        console.print("No professors stored yet.")
        return

    t = Table(title="Professors")
    t.add_column("ID", justify="right")
    t.add_column("Name")
    t.add_column("Department")
    t.add_column("Accepting Status")
    for p in professors:
        t.add_row(str(p.id), p.full_name, p.department or "unknown", p.accepting_status)
    console.print(t)


@app.command("funding")
def list_funding(
    category: FundingCategory | None = typer.Option(
        None, "--category", help="Filter by FundingCategory (A-G)."
    ),
    region: str | None = typer.Option(None, "--region", help="Geographic region filter."),
    work_arrangement: WorkArrangement | None = typer.Option(
        None, "--work-mode", help="Work arrangement filter."
    ),
    international_only: bool = typer.Option(
        False, "--international-only", help="Only show opportunities open to international students."
    ),
    limit: int = typer.Option(25, "--limit", min=1, max=200),
) -> None:
    """Inspect opportunity funding classifications and financial details."""
    _cfg, manager, _url = _load_runtime()
    with manager.session_scope() as session:
        opps = Repository(session).list_opportunities(
            region=region,
            work_arrangement=work_arrangement,
            funding_category=category,
            international_only=international_only,
            limit=limit,
        )

    if not opps:
        console.print("No opportunities stored yet.")
        return

    t = Table(title="Opportunities & Funding Classification")
    t.add_column("ID", justify="right")
    t.add_column("Title")
    t.add_column("Category")
    t.add_column("Stipend")
    t.add_column("Work Mode")
    for o in opps:
        stipend = f"{o.monthly_stipend} {o.currency or ''}".strip() if o.monthly_stipend else "unknown"
        t.add_row(str(o.id), o.title, o.funding_category.value, stipend, o.work_arrangement.value)
    console.print(t)


@app.command("match")
def match_opportunities(
    user_id: int = typer.Option(..., "--user-id", help="User profile ID to match against."),
    discipline: str | None = typer.Option(None, "--discipline", help="Filter by discipline."),
    region: str | None = typer.Option(None, "--region", help="Filter by geographic region."),
    country: str | None = typer.Option(None, "--country", help="Filter by country."),
    work_mode: WorkArrangement | None = typer.Option(
        None, "--work-mode", help="Filter by work arrangement."
    ),
    funding_category: FundingCategory | None = typer.Option(
        None, "--funding-category", help="Filter by FundingCategory (A-G)."
    ),
    min_score: float = typer.Option(0.0, "--min-score", min=0.0, max=100.0),
    exclude_ineligible: bool = typer.Option(
        False, "--exclude-ineligible", help="Exclude clearly ineligible opportunities."
    ),
    exclude_expired: bool = typer.Option(
        False, "--exclude-expired", help="Exclude expired opportunities."
    ),
    include_supervisors: bool = typer.Option(
        False, "--include-supervisors", help="Also rank matching professors and laboratories."
    ),
    limit: int = typer.Option(15, "--limit", min=1, max=100),
) -> None:
    """Match and rank opportunities (and optionally supervisors) against a user profile."""
    from src.matching.engine import MatchFilters, MatchingEngine

    cfg, manager, _url = _load_runtime()
    with manager.session_scope() as session:
        engine = MatchingEngine(session, cfg)
        filters = MatchFilters(
            discipline=discipline,
            region=region,
            country=country,
            work_arrangement=work_mode,
            funding_category=funding_category,
            exclude_ineligible=exclude_ineligible,
            include_expired=not exclude_expired,
            min_score=min_score,
            limit=limit,
        )
        try:
            result = engine.rank_opportunities(user_id, filters=filters, persist=True)
            sup_result = (
                engine.match_supervisors_and_labs(user_id, country=country, limit=limit, persist=True)
                if include_supervisors
                else None
            )
        except (ValueError, PermissionError) as exc:
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(code=1) from exc

    matches = result["matches"]
    if not matches:
        console.print("No matching opportunities found for the given filters.")
    else:
        t = Table(title=f"Ranked Opportunity Matches (User #{user_id})")
        t.add_column("Rank", justify="right")
        t.add_column("Title")
        t.add_column("Eligibility")
        t.add_column("Score", justify="right")
        t.add_column("Conf", justify="right")
        t.add_column("Funding")
        t.add_column("Source")
        t.add_column("Expired")
        for m in matches:
            opp = m["opportunity"]
            t.add_row(
                str(m["rank"]),
                opp["title"],
                m["eligibility"]["status"],
                f"{m['scores']['overall_score']:.1f}",
                f"{m['scores']['confidence_score']:.2f}",
                opp["funding_breakdown"]["category"],
                opp["source_type"],
                "yes" if opp["is_expired"] else "no",
            )
        console.print(t)
        top = matches[0]
        if top["recommendations"]:
            console.print(f"\n[bold]Top Match Recommendations ({top['opportunity']['title']}):[/bold]")
            for rec in top["recommendations"][:4]:
                console.print(f"  - {rec}")

    if sup_result and sup_result["matches"]:
        st = Table(title=f"Supervisor & Laboratory Matches (User #{user_id})")
        st.add_column("Type")
        st.add_column("Name")
        st.add_column("Institution")
        st.add_column("Score", justify="right")
        st.add_column("Accepting Evidence")
        for sm in sup_result["matches"]:
            st.add_row(
                sm["entity_type"],
                sm["name"],
                sm["institution_name"] or "unknown",
                f"{sm['alignment_score']:.1f}",
                sm["accepting_evidence_status"],
            )
        console.print(st)


@app.command("outreach")
def generate_outreach() -> None:
    """Generate personalized professor outreach drafts (Milestone 5)."""
    console.print("[yellow]Professor outreach assistant is scheduled for Milestone 5.[/yellow]")


@app.command("report")
def generate_report(
    report_type: str = typer.Option(
        "discovery", "--type", help="Report type: discovery (Milestones 3/6 add patterns, journeys)."
    ),
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Optional path to save Markdown report."
    ),
    limit: int = typer.Option(10, "--limit", min=1, max=100),
) -> None:
    """Generate a discovery report from stored database records."""
    if report_type != "discovery":
        console.print(
            f"[yellow]Report type '{report_type}' is scheduled for Milestones 3 and 6. "
            "Use --type discovery for retrieved records.[/yellow]"
        )
        return

    _cfg, manager, _url = _load_runtime()
    with manager.session_scope() as session:
        md = render_discovery_markdown(session, sample_limit=limit)

    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(md, encoding="utf-8")
        console.print(f"[green]Saved discovery report to {output}[/green]")
    else:
        console.print(md)


@app.command("full-scan")
def full_scan(
    discipline: str | None = typer.Option(None, "--discipline", help="Discipline to scan."),
    limit: int = typer.Option(10, "--limit", min=1, max=100),
) -> None:
    """Run discovery across all enabled platforms (Milestone 3 adds full journey synthesis)."""
    discover(
        discipline=discipline,
        platform=None,
        region=None,
        since=None,
        limit=limit,
        queries_per_platform=1,
        url=None,
        reset_checkpoints=False,
    )


@app.command("delete-profile")
def delete_profile(
    profile_id: int = typer.Argument(..., help="Database ID of the profile to delete."),
    kind: str = typer.Option("candidate", "--kind", help="Profile type: 'candidate' or 'user'."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation prompt."),
) -> None:
    """Delete a stored candidate or user profile and associated records."""
    if kind not in ("candidate", "user"):
        console.print("[red]--kind must be 'candidate' or 'user'.[/red]")
        raise typer.Exit(code=2)

    if not yes:
        confirmed = typer.confirm(f"Delete {kind} profile ID {profile_id} and associated records?")
        if not confirmed:
            console.print("Cancelled.")
            raise typer.Exit(code=0)

    _cfg, manager, _url = _load_runtime()
    with manager.session_scope() as session:
        repo = Repository(session)
        deleted = (
            repo.delete_candidate_profile(profile_id)
            if kind == "candidate"
            else repo.delete_user_profile(profile_id)
        )

    if not deleted:
        console.print(f"[red]{kind.capitalize()} profile ID {profile_id} not found.[/red]")
        raise typer.Exit(code=1)
    console.print(f"[green]Deleted {kind} profile ID {profile_id}.[/green]")


@app.command("onboard")
def onboard_user_cli(
    name: str = typer.Option(..., "--name", help="Full name"),
    email: str | None = typer.Option(None, "--email", help="Email address"),
    country: str | None = typer.Option(None, "--country", help="Country of residence"),
    university: str | None = typer.Option(None, "--university", help="University name"),
    degree: str | None = typer.Option(None, "--degree", help="Degree programme"),
    level: str = typer.Option("Undergraduate", "--level", help="Educational level"),
    discipline: list[str] | None = typer.Option(None, "--discipline", help="Discipline(s) of interest"),
    skill: list[str] | None = typer.Option(None, "--skill", help="Technical skill(s)"),
) -> None:
    """Register and onboard a new user profile via CLI."""
    cfg, manager, _url = _load_runtime()
    with manager.session_scope() as session:
        svc = UserProfileService(session, cfg)
        profile = svc.register_and_onboard(
            OnboardingRequest(
                full_name=name,
                email=email,
                country_of_residence=country,
                institution=university,
                degree=degree,
                educational_level=level,
                disciplines_of_interest=discipline or [],
                programming_languages=skill or [],
            )
        )
        summary = svc.generate_profile_summary(profile.id) or {}
    console.print(
        f"[green]Onboarded user ID {summary['user_id']}[/green] — "
        f"Completion: {summary['profile_completion_pct']}%, "
        f"Readiness: {summary['research_readiness']['overall_score']}/100 "
        f"({summary['research_readiness']['readiness_tier']})"
    )


@app.command("parse-cv")
def parse_cv_cli(
    user_id: int = typer.Argument(..., help="User profile ID"),
    file_path: Path = typer.Argument(..., help="Path to CV (.txt, .md, .docx, .pdf)"),
    apply: bool = typer.Option(False, "--apply", help="Apply extracted fields directly after parsing."),
) -> None:
    """Upload and parse a CV/academic document for a user profile."""
    if not file_path.exists():
        console.print(f"[red]File not found: {file_path}[/red]")
        raise typer.Exit(code=2)
    cfg, manager, _url = _load_runtime()
    content = file_path.read_bytes()
    with manager.session_scope() as session:
        svc = UserProfileService(session, cfg)
        doc = svc.upload_and_parse_document(
            user_id,
            filename=file_path.name,
            content_bytes=content,
            document_type="cv",
        )
        if apply:
            svc.review_and_apply_document(user_id, doc.id, apply_to_profile=True)
        console.print(
            f"[green]Parsed document ID {doc.id}[/green] ({doc.filename}), "
            f"status={doc.extraction_status}, "
            f"skills={doc.extracted_data.get('technical_skills')}"
        )


@app.command("readiness")
def readiness_cli(user_id: int = typer.Argument(..., help="User profile ID")) -> None:
    """Display explainable research readiness analysis for a user."""
    cfg, manager, _url = _load_runtime()
    with manager.session_scope() as session:
        summary = UserProfileService(session, cfg).generate_profile_summary(user_id)
    if summary is None:
        console.print(f"[red]User profile ID {user_id} not found.[/red]")
        raise typer.Exit(code=1)
    report = summary["research_readiness"]
    t = Table(
        title=f"Research Readiness: {report['overall_score']}/100 ({report['readiness_tier']})"
    )
    t.add_column("Dimension", style="cyan")
    t.add_column("Score", justify="right")
    t.add_column("Explanation")
    for d in report["dimensions"]:
        t.add_row(d["dimension"], f"{d['score']}/{d['max_score']}", d["explanation"])
    console.print(t)


if __name__ == "__main__":
    app()
