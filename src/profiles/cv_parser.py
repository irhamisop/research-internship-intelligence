"""CV and academic document parsing without inventing missing qualifications."""

from __future__ import annotations

import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.extraction.profile_extractor import extract_skills
from src.profiles.taxonomy import SKILL_TAXONOMY, normalize_skills

_SECTION_HEADERS: dict[str, tuple[str, ...]] = {
    "education": ("education", "academic background", "qualifications", "academic qualifications"),
    "research_experience": ("research experience", "research", "laboratory experience", "lab experience"),
    "projects": ("projects", "research projects", "academic projects", "selected projects"),
    "publications": ("publications", "papers", "preprints", "conference papers", "journal articles"),
    "technical_skills": ("skills", "technical skills", "competencies", "tools & technologies"),
    "certifications": ("certifications", "certificates", "licenses"),
    "awards": ("awards", "honors", "honours", "scholarships", "fellowships", "achievements"),
    "employment_history": ("experience", "employment", "work experience", "employment history", "industry experience"),
}

_GPA_RE = re.compile(r"\b(?:GPA|CGPA)\s*[:\-]?\s*(\d\.\d{1,2}(?:\s*/\s*\d\.\d)?)\b", re.IGNORECASE)
_YEAR_RE = re.compile(r"\b(20\d{2}|19\d{2})\b")
_DEGREE_RE = re.compile(
    r"\b(B\.?Sc\.?|B\.?Eng\.?|B\.?Tech\.?|B\.?A\.?|M\.?Sc\.?|M\.?Eng\.?|M\.?S\.?|M\.?A\.?|Ph\.?D\.?|Bachelor(?:'s)?|Master(?:'s)?)\b",
    re.IGNORECASE,
)


@dataclass
class ParsedCVData:
    """Structured result of parsing an uploaded CV or academic document."""

    raw_text: str
    extracted_data: dict[str, Any] = field(default_factory=dict)
    source_snippets: dict[str, str] = field(default_factory=dict)
    parse_warnings: list[str] = field(default_factory=list)
    review_required: bool = True


def _sanitize_text(raw: str) -> str:
    """Strip non-printable control characters while keeping newlines and tabs."""
    return "".join(ch for ch in raw if ch in ("\n", "\r", "\t") or ord(ch) >= 32)


DEFAULT_MAX_DOCX_UNCOMPRESSED_BYTES = 10 * 1024 * 1024
_MAX_DOCX_COMPRESSION_RATIO = 100


def _read_zip_entry_bounded(
    zf: zipfile.ZipFile,
    member_name: str,
    max_bytes: int,
) -> bytes:
    """Read a ZIP member with strict uncompressed size and compression ratio bounds."""
    info = zf.getinfo(member_name)
    if info.file_size > max_bytes:
        raise ValueError(
            f"DOCX entry '{member_name}' uncompressed size ({info.file_size} bytes) "
            f"exceeds maximum allowed {max_bytes} bytes."
        )
    if (
        info.compress_size > 0
        and info.file_size > 1_000_000
        and (info.file_size / info.compress_size) > _MAX_DOCX_COMPRESSION_RATIO
    ):
        raise ValueError("DOCX entry rejected due to suspicious compression ratio.")

    chunks: list[bytes] = []
    total = 0
    with zf.open(info, "r") as stream:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(
                    f"DOCX entry '{member_name}' exceeded maximum uncompressed size of {max_bytes} bytes."
                )
            chunks.append(chunk)
    return b"".join(chunks)


