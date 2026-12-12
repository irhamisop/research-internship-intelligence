---
name: research-internship-intelligence
description: Systematic open-source research internship intelligence workflow for discovering candidates, verifying evidence and funding, mapping institutions/professors, matching opportunities, drafting outreach, and tracking applications across any discipline worldwide.
---

# SKILL: Research Internship Intelligence

## 1. Project Purpose

`research-internship-intelligence` is a general-purpose, open-source intelligence platform for discovering, analyzing, and pursuing research internships, fellowships, and visiting researcher placements worldwide across **any academic discipline, country, or educational level**.

An AI coding agent using this skill must:
- Never hardcode any individual's name, university, degree, skills, location, or discipline.
- Never fabricate people, internships, institutions, funding details, or application outcomes.
- Attach provenance (`source_url`, `platform`, `retrieved_at`, `supporting_text`, `confidence_level`, `verification_status`) to every extracted claim.
- Distinguish clearly between `directly_verified`, `self_reported`, `inferred`, and `unknown` information.
- Never classify an opportunity as fully funded solely from prestige; verify every financial component explicitly.

---

## 2. Installation

### Local Python 3.12+ Environment

```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
source .venv/bin/activate

pip install -r requirements.txt
# Optional dev tools:
pip install -e ".[dev]"
```

### Environment Variables

```bash
cp .env.example .env
```

Key environment variables (all optional for offline/local SQLite operation):
- `RII_DATABASE_URL`: Defaults to `sqlite:///./data/rii.db`. Set `postgresql+psycopg://...` for PostgreSQL.
- `RII_DEFAULT_CURRENCY`: Default target currency for financial normalization (e.g., `USD`, `EUR`, `GBP`).
- `RII_USER_AGENT` & `RII_CONTACT_EMAIL`: Polite identification for OpenAlex and Crossref APIs.
- `GITHUB_TOKEN`, `YOUTUBE_API_KEY`, `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET`: Optional public API keys.

### Database Initialization

```bash
python -m src.main init-db
```

---

## 3. Configuration

All domain rules live in YAML files under `config/` and are validated at runtime by `src/config.py`:

| File | Purpose |
|---|---|
| `config/platforms.yaml` | Enables/disables each data source, sets access policy (`api`, `public_html`, `indexed_search`, `user_supplied`), rate limits, and `robots.txt` enforcement. |
| `config/search_queries.yaml` | Base internship/fellowship search terms, outreach/pathway keywords, and query combination templates. |
| `config/disciplines.yaml` | Extensible catalog of academic disciplines, subtopics, and custom user-added disciplines. |
| `config/funding_categories.yaml` | Canonical definitions for Funding Categories A–G and itemized financial fields. |
| `config/scoring.yaml` | Default 100-point matching weights, match tier thresholds, and customizable overrides. |
| `config/seed_sources.yaml` | Configurable public university & research laboratory programme URLs (`university_sites`, `lab_sites`). |

To disable any platform without editing code, set `enabled: false` under its entry in `config/platforms.yaml`.

---

## 4. Available Commands

Run via `python -m src.main <command>` (or `rii <command>` if installed with `pip install -e .`):

| Command | Description | Key Options |
|---|---|---|
| `init-db` | Create/verify database tables | `--database-url` |
| `config` | Print validated active configuration summary | `--section` (`platforms`, `disciplines`, `funding`, `scoring`, `queries`) |
| `discover` | Run incremental discovery queries across enabled platforms | `--discipline`, `--platform`, `--region`, `--limit`, `--queries-per-platform`, `--url`, `--reset-checkpoints` |
| `profiles` | List or inspect discovered candidate profiles | `--discipline`, `--country`, `--limit` |
| `journeys` | View or analyze successful candidate journeys | `--min-confidence`, `--limit` |
| `institutions` | List or discover research institutions & labs | `--country`, `--discipline`, `--limit` |
| `professors` | Discover and inspect aligned professors | `--discipline`, `--undergrad-evidence`, `--limit` |
| `funding` | Inspect or classify opportunity funding tiers | `--category`, `--currency`, `--international-only` |
| `match` | Score opportunities against a user profile | `--user-id`, `--discipline`, `--region`, `--country`, `--work-mode`, `--funding-category`, `--min-score`, `--exclude-ineligible`, `--exclude-expired`, `--include-supervisors`, `--limit` |
| `outreach` | Generate professor outreach drafts (never auto-sends) | `--professor-id`, `--user-id` |
| `report` | Generate markdown intelligence reports | `--type` (`discovery`; Milestones 3/6 add `patterns`, `journeys`), `--output`, `--limit` |
| `full-scan` | Run end-to-end discovery, extraction, and analysis pipeline | `--discipline`, `--limit` |
| `delete-profile` | Delete a stored candidate or user profile and cascaded records | `<profile_id>`, `--kind` (`candidate` / `user`), `--yes` |

