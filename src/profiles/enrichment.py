"""Evidence-backed public profile enrichment without unverified identity merging."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

import httpx

from src.collectors.html_utils import parse_public_html
from src.database.models import UserProfile
from src.discovery.source_manager import (
    SourceManager,
    SSRFBlockedError,
    validate_public_http_url,
)
from src.extraction.profile_extractor import extract_skills

_SAFE_HANDLE_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_MAX_WEBSITE_BYTES = 2 * 1024 * 1024


def _fetch_public_website_safely(
    url: str,
    source_manager: SourceManager,
    *,
    max_bytes: int = _MAX_WEBSITE_BYTES,
) -> tuple[str, str]:
    """Fetch a public webpage via SourceManager's SSRF-validated GET with size bounds."""
    resp = source_manager.get("portfolios", url, check_robots=True)
    if len(resp.content) > max_bytes:
        raise SSRFBlockedError("Personal website response exceeds maximum allowed size.")
    return str(resp.url), resp.text


@dataclass
class EnrichmentResult:
    """Outcome of attempting to enrich a user profile from a public external profile."""

    platform: str
    profile_url: str
    username_or_id: str | None
    verification_status: str  # "verified" | "insufficient_evidence" | "unavailable"
    verification_reason: str
    imported_data: dict[str, Any] = field(default_factory=dict)


def _names_corroborate(user_name: str | None, external_name: str | None) -> bool:
    if not user_name or not external_name:
        return False
    u_tokens = {t.lower() for t in user_name.split() if len(t) > 1}
    e_tokens = {t.lower() for t in external_name.split() if len(t) > 1}
    if not u_tokens or not e_tokens:
        return False
    overlap = u_tokens & e_tokens
    return len(overlap) >= min(2, len(u_tokens))


