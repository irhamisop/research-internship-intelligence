# Research Internship Intelligence (RII)

> An evidence-backed, skill-based research internship, funding, laboratory, and supervisor intelligence platform.

**GitHub Description:** *Evidence-backed, skill-based research internship discovery, enrichment, eligibility analysis, and explainable student matching platform (FastAPI + SQLAlchemy).*  
**Suggested Topics:** `research-internships`, `fastapi`, `sqlalchemy`, `skill-matching`, `academic-discovery`, `python`, `higher-education`, `explainable-ai`

---

## 1. Project Overview

Research Internship Intelligence (RII) helps university students across engineering, computer science, physical sciences, life sciences, economics, and interdisciplinary fields discover and match with verified research internships, visiting student programmes, funded fellowships, laboratories, and supervisors worldwide.

## 2. Problem Statement

Conventional internship job boards rely on keyword search over unverified listings, hide funding and international eligibility details, ignore whether a student's technical skills transfer across disciplines, and provide no explanation for why a programme fits—or does not fit—an applicant.

## 3. What RII Does

RII separates **background discovery & enrichment** from **student-facing recommendation**:

1. Background collectors and enrichment pipelines fetch official university, national laboratory, and research programme pages, verify claims, normalize URLs, and store structured records with field-level provenance in RII's database.
2. Students register, build an academic & technical skill profile (or upload a `.txt`/`.pdf`/`.docx` CV), and run explainable matching **strictly against the stored database** (students do not trigger live web searches during matching).
3. RII returns ranked recommendations with independent eligibility assessments, multi-dimensional compatibility scores, matched strengths, missing skill gaps, linked labs/supervisors, and application tracking.

## 4. Key Features

- **Database-First Discovery & Enrichment**: Multi-source ingestion (`university_sites`, `lab_sites`, `github`, `openalex`, `crossref`, `portfolios`, plus optional credential-gated sources) with `robots.txt` compliance, rate limiting, canonical URL normalization, cross-source deduplication, and same-origin subpage enrichment.
- **Evidence Provenance & Anti-Fabrication**: Every extracted claim (`funding_category`, `disciplines`, `official_url`, `application_deadline`, `academic_requirements`, `required_skills`) stores source URLs, retrieval timestamps, confidence scores, and verification status (`EvidenceRecord`). Missing fields remain unverified rather than invented.
- **Multi-Disciplinary Intelligence**: Opportunities support multiple tagged academic disciplines (e.g., Aerospace + Mechanical + Robotics) and filter across all tags.
- **7-Tier Funding Classification (A–G)**: Models stipend, housing, travel, meals, insurance, and visa assistance from `Category A` (Fully Funded) to `Category G` (Unknown).
- **Explainable Matching & Deterministic Eligibility**: Separates eligibility (`eligible`, `likely_eligible`, `eligibility_uncertain`, `insufficient_information`, `ineligible`) from weighted compatibility scoring across academic background, research topics, exact & transferable skills, funding, geography/work mode, supervisor alignment, and application feasibility.
- **Laboratory & Supervisor Linking**: Extracts public research laboratories and faculty/PIs without persisting private PII (emails redacted) and links them to opportunities.
- **Student Web UI & Application Tracker**: Single-origin responsive web interface served by FastAPI (`/`), supporting registration, JWT login, profile editing, CV parsing, opportunity browsing, explainable matching, evidence inspection, and lifecycle tracking (`discovered` → `applied` → `accepted`).

## 5. System Architecture

```text
+-------------------------------------------------------------------+
|  Background Discovery & Enrichment (CLI / Admin)                  |
|  QueryGenerator -> SourceManager (SSRF/DNS/robots/rate-limit)     |
|  -> Collectors -> Extractors -> OpportunityEnrichmentService      |
+---------------------------------+---------------------------------+
                                  |
                                  v
+-------------------------------------------------------------------+
|  Relational Store (SQLite / PostgreSQL via SQLAlchemy 2.0)        |
|  institutions, laboratories, professors, opportunities,           |
|  evidence_records, user_profiles, opportunity_matches,            |
|  supervisor_matches, applications, revoked_tokens                 |
+---------------------------------+---------------------------------+
                                  |
                                  v
+-------------------------------------------------------------------+
|  Student Application (FastAPI + Self-Contained Web UI at /)       |
|  Auth (JWT + bcrypt + RBAC) -> Profile & CV Service               |
|  -> MatchingEngine (Eligibility + Scoring + Skill Gaps)           |
|  -> Application Tracker                                           |
+-------------------------------------------------------------------+
```

