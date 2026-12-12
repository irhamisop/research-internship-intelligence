"""Shared HTML parsing and sanitization helpers for permitted public web pages."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

EMAIL_REGEX = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


@dataclass
class ParsedPublicPage:
    """Structured content extracted from a permitted public HTML page."""

    url: str
    title: str
    meta_description: str
    headings: list[str]
    clean_text: str
    links: list[str]


def parse_public_html(url: str, html: str, *, max_text_chars: int = 8000) -> ParsedPublicPage:
    """Parse HTML safely, stripping scripts/styles/boilerplate and private email strings."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()

    title = soup.title.get_text(" ", strip=True) if soup.title else url
    meta_tag = soup.find("meta", attrs={"name": "description"})
    meta_desc = ""
    if meta_tag and meta_tag.get("content"):
        meta_desc = str(meta_tag["content"]).strip()

    main_container = soup.find("main") or soup.find("article") or soup.find(attrs={"role": "main"})
    heading_root = main_container if main_container is not None else soup
    headings = [
        h.get_text(" ", strip=True)
        for h in heading_root.find_all(["h1", "h2", "h3"])
        if h.get_text(" ", strip=True)
    ][:20]

    # Collect links before stripping nav/footer so Apply/Eligibility/People links are preserved
    base_host = urlparse(url).netloc
    links: list[str] = []
    seen: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if not href or href.startswith(("#", "mailto:", "javascript:", "tel:")):
            continue
        abs_url = urljoin(url, href)
        parsed = urlparse(abs_url)
        if parsed.scheme in ("http", "https") and abs_url not in seen:
            # Keep same-site or relevant external portfolio/academic links
            if parsed.netloc == base_host or any(
                domain in parsed.netloc
                for domain in ("github.com", "arxiv.org", "orcid.org", "scholar.google")
            ):
                seen.add(abs_url)
                links.append(abs_url)
        if len(links) >= 60:
            break

    # Extract clean text prioritizing main/article content over header/nav/footer boilerplate
    raw_text = ""
    if main_container is not None:
        raw_text = main_container.get_text(" ", strip=True)
    if len(raw_text) < 80:
        for chrome in soup(["head", "nav", "footer", "aside"]):
            chrome.decompose()
        raw_text = soup.get_text(" ", strip=True)

    # Redact email addresses to avoid persisting private PII from public pages.
    sanitized_text = EMAIL_REGEX.sub("[redacted-email]", raw_text)
    sanitized_text = re.sub(r"\s+", " ", sanitized_text).strip()[:max_text_chars]

    return ParsedPublicPage(
        url=url,
        title=title[:300],
        meta_description=meta_desc[:500],
        headings=headings,
        clean_text=sanitized_text,
        links=links,
    )