def extract_text_from_bytes(
    filename: str,
    content: bytes,
    *,
    max_docx_uncompressed_bytes: int = DEFAULT_MAX_DOCX_UNCOMPRESSED_BYTES,
) -> str:
    """Extract plain text from .txt, .md, .json, .docx, or .pdf files."""
    if not content:
        return ""
    ext = Path(filename).suffix.lower()

    if ext in (".txt", ".md", ".csv", ""):
        return _sanitize_text(content.decode("utf-8", errors="replace"))

    if ext == ".json":
        try:
            obj = json.loads(content.decode("utf-8", errors="replace"))
            return _sanitize_text(json.dumps(obj, indent=2))
        except ValueError:
            return _sanitize_text(content.decode("utf-8", errors="replace"))

    if ext == ".docx":
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                xml_bytes = _read_zip_entry_bounded(
                    zf, "word/document.xml", max_docx_uncompressed_bytes
                )
            if b"<!DOCTYPE" in xml_bytes or b"<!ENTITY" in xml_bytes:
                raise ValueError("DOCX XML contains disallowed DOCTYPE or ENTITY declarations.")
            root = ET.fromstring(xml_bytes)
            paragraphs: list[str] = []
            for para in root.iter():
                if para.tag.endswith("}p"):
                    texts = [node.text for node in para.iter() if node.tag.endswith("}t") and node.text]
                    if texts:
                        paragraphs.append("".join(texts))
            return _sanitize_text("\n".join(paragraphs))
        except (zipfile.BadZipFile, KeyError, ET.ParseError):
            return ""

    if ext == ".pdf":
        # Try pypdf if installed, otherwise fall back to lightweight PDF text stream extraction.
        try:
            from pypdf import PdfReader  # type: ignore[import-not-found]

            reader = PdfReader(io.BytesIO(content))
            return _sanitize_text("\n".join(page.extract_text() or "" for page in reader.pages))
        except Exception:
            return _sanitize_text(_extract_pdf_text_fallback(content))

    return _sanitize_text(content.decode("utf-8", errors="replace"))


def _extract_pdf_text_fallback(content: bytes) -> str:
    """Best-effort pure-Python PDF text extraction for uncompressed or FlateDecode streams."""
    chunks: list[str] = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", content, re.DOTALL):
        stream_bytes = match.group(1)
        decoded = stream_bytes
        try:
            decoded = zlib.decompress(stream_bytes)
        except zlib.error:
            pass
        text = decoded.decode("latin-1", errors="ignore")
        for lit in re.findall(r"\(([^()]*)\)\s*Tj", text):
            chunks.append(lit)
        for arr in re.findall(r"\[(.*?)\]\s*TJ", text, re.DOTALL):
            parts = re.findall(r"\(([^()]*)\)", arr)
            if parts:
                chunks.append("".join(parts))
    if chunks:
        return "\n".join(chunks)
    # Fallback for plain-text PDFs or test fixtures
    return content.decode("utf-8", errors="ignore")


def _split_sections(text: str) -> dict[str, list[str]]:
    """Group non-empty lines under detected CV section headings."""
    sections: dict[str, list[str]] = {"header": []}
    current = "header"

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        normalized = re.sub(r"[:#*\-_]+", "", line).strip().lower()
        matched_section: str | None = None
        if len(normalized) <= 45:
            for sec_key, aliases in _SECTION_HEADERS.items():
                if normalized in aliases:
                    matched_section = sec_key
                    break
        if matched_section:
            current = matched_section
            sections.setdefault(current, [])
        else:
            sections.setdefault(current, []).append(line)

    return sections