## 6. Discovery-to-Matching Workflow

```text
Discover -> Verify -> Enrich -> Store -> Build Student Profile -> Match -> Explain -> Apply
```

1. **Discover & Verify**: `src/discovery/search_engine.py` runs incremental queries and enforces SSRF/DNS/redirect validation in `src/discovery/source_manager.py`.
2. **Enrich & Store**: `src/discovery/enrichment.py` fetches official pages + up to 2 same-origin eligibility/apply/FAQ subpages, preserves stronger existing evidence, flags expired deadlines, links labs/professors, and writes `EvidenceRecord` rows.
3. **Profile & Match**: Students authenticate, edit skills/interests/preferences or upload a CV (`src/profiles/`), and run `MatchingEngine` (`src/matching/engine.py`) against stored DB rows.
4. **Explain & Apply**: Results explain scores, eligibility checks, and skill gaps; students inspect provenance and track applications in `applications`.

## 7. Technology Stack

- **Backend**: Python 3.12, FastAPI, Uvicorn, Pydantic v2, Typer + Rich (CLI)
- **Database**: SQLAlchemy 2.0, SQLite (default) / PostgreSQL-compatible schema with reversible migrations (`001`–`006`)
- **HTTP & Parsing**: `httpx`, `beautifulsoup4`, `pypdf`, `python-docx`, `pyyaml`
- **Security**: `bcrypt` password hashing, `PyJWT` access tokens with `jti` revocation and `token_version`, SSRF/DNS/redirect validation, CSP & security headers, in-memory sliding-window rate limiter
- **Frontend**: Vanilla HTML5, CSS3, and ES6 JavaScript served directly by FastAPI (zero Node build toolchain)
- **Testing**: `pytest`, `pytest-cov`, FastAPI `TestClient`

## 8. Database Architecture

Core tables defined in [`src/database/models.py`](src/database/models.py) and managed via [`src/database/migrations.py`](src/database/migrations.py):

- `institutions`, `laboratories`, `professors`: Academic organizations, research groups, and public supervisor records.
- `opportunities`: Multi-discipline research programmes (`disciplines`, `source_urls`, `first_discovered_at`, `laboratory_id`, `professor_id`, funding A–G fields, eligibility flags, `is_expired`).
- `evidence_records`: Field-level provenance (`entity_type`, `entity_id`, `field_name`, `source_url`, `supporting_text`, `verification_status`, `confidence_level`).
- `user_profiles`, `user_documents`, `user_external_profiles`: Student academic profiles, parsed CVs, auth credentials/roles, and privacy controls.
- `opportunity_matches`, `supervisor_matches`, `applications`: Persisted recommendations, skill gaps, explanations, and application lifecycle state.
- `discovered_source_records`, `discovery_checkpoints`, `revoked_tokens`, `schema_migrations`: Crawl state, token revocation, and migration tracking.

## 9. Matching and Eligibility Methodology

- **Strict Eligibility Separation** ([`src/matching/eligibility.py`](src/matching/eligibility.py)): Evaluates deadline expiration, academic level (`undergraduate_eligible`, `graduate_eligible`), nationality/international rules, university restrictions, GPA, and prior research requirements independently of compatibility score. Missing fields never count as confirmed eligibility.
- **Weighted Compatibility Scoring** ([`src/matching/scoring.py`](src/matching/scoring.py), [`config/scoring.yaml`](config/scoring.yaml)): Combines research interest alignment, academic compatibility (multi-discipline + coursework), technical skills (exact + transferable clusters in [`src/matching/skill_matcher.py`](src/matching/skill_matcher.py)), funding suitability, geography/work arrangement, supervisor alignment, and application feasibility.
- **Explainability** ([`src/matching/explanations.py`](src/matching/explanations.py)): Produces per-dimension explanations, existing strengths, `missing_technical_skills`, and concrete next-step recommendations.

## 10. Installation Instructions

```bash
git clone https://github.com/<your-username>/research-internship-intelligence.git
cd research-internship-intelligence
python -m venv .venv
```

Activate and install:

- **Windows PowerShell**:
  ```powershell
  .\.venv\Scripts\Activate.ps1
  pip install -r requirements.txt
  ```
- **macOS / Linux**:
  ```bash
  source .venv/bin/activate
  pip install -r requirements.txt
  ```

## 11. Windows PowerShell Launch Instructions

Use the included launcher script [`scripts/launch.ps1`](scripts/launch.ps1):

```powershell
.\scripts\launch.ps1
```

Or launch manually:

