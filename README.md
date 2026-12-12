# Research Internship Intelligence

An open-source, modular research intelligence platform that helps students and researchers from **any academic discipline, country, or educational level** discover, analyse, and pursue prestigious research internships, visiting student positions, and funded fellowships worldwide.

Unlike standard job boards that only list open vacancies, Research Internship Intelligence investigates **how successful candidates actually obtained their positions** — analyzing their prior research, publications, GitHub portfolios, outreach paths, and verified funding arrangements.

---

## Core Capabilities (9-Phase Architecture)

1. **Global Research Intelligence Mining**: Multi-source discovery across 10+ public platforms (GitHub, OpenAlex, Crossref, Reddit, YouTube, university & lab pages, personal portfolios, and indexed public profiles) with strict evidence provenance.
2. **User Discovery & Profiling**: Discipline-agnostic interactive onboarding comparing a user's academic/technical profile against evidence from real successful candidates.
3. **Location & Work Arrangement Filtering**: Geographic filtering (worldwide, regional, country, city), work modes (`fully_remote`, `hybrid`, `on_site`, `flexible`, `unknown`), and international eligibility/visa extraction.
4. **Funding & Financial Intelligence**: 7-tier funding classification (`Category A — Fully Funded` through `Category G — Unknown`) with itemized stipend, housing, flight, meal, visa, and out-of-pocket cost modeling.
5. **Institution & Professor Discovery**: Discovery of universities, national labs, R&D centers, and professors with verifiable evidence of supervising undergraduate/visiting researchers.
6. **Opportunity Matching & Ranking**: Weighted scoring (100-point customizable rubric prioritizing actual research fit over institutional prestige) with transparent match explanations.
7. **Professor Outreach Intelligence**: Personalized outreach drafts grounded in a professor's recent papers and lab projects (always requiring explicit user approval).
8. **Application Tracker**: Full lifecycle tracking (`Discovered` → `Accepted`/`Rejected`), contact logs, deadlines, and reminders.
9. **Personal Development Roadmap**: Evidence-backed preparation plans across Immediate, 30-day, 90-day, 6-month, and long-term horizons.

---

## Current Milestone Status

This repository is being built incrementally in milestones:

