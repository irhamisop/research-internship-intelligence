"""Evidence-backed public profile enrichment without unverified identity merging."""

from __future__ import annotations

import ipaddress
import re
import socket
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from src.collectors.html_utils import parse_public_html
from src.database.models import UserProfile
from src.discovery.source_manager import SourceManager
from src.extraction.profile_extractor import extract_skills

_SAFE_HANDLE_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_ALLOWED_PORTS = {None, 80, 443}
_MAX_WEBSITE_BYTES = 2 * 1024 * 1024


class SSRFBlockedError(PermissionError):
    """Raised when an outbound URL fails SSRF validation."""


def _is_public_ip(ip_str: str) -> bool:
    """Return True only if ip_str is a globally routable public IP address."""
    try:
        ip = ipaddress.ip_address(ip_str.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    )


def validate_public_http_url(url: str) -> str:
    """Validate that a URL is public HTTP(S) and resolves only to globally routable IPs."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in ("http", "https"):
        raise SSRFBlockedError(f"Blocked URL scheme '{parsed.scheme}'; only http/https allowed.")
    if parsed.username or parsed.password:
        raise SSRFBlockedError("Blocked URL containing embedded credentials.")
    hostname = parsed.hostname
    if not hostname:
        raise SSRFBlockedError("Blocked URL with missing hostname.")
    if parsed.port not in _ALLOWED_PORTS:
        raise SSRFBlockedError(f"Blocked non-standard port '{parsed.port}'.")

    # Reject literal non-public IPs immediately
    try:
        ipaddress.ip_address(hostname.split("%")[0])
    except ValueError:
        pass
    else:
        if not _is_public_ip(hostname):
            raise SSRFBlockedError(f"Blocked non-public IP address '{hostname}'.")

    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    try:
        addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise SSRFBlockedError(f"DNS resolution failed for '{hostname}': {exc}") from exc

    if not addr_infos:
        raise SSRFBlockedError(f"DNS resolution returned no addresses for '{hostname}'.")

    for _family, _socktype, _proto, _canonname, sockaddr in addr_infos:
        ip_str = sockaddr[0]
        if not _is_public_ip(ip_str):
            raise SSRFBlockedError(
                f"Blocked URL '{hostname}' resolving to non-public IP '{ip_str}'."
            )
    return cleaned


def _fetch_public_website_safely(
    url: str,
    source_manager: SourceManager,
    *,
    max_redirects: int = 3,
    max_bytes: int = _MAX_WEBSITE_BYTES,
) -> tuple[str, str]:
    """Fetch a public webpage with SSRF validation on the initial URL and every redirect hop."""
    current_url = url
    for hop in range(max_redirects + 1):
        current_url = validate_public_http_url(current_url)
        if not source_manager.is_allowed_by_robots("portfolios", current_url):
            raise PermissionError(f"Blocked by robots.txt for {current_url}")
        source_manager._respect_rate_limit("portfolios")
        resp = source_manager._client.get(
            current_url,
            follow_redirects=False,
            timeout=source_manager.timeout_seconds,
        )
        if resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("location")
            if not location:
                raise SSRFBlockedError("Redirect response missing Location header.")
            if hop >= max_redirects:
                raise SSRFBlockedError("Exceeded maximum redirect hops during enrichment.")
            current_url = urljoin(current_url, location)
            continue
        resp.raise_for_status()
        if len(resp.content) > max_bytes:
            raise SSRFBlockedError("Personal website response exceeds maximum allowed size.")
        return current_url, resp.text
    raise SSRFBlockedError("Exceeded maximum redirect hops during enrichment.")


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
