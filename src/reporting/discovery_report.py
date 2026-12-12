"""Discovery report generator summarizing actual retrieved database records."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.database.models import DiscoveredSourceRecord, DiscoveryCheckpoint
from src.database.repository import Repository


def render_discovery_markdown(session: Session, *, sample_limit: int = 10) -> str:
    """Render a Markdown discovery report directly from stored database records."""
    repo = Repository(session)
    counts = repo.get_counts()

    platform_rows = session.execute(
        select(DiscoveredSourceRecord.platform, func.count(DiscoveredSourceRecord.id))
        .group_by(DiscoveredSourceRecord.platform)
        .order_by(func.count(DiscoveredSourceRecord.id).desc())
    ).all()

    candidates = repo.list_candidates(limit=sample_limit)
    institutions = repo.list_institutions(limit=sample_limit)
    opportunities = repo.list_opportunities(limit=sample_limit)
    sources = repo.list_discovered_sources(limit=sample_limit)

    lines: list[str] = [
        "# Research Internship Intelligence — Discovery Report",
        "",
        f"Generated at: `{datetime.now(UTC).isoformat()}`",
        "",
        "## Database Summary",
        "",
        "| Metric | Count |",
        "|---|---:|",
    ]
    for key, val in counts.items():
        lines.append(f"| {key} | {val} |")

    lines.extend(["", "## Records Collected by Source", ""])
    if platform_rows:
        lines.extend(["| Platform | Stored Sources |", "|---|---:|"])
        for plat, count in platform_rows:
            lines.append(f"| {plat} | {count} |")
    else:
        lines.append("_No sources collected yet._")

    lines.extend(["", "## Sample Discovered Sources", ""])
    if sources:
        for src in sources:
            lines.append(
                f"- **[{src.platform}]** [{src.title or src.source_url}]({src.source_url}) "
                f"(retrieved `{src.retrieved_at.isoformat()}`)"
            )
    else:
        lines.append("_None._")

    lines.extend(["", "## Sample Candidate Profiles", ""])
    if candidates:
        for c in candidates:
            links = ", ".join(f"{k}: {v}" for k, v in (c.profile_links or {}).items()) or "none"
            lines.append(
                f"- **{c.full_name or 'Anonymous/Unavailable'}** — "
                f"Tier: `{c.verification_tier}`, "
                f"Institution: `{c.current_institution or 'unknown'}`, "
                f"Pathway: `{c.primary_pathway}`, "
                f"Skills: `{', '.join(c.programming_languages) or 'unspecified'}`, "
                f"Links: {links}"
            )
    else:
        lines.append("_None._")

    lines.extend(["", "## Sample Institutions", ""])
    if institutions:
        for inst in institutions:
            lines.append(
                f"- **{inst.name}** (`{inst.institution_type}`, country: `{inst.country or 'unknown'}`)"
            )
    else:
        lines.append("_None._")

    lines.extend(["", "## Sample Opportunities & Funding Classification", ""])
    if opportunities:
        for opp in opportunities:
            stipend = (
                f"{opp.monthly_stipend} {opp.currency or ''}".strip()
                if opp.monthly_stipend
                else "unverified"
            )
            lines.append(
                f"- **{opp.title}** — Funding Category `{opp.funding_category.value}`, "
                f"Stipend: `{stipend}`, Work Mode: `{opp.work_arrangement.value}`, "
                f"URL: {opp.official_url or 'unavailable'}"
            )
    else:
        lines.append("_None._")

    ig_sources = session.scalars(
        select(DiscoveredSourceRecord).where(DiscoveredSourceRecord.platform == "instagram")
    ).all()
    ig_checkpoints = session.scalars(
        select(DiscoveryCheckpoint).where(DiscoveryCheckpoint.platform == "instagram")
    ).all()
    if ig_sources or ig_checkpoints:
        reels = sum(1 for s in ig_sources if (s.raw_payload or {}).get("is_reel"))
        transcribed = sum(
            1
            for s in ig_sources
            if (s.raw_payload or {}).get("video_analysis_status") == "ok"
        )
        caption_only = len(ig_sources) - transcribed
        confirmed = sum(
            1
            for s in ig_sources
            if ((s.raw_payload or {}).get("intelligence") or {}).get("classification")
            == "confirmed_internship_experience"
        )
        reported = sum(
            1
            for s in ig_sources
            if ((s.raw_payload or {}).get("intelligence") or {}).get("classification")
            == "reported_internship_experience"
        )
        ig_opps = sum(
            1
            for s in ig_sources
            if ((s.raw_payload or {}).get("intelligence") or {}).get("classification")
            == "internship_announcement"
        )
        ig_funding = sum(
            1
            for s in ig_sources
            if ((s.raw_payload or {}).get("intelligence") or {}).get("funding_category", "G")
            != "G"
        )
        restricted = sum(
            1
            for cp in ig_checkpoints
            if cp.last_status in ("error", "restricted_access", "skipped_missing_credentials")
        )
        lines.extend(
            [
                "",
                "## Instagram Intelligence Summary",
                "",
                "| Metric | Count |",
                "|---|---:|",
                f"| Instagram posts discovered | {len(ig_sources)} |",
                f"| Relevant Reels | {reels} |",
                f"| Videos successfully transcribed (video + caption) | {transcribed} |",
                f"| Caption-only analyses | {caption_only} |",
                f"| Confirmed internship experiences (independently verified) | {confirmed} |",
                f"| Reported internship experiences (self-reported) | {reported} |",
                f"| Opportunities identified | {ig_opps} |",
                f"| Posts with funding information extracted | {ig_funding} |",
                f"| Failed or restricted collection attempts | {restricted} |",
            ]
        )

    return "\n".join(lines) + "\n"