```powershell
$env:RII_JWT_SECRET = python -c "import secrets; print(secrets.token_urlsafe(48))"
.\.venv\Scripts\python.exe -m src.main init-db
.\.venv\Scripts\python.exe -m uvicorn src.api.main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/` for the student web UI (or `http://127.0.0.1:8000/docs` for the OpenAPI docs).

To populate or refresh opportunities in the background:

```powershell
.\.venv\Scripts\python.exe -m src.main discover --platform university_sites --queries-per-platform 50 --limit 30
.\.venv\Scripts\python.exe -m src.main discover --platform lab_sites --queries-per-platform 50 --limit 30
.\.venv\Scripts\python.exe -m src.main enrich --limit 30 --max-subpages 2
```

## 12. Environment Configuration

Copy `.env.example` to `.env` (never commit `.env`):

| Variable | Purpose | Default / Requirement |
|---|---|---|
| `RII_ENV` | Runtime environment (`development`, `test`, `production`) | `development` |
| `RII_DATABASE_URL` | SQLite or PostgreSQL connection string | `sqlite:///./data/rii.db` |
| `RII_JWT_SECRET` | HS256 JWT signing secret (≥ 32 chars) | Required outside `test` |
| `RII_CORS_ORIGINS` | Comma-separated allowed origins (no `*`) | `http://localhost:8501,http://127.0.0.1:8501` |
| `RII_RATE_LIMIT_ENABLED` | Enable single-process sliding-window rate limiting | `true` |
| `RII_CONTACT_EMAIL` | Optional polite contact email for OpenAlex/Crossref | Optional |
| `GITHUB_TOKEN`, `YOUTUBE_API_KEY`, etc. | Optional API tokens for extended collectors | Optional |

## 13. Folder Structure

```text
research-internship-intelligence/
├── config/          # YAML configs (disciplines, platforms, scoring, seed_sources)
├── data/            # Local SQLite database directory (ignored by Git except .gitkeep)
├── docs/            # Architecture, methodology, data sources, setup docs
├── frontend/        # Self-contained HTML/CSS/JS student web UI
├── scripts/         # Windows PowerShell launcher (launch.ps1)
├── src/
│   ├── api/         # FastAPI endpoints, JWT auth, RBAC, CSP & rate limiting
│   ├── collectors/  # Public HTML, GitHub, OpenAlex, Crossref, YouTube, etc.
│   ├── database/    # SQLAlchemy models, reversible migrations (001-006), repository
│   ├── discovery/   # QueryGenerator, SourceManager (SSRF/robots), DiscoveryEngine, Enrichment
│   ├── extraction/  # Funding A-G, structured evidence, discipline, lab/prof extractors
│   ├── matching/    # Eligibility, scoring, skills, geography, funding, explanations
│   ├── profiles/    # Student onboarding, CV parser, readiness, privacy export/delete
│   └── main.py      # Typer CLI entrypoints
└── tests/           # 54 automated unit, security, migration, and E2E integration tests
```

## 14. Testing and Validation Results

- **Regression Suite**: `pytest --cov=src --cov-report=term-missing -q` → **54 passed, 0 failed**, **83% coverage**.
- **Live Seed Dataset**: Verified local SQLite database (`20` deduplicated opportunities across `9` primary / `13` tagged disciplines, `33` institutions, `12` laboratories, `7` supervisors, `171` evidence records).
- **Browser E2E Verification**: Verified registration, profile saving, matching, evidence modal inspection, application tracking, reload persistence, and sign-out/sign-in via browser DOM automation.

## 15. Known Limitations

- **Client-Rendered External Sites**: Some university/lab pages block automated requests (`HTTP 403`) or render deadlines/stipends solely via JavaScript, resulting in unverified fields (`Funding Category G` or `Deadline unverified`).
- **Single-Process Beta Rate Limiter**: `InMemoryRateLimiter` supports `workers=1`; multi-worker production hosting requires Redis or an external API gateway.
- **Browser Token Storage**: The beta web UI stores the JWT in `sessionStorage` rather than `HttpOnly` cookies.
- **No Email Delivery / Automated Outreach**: RII prepares data and tracks applications; it never sends automated emails or submits applications on a student's behalf.

## 16. Future Development Direction

- Add headless/API-accessible official programme feeds and periodic background scheduler support.
- Upgrade browser authentication to `HttpOnly` SameSite cookies with CSRF protection and Redis-backed rate limiting for multi-worker cloud hosting.
- Expand professor/supervisor discovery via OpenAlex/Crossref author-to-lab resolution.

---

## License & Contributing

- Licensed under the [MIT License](LICENSE).
- Contributions are welcome—see [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).