- **Milestone 1 (Implemented)**:
  - Open-source scaffolding (`LICENSE` MIT, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`, `.env.example`, `pyproject.toml`, `Dockerfile`, `docker-compose.yml`), [`SKILL.md`](SKILL.md), and `docs/`.
  - Modular YAML configuration (`config/*.yaml`) + Pydantic loader (`src/config.py`).
  - SQLAlchemy 2.0 relational schema & repository (`src/database/`) for SQLite and PostgreSQL, evidence provenance, incremental checkpoints, and cascading profile deletion.
- **Milestone 2 (Implemented)**:
  - Multi-discipline, multi-platform query generator (`src/discovery/query_generator.py`) producing 200+ targeted queries across all configured or custom disciplines.
  - Rate-limited, retry-capable, `robots.txt`-enforcing `SourceManager` (`src/discovery/source_manager.py`) with URL and content-hash deduplication.
  - Working public collectors (`src/collectors/`):
    - **Zero-key live sources**: `github`, `openalex`, `crossref`, `university_sites`, `lab_sites`, and `portfolios`.
    - **Credential-gated / optional-key sources**: `youtube` (`YOUTUBE_API_KEY`), `reddit` (`REDDIT_CLIENT_ID` + `REDDIT_CLIENT_SECRET` required when unauthenticated JSON returns HTTP 403), and indexed search for `linkedin`, `google_scholar`, `x_twitter`, `researchgate` (`BRAVE_SEARCH_API_KEY`, `TAVILY_API_KEY`, or `SERPAPI_KEY`).
  - Incremental pagination checkpoints (`discovery_checkpoints`), raw source deduplication (`discovered_source_records`), and rule-based extraction (`src/extraction/`) into candidates, experiences, institutions, opportunities, funding Categories A–G, and `evidence_records`.
  - Sample live discovery report: [`docs/sample_discovery_report.md`](docs/sample_discovery_report.md).
- **Milestone 2.5 & Milestone 3 (Implemented)**:
  - 7-tier candidate verification classification (`src/extraction/candidate_verifier.py`), structured evidence extraction, and compliant Instagram Reel/post collection & transcription (`src/collectors/instagram.py`, `src/collectors/video_transcriber.py`).
  - User onboarding, CV parsing (`.txt`, `.md`, `.docx`, `.pdf`), public profile enrichment, readiness scoring, privacy controls, and full account export/deletion (`src/profiles/`).
- **Milestone 4 (Implemented)**:
  - Explainable Opportunity Matching & Eligibility Engine (`src/matching/`):
    - Separate deterministic eligibility analysis (`eligibility.py`) with expired-deadline detection and missing-info handling.
    - Configurable 100-point scoring (`scoring.py`, `config/scoring.yaml`, user overrides) across academic compatibility, research alignment, technical skills (exact + transferable), funding (Categories A–G), geography/work mode, supervisor/lab alignment (`supervisor_matcher.py`), and application feasibility.
    - Skill-gap analysis & actionable recommendations (`explanations.py`), opportunity intelligence & conflicting-evidence detection (`engine.py`), FastAPI endpoints (`/opportunities/{id}`, `/users/{id}/matches*`, `/users/{id}/supervisor-matches*`), and `match` CLI command.
- **Milestones 5–7 (Planned / Scaffolded)**:
  - Professor outreach assistant, application tracker UI, and Streamlit frontend.

---

## Quick Start

### 1. Clone and create a virtual environment

```bash
git clone https://github.com/example/research-internship-intelligence.git
cd research-internship-intelligence
python -m venv .venv
```

Activate the virtual environment:

- **Windows (PowerShell)**:
  ```powershell
  .\.venv\Scripts\Activate.ps1
  ```
- **macOS / Linux**:
  ```bash
  source .venv/bin/activate
  ```

### 2. Install dependencies

```bash
pip install -r requirements.txt
# Or editable install with dev tools:
pip install -e ".[dev]"
```

### 3. Configure environment

```bash
cp .env.example .env
```

All core features work with SQLite and zero paid API keys. Public discovery works immediately out of the box with **GitHub, OpenAlex, Crossref, public university/lab sites, and personal portfolios**. Add optional keys in `.env` to unlock credential-gated sources:

| Variable | Platform(s) | Requirement |
|---|---|---|
| `GITHUB_TOKEN` | `github` | Optional (raises API rate limits) |
| `OPENALEX_API_KEY` / `RII_CONTACT_EMAIL` | `openalex`, `crossref` | Optional / free polite-pool identification |
| `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET` | `reddit` | Required if unauthenticated Reddit JSON returns `403 Blocked` |
| `YOUTUBE_API_KEY` | `youtube` | Required (`YouTube Data API v3`) |
| `BRAVE_SEARCH_API_KEY` / `TAVILY_API_KEY` / `SERPAPI_KEY` | `linkedin`, `google_scholar`, `x_twitter`, `researchgate` | Required for indexed search snippets |

### 4. Initialize the database and inspect CLI

```bash
python -m src.main init-db
python -m src.main config
python -m src.main --help
```

### 5. Run the FastAPI server

```bash
uvicorn src.api.main:app --reload
```

Visit `http://127.0.0.1:8000/docs` for interactive OpenAPI documentation.

### 6. Run tests

```bash
pytest
```

---

## CLI Overview

```bash
python -m src.main init-db
python -m src.main config
python -m src.main discover --discipline robotics --platform github --limit 10
python -m src.main report --type discovery --output docs/sample_discovery_report.md
python -m src.main profiles
python -m src.main journeys
python -m src.main institutions
python -m src.main professors
python -m src.main funding
python -m src.main match --user-id 1 --include-supervisors
python -m src.main outreach
python -m src.main report
python -m src.main full-scan
python -m src.main delete-profile <candidate_id>
```

---

## Ethical & Open-Source Commitments

- **Zero Fabrication**: Unverified attributes are marked `unknown` or `unavailable`. Inferred claims are never presented as directly verified facts.
- **Provenance First**: Every claim tracks `source_url`, `platform`, `retrieved_at`, `supporting_text`, `confidence_level`, and `verification_status`.
- **Policy Compliance**: Respects `robots.txt`, rate limits, and platform Terms of Service. Never bypasses authentication, CAPTCHAs, or paywalls.
- **Privacy**: Does not store private contact info or sensitive PII. Supports full deletion of stored profiles and cascading provenance records.

---

## Documentation

- [`SKILL.md`](SKILL.md) — Systematic AI coding agent operational guide
- [`docs/architecture.md`](docs/architecture.md) — System architecture and module boundaries
- [`docs/data_sources.md`](docs/data_sources.md) — Supported platforms, access policies, and rate limits
- [`docs/methodology.md`](docs/methodology.md) — Evidence classification, funding taxonomy, and matching rubric
- [`docs/setup.md`](docs/setup.md) — Local, PostgreSQL, and Docker deployment instructions