---

## 5. Search Methodology

1. Load active disciplines from `config/disciplines.yaml` (plus any user-supplied `--discipline`).
2. Combine role terms from `config/search_queries.yaml` (e.g., `"Undergraduate Research Intern"`, `"Visiting Research Student"`, `"Summer Research Programme"`, `"Fully Funded Research Internship"`) with discipline keywords and pathway indicators (e.g., `"cold email"`, `"accepted"`, `"fellowship"`, `"research group"`).
3. Filter target platforms via `config/platforms.yaml` (`enabled: true`).
4. Route each query through the appropriate compliant collector (`src/collectors/`):
   - Use official public APIs first (GitHub API, OpenAlex API, Crossref API, YouTube Data API, Reddit OAuth/public JSON).
   - Use polite `httpx` + `BeautifulSoup` only on public university, lab, and portfolio pages while respecting `robots.txt` and per-host delays.
   - For platforms restricting automated scraping (e.g., LinkedIn, X/Twitter, Google Scholar, ResearchGate), rely strictly on publicly indexed search snippets, official RSS/APIs where available, or user-provided URLs — never bypass logins, paywalls, or CAPTCHAs.

---

## 6. Data Collection Methodology

Every collector outputs standardized raw collection records containing:
- `source_url` (exact canonical URL)
- `platform` (matching `config/platforms.yaml` key)
- `retrieved_at` (UTC ISO-8601 timestamp)
- `raw_excerpt` / `supporting_text`
- `http_status` / collection metadata

Collectors must:
1. Check `platforms.yaml` before making any request; skip disabled sources immediately.
2. Enforce configured `requests_per_minute` rate limits, `robots.txt` rules (for HTML sources), and exponential backoff on `429`/`5xx`.
3. Persist pagination state in `discovery_checkpoints` and deduplicate URLs in `discovered_source_records` so repeated runs resume cleanly without duplicating data.
4. Strip or redact private email addresses, phone numbers, and sensitive personal identifiers.
5. Skip credential-gated sources cleanly (`skipped_missing_credentials`) when required API keys (`YOUTUBE_API_KEY`, `BRAVE_SEARCH_API_KEY`/`TAVILY_API_KEY`/`SERPAPI_KEY`, or `REDDIT_CLIENT_ID`/`REDDIT_CLIENT_SECRET`) are missing.

---

## 7. Profile Extraction

When extracting candidate profiles (`src/extraction/profile_extractor.py`):
1. Populate only fields supported by retrieved text or API payloads.
2. Separate structured fields across:
   - Basic info (public name/handle, institution, degree level, country, public URLs)
   - Academic background (university, degree, explicitly published GPA only, awards/fellowships)
   - Research experiences (host institution, lab/group, supervisor, title, duration, year, outputs)
   - Technical background (languages, tools, lab techniques, simulation software, methodologies)
   - Portfolio links (GitHub repos, papers, demos, personal website)
   - Pathway / how obtained (`official_programme`, `direct_professor_outreach`, `cold_email`, `university_nomination`, `scholarship_application`, `networking`, `prior_research`, `conference_connection`, `unknown`)
3. Mark missing fields explicitly as `null` / `unknown` — never infer GPA, ethnicity, nationality, or application method without evidence.

---

## 8. Funding Classification

Every opportunity is classified strictly according to `config/funding_categories.yaml`:

- **Category A — Fully Funded**: Verified full travel coverage + accommodation + living stipend + programme fees covered.
- **Category B — Funded Research**: Monthly/weekly stipend + accommodation + partial/some travel or research expenses covered.
- **Category C — Partially Funded**: Partial stipend, or accommodation-only, or travel reimbursement only.
- **Category D — Paid Internship**: Hourly wage, monthly salary, or fixed internship stipend without full relocation/travel package.
- **Category E — Unpaid but Supported**: Accommodation, meals, or travel assistance without cash stipend/salary.
- **Category F — Unpaid**: Explicitly verified as providing no financial support.
- **Category G — Unknown**: Funding details have not been verified from primary sources.