def enrich_from_public_profile(
    user: UserProfile,
    *,
    platform: str,
    profile_url: str,
    source_manager: SourceManager,
) -> EnrichmentResult:
    """Fetch public profile metadata and import only if identity evidence is sufficient."""
    plat = platform.lower().strip()
    parsed_url = urlparse(profile_url.strip())
    path_parts = [p for p in parsed_url.path.split("/") if p]
    handle = path_parts[-1] if path_parts else None

    if plat == "github":
        if not handle or not _SAFE_HANDLE_RE.match(handle):
            return EnrichmentResult(
                platform=plat,
                profile_url=profile_url,
                username_or_id=None,
                verification_status="insufficient_evidence",
                verification_reason="Could not determine valid GitHub username from URL.",
            )
        try:
            user_resp = source_manager.get("github", f"https://api.github.com/users/{handle}", check_robots=False)
            user_json = user_resp.json()
            repos_resp = source_manager.get(
                "github",
                f"https://api.github.com/users/{handle}/repos",
                params={"sort": "updated", "per_page": 10},
                check_robots=False,
            )
            repos_json = repos_resp.json() if isinstance(repos_resp.json(), list) else []
        except (PermissionError, httpx.HTTPError, ValueError) as exc:
            return EnrichmentResult(
                platform=plat,
                profile_url=profile_url,
                username_or_id=handle,
                verification_status="unavailable",
                verification_reason=f"GitHub profile fetch failed: {exc}",
            )

        ext_name = user_json.get("name")
        ext_email = user_json.get("email")
        ext_company = (user_json.get("company") or "").lstrip("@")
        email_match = bool(user.email and ext_email and user.email.lower() == ext_email.lower())
        name_match = _names_corroborate(user.full_name, ext_name)
        inst_match = bool(
            user.institution
            and ext_company
            and (user.institution.lower() in ext_company.lower() or ext_company.lower() in user.institution.lower())
        )
        url_declared = bool(user.github_url and handle.lower() in user.github_url.lower())

        if not (email_match or name_match or (url_declared and inst_match)):
            return EnrichmentResult(
                platform=plat,
                profile_url=profile_url,
                username_or_id=handle,
                verification_status="insufficient_evidence",
                verification_reason=(
                    f"Public GitHub profile '{handle}' (name='{ext_name}') does not have sufficient "
                    "corroborating evidence (name/email/institution match) to auto-merge."
                ),
            )

        repo_summaries = [
            {
                "title": r.get("name"),
                "url": r.get("html_url"),
                "description": r.get("description") or "",
                "language": r.get("language"),
            }
            for r in repos_json
            if isinstance(r, dict)
        ]
        all_text = " ".join(
            f"{r.get('description') or ''} {r.get('language') or ''}" for r in repos_json if isinstance(r, dict)
        )
        langs, tools = extract_skills(all_text)
        for r in repos_json:
            if isinstance(r, dict) and r.get("language") and r["language"] not in langs:
                langs.append(r["language"])

        return EnrichmentResult(
            platform=plat,
            profile_url=profile_url,
            username_or_id=handle,
            verification_status="verified",
            verification_reason=(
                "Corroborated via "
                + ", ".join(
                    reason
                    for reason, ok in (
                        ("matching email", email_match),
                        ("matching full name", name_match),
                        ("declared URL + institution", url_declared and inst_match),
                    )
                    if ok
                )
            ),
            imported_data={
                "projects": repo_summaries,
                "programming_languages": langs,
                "engineering_software": tools,
                "bio": user_json.get("bio"),
            },
        )

    if plat == "openalex":
        if not handle or not _SAFE_HANDLE_RE.match(handle):
            return EnrichmentResult(
                platform=plat,
                profile_url=profile_url,
                username_or_id=None,
                verification_status="insufficient_evidence",
                verification_reason="Could not determine valid OpenAlex author ID from URL.",
            )
        try:
            resp = source_manager.get("openalex", f"https://api.openalex.org/authors/{handle}", check_robots=False)
            data = resp.json()
        except (PermissionError, httpx.HTTPError, ValueError) as exc:
            return EnrichmentResult(
                platform=plat,
                profile_url=profile_url,
                username_or_id=handle,
                verification_status="unavailable",
                verification_reason=f"OpenAlex fetch failed: {exc}",
            )

        ext_name = data.get("display_name")
        if not _names_corroborate(user.full_name, ext_name):
            return EnrichmentResult(
                platform=plat,
                profile_url=profile_url,
                username_or_id=handle,
                verification_status="insufficient_evidence",
                verification_reason=(
                    f"OpenAlex author '{ext_name}' does not sufficiently match user name '{user.full_name}'."
                ),
            )
        return EnrichmentResult(
            platform=plat,
            profile_url=profile_url,
            username_or_id=handle,
            verification_status="verified",
            verification_reason="OpenAlex author display_name matches user profile.",
            imported_data={
                "works_count": data.get("works_count", 0),
                "cited_by_count": data.get("cited_by_count", 0),
                "display_name": ext_name,
            },
        )

    if plat == "personal_website":
        try:
            final_url, html_text = _fetch_public_website_safely(profile_url, source_manager)
            parsed = parse_public_html(final_url, html_text)
        except SSRFBlockedError:
            raise
        except (PermissionError, httpx.HTTPError) as exc:
            return EnrichmentResult(
                platform=plat,
                profile_url=profile_url,
                username_or_id=parsed_url.netloc,
                verification_status="unavailable",
                verification_reason=f"Personal website fetch failed: {exc}",
            )
        name_in_page = bool(user.full_name and user.full_name.lower() in parsed.clean_text.lower())
        if not name_in_page:
            return EnrichmentResult(
                platform=plat,
                profile_url=profile_url,
                username_or_id=parsed_url.netloc,
                verification_status="insufficient_evidence",
                verification_reason="User full name was not found on the public webpage.",
            )
        langs, tools = extract_skills(parsed.clean_text)
        return EnrichmentResult(
            platform=plat,
            profile_url=profile_url,
            username_or_id=parsed_url.netloc,
            verification_status="verified",
            verification_reason="User full name verified on public personal website.",
            imported_data={
                "page_title": parsed.title,
                "programming_languages": langs,
                "engineering_software": tools,
            },
        )

    # Indexed-only platforms (LinkedIn, Google Scholar, ResearchGate): record link without scraping behind login walls
    return EnrichmentResult(
        platform=plat,
        profile_url=profile_url,
        username_or_id=handle,
        verification_status="unverified",
        verification_reason=(
            f"Recorded {plat} link as user-supplied reference without automated scraping behind platform walls."
        ),
        imported_data={},
    )