def parse_cv_text(text: str) -> ParsedCVData:
    """Parse CV/document text into structured fields without fabricating missing data."""
    cleaned = _sanitize_text(text).strip()
    warnings: list[str] = []
    if not cleaned:
        warnings.append("Document contained no extractable readable text.")
        return ParsedCVData(
            raw_text="",
            extracted_data={
                "full_name": None,
                "email": None,
                "education": [],
                "academic_qualifications": [],
                "gpa": None,
                "expected_graduation_year": None,
                "research_experience": [],
                "projects": [],
                "publications": [],
                "technical_skills": {
                    "programming_languages": [],
                    "engineering_and_scientific_software": [],
                    "lab_techniques": [],
                    "research_methodologies": [],
                },
                "certifications": [],
                "awards": [],
                "employment_history": [],
                "portfolio_links": {"publication_links": []},
            },
            source_snippets={},
            parse_warnings=warnings,
            review_required=True,
        )

    sections = _split_sections(cleaned)
    header_lines = sections.get("header", [])

    # Name & Email (only if explicitly present and looks like a human name)
    email_match = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", cleaned)
    email = email_match.group(0) if email_match else None

    full_name: str | None = None
    if header_lines:
        first_line = re.sub(r"^[#*\s]+", "", header_lines[0]).strip()
        if (
            first_line
            and "@" not in first_line
            and "http" not in first_line.lower()
            and 1 <= len(first_line.split()) <= 5
            and re.match(r"^[A-Za-z][A-Za-z\s\.\-']+$", first_line)
        ):
            full_name = first_line

    # Portfolio links
    urls = re.findall(r"https?://[^\s\)\],>]+", cleaned)
    portfolio_links: dict[str, Any] = {"publication_links": []}
    for url in urls:
        low = url.lower()
        if "github.com" in low and "github_url" not in portfolio_links:
            portfolio_links["github_url"] = url
        elif "linkedin.com" in low and "linkedin_url" not in portfolio_links:
            portfolio_links["linkedin_url"] = url
        elif "scholar.google" in low and "google_scholar_url" not in portfolio_links:
            portfolio_links["google_scholar_url"] = url
        elif "researchgate.net" in low and "researchgate_url" not in portfolio_links:
            portfolio_links["researchgate_url"] = url
        elif "doi.org" in low or "arxiv.org" in low:
            portfolio_links["publication_links"].append(url)
        elif "personal_website" not in portfolio_links:
            portfolio_links["personal_website"] = url

    # Education & Academic Qualifications
    edu_lines = sections.get("education", [])
    edu_text = " ".join(edu_lines)
    gpa_match = _GPA_RE.search(edu_text) or _GPA_RE.search(cleaned)
    degree_match = _DEGREE_RE.search(edu_text)
    years = [int(y) for y in _YEAR_RE.findall(edu_text)]
    education: list[dict[str, Any]] = []
    for line in edu_lines:
        if len(line) > 4:
            education.append({"entry": line.lstrip("-•* ")})

    academic_qualifications: list[str] = []
    if degree_match:
        academic_qualifications.append(degree_match.group(0))

    # Research Experience, Projects, Publications, Certifications, Awards, Employment
    research_experience = [
        {"summary": line.lstrip("-•* ")} for line in sections.get("research_experience", [])
    ]
    projects = [
        {"title": line.lstrip("-•* "), "description": line.lstrip("-•* ")}
        for line in sections.get("projects", [])
    ]
    publications = [
        {"title": line.lstrip("-•* ")} for line in sections.get("publications", [])
    ]
    certifications = [line.lstrip("-•* ") for line in sections.get("certifications", [])]
    awards = [line.lstrip("-•* ") for line in sections.get("awards", [])]
    employment_history = [
        {"summary": line.lstrip("-•* ")} for line in sections.get("employment_history", [])
    ]

    # Technical skills (extracted from explicit text only)
    langs, tools = extract_skills(cleaned)
    lab_techniques: list[str] = []
    methodologies: list[str] = []
    for skill_name, (category, aliases) in SKILL_TAXONOMY.items():
        if any(re.search(rf"\b{re.escape(alias)}\b", cleaned, re.IGNORECASE) for alias in (skill_name, *aliases)):
            if category == "lab_technique" and skill_name not in lab_techniques:
                lab_techniques.append(skill_name)
            elif category == "research_methodology" and skill_name not in methodologies:
                methodologies.append(skill_name)
            elif category in ("engineering_software", "scientific_software") and skill_name not in tools:
                tools.append(skill_name)

    extracted_data: dict[str, Any] = {
        "full_name": full_name,
        "email": email,
        "education": education,
        "academic_qualifications": academic_qualifications,
        "gpa": gpa_match.group(1).replace(" ", "") if gpa_match else None,
        "expected_graduation_year": max(years) if years else None,
        "research_experience": research_experience,
        "projects": projects,
        "publications": publications,
        "technical_skills": {
            "programming_languages": normalize_skills(langs),
            "engineering_and_scientific_software": normalize_skills(tools),
            "lab_techniques": normalize_skills(lab_techniques),
            "research_methodologies": normalize_skills(methodologies),
        },
        "certifications": certifications,
        "awards": awards,
        "employment_history": employment_history,
        "portfolio_links": portfolio_links,
    }

    source_snippets = {
        sec: "\n".join(lines[:5])[:500]
        for sec, lines in sections.items()
        if lines and sec != "header"
    }

    return ParsedCVData(
        raw_text=cleaned,
        extracted_data=extracted_data,
        source_snippets=source_snippets,
        parse_warnings=warnings,
        review_required=True,
    )