Always extract itemized fields (`monthly_stipend`, `total_compensation`, `currency`, `accommodation_covered`, `meals_covered`, `international_flights_covered`, `local_transport_covered`, `visa_assistance`, `insurance_covered`, `programme_fees_covered`, `relocation_allowance`, `estimated_out_of_pocket`) and convert amounts to the user's selected currency with the conversion rate/timestamp noted.

---

## 9. Matching Methodology

Score opportunities on a 0–100 scale using `config/scoring.yaml` (overridable per user):

- Research interest alignment: `25`
- Academic eligibility: `20`
- Technical skills match: `15`
- Funding suitability: `15`
- Geographic suitability: `10`
- Work arrangement suitability: `10`
- Application feasibility: `5`

Classify total score into:
- `Excellent Match` (85–100, and eligible)
- `Strong Match` (70–84, and eligible)
- `Possible Match` (50–69)
- `Stretch Opportunity` (30–49)
- `Not Currently Eligible` (hard eligibility failure or < 30)

Every recommendation MUST output: why it matches, why it does not match, eligibility gaps, funding situation, deadline, required documents, official application URL, and overall confidence level.

---

## 10. Evidence Verification

Every factual claim stored in the `evidence_records` table requires:
- `source_url`
- `platform`
- `retrieved_at`
- `supporting_text`
- `confidence_level`: `high` | `medium` | `low`
- `verification_status`: `directly_verified` | `self_reported` | `inferred` | `unknown`

Agent verification checklist:
1. Does the `supporting_text` actually appear in the retrieved source?
2. Is `verification_status` set to `directly_verified` ONLY when confirmed by an official institutional/programme page or primary API record?
3. Are personal posts (Reddit, X, blogs, YouTube) labeled `self_reported`?
4. Are derived links (e.g., matching a GitHub repo to a paper) labeled `inferred`?

---

## 11. Reporting

Reports (`src/reporting/`) aggregate verified database records into Markdown and JSON outputs:
- **Pattern Analysis Report**: Common prerequisites, prior research rates, GitHub/publication frequency, outreach vs. formal programme ratios, and recurring host labs.
- **Candidate Journey Timelines**: Chronological evidence-backed timelines for successful candidates.
- **Opportunity & Funding Dossiers**: Filterable by geography, work arrangement, international eligibility, and Funding Category A–G.
- **User Gap & Roadmap Reports**: Evidence-backed comparison between a user profile and successful Phase 1 candidates, divided into Immediate, 30-day, 90-day, 6-month, and long-term milestones.

---

## 12. Troubleshooting

- **`Database not initialized` or missing tables**: Run `python -m src.main init-db`.
- **Rate limit / HTTP 429 from OpenAlex or GitHub**: Set `RII_CONTACT_EMAIL` (OpenAlex polite pool) and `GITHUB_TOKEN` in `.env`, or lower `requests_per_minute` in `config/platforms.yaml`.
- **Platform returns blocked/login wall**: Do not attempt workarounds. Keep the platform in `indexed_search` or `user_supplied` mode in `config/platforms.yaml`.
- **SQLite `database is locked`**: Avoid concurrent write processes against SQLite, or switch `RII_DATABASE_URL` to PostgreSQL.

---

## 13. Extension Instructions

### Adding a New Platform Collector
1. Register the platform entry in `config/platforms.yaml` with `access_method`, `rate_limit`, and `respect_robots_txt: true`.
2. Create a module in `src/collectors/<platform>.py` implementing the standard collector interface.
3. Document terms, rate limits, and public fields in `docs/data_sources.md`.
4. Add unit tests with mocked HTTP payloads in `tests/`.

### Adding a New Discipline
Add an entry to `config/disciplines.yaml` or pass `--discipline "<custom discipline>"` at CLI runtime.

### Adding a New Report or Scoring Criterion
Update `config/scoring.yaml` (ensuring weights sum to 100 or normalizing explicitly) and extend `src/matching/` and `tests/`.
