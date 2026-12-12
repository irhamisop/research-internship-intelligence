# System Architecture

Research Internship Intelligence follows a modular, layered pipeline so every stage—collection, extraction, analysis, matching, outreach, tracking, and reporting—can be tested, audited, and extended independently.

## Layered Design

```text
+-------------------------------------------------------------------+
|                        Interfaces                                 |
|   CLI (src/main.py)  |  FastAPI (src/api/)  |  Streamlit (UI)     |
+-------------------------------------------------------------------+
                                |
+-------------------------------------------------------------------+
|                     Domain Services                               |
|  Discovery (src/discovery/)   |  Analysis (src/analysis/)         |
|  Extraction (src/extraction/) |  Matching (src/matching/)         |
|  Outreach (src/outreach/)     |  Tracking (src/tracking/)         |
|  Reporting (src/reporting/)                                       |
+-------------------------------------------------------------------+
                                |
+-------------------------------------------------------------------+
|                 Configuration & Persistence                       |
|  YAML Config Loader (src/config.py)  <->  config/*.yaml           |
|  SQLAlchemy 2.0 Repository (src/database/)  <->  SQLite / Postgres|
+-------------------------------------------------------------------+
                                |
+-------------------------------------------------------------------+
|                 Compliant Data Collectors                         |
|  src/collectors/ (OpenAlex, Crossref, GitHub, Reddit, YouTube,    |
|                   University/Lab Sites, Portfolios, Web Search)   |
+-------------------------------------------------------------------+
```

## Core Design Principles

1. **Zero Hardcoded Profiles or Disciplines**: All disciplines, search terms, platform policies, funding categories, and scoring weights live in `config/*.yaml`.
2. **First-Class Evidence Provenance**: `EvidenceRecord` links to candidates, experiences, opportunities, institutions, and professors via typed entity references so every claim is traceable to a URL, timestamp, and confidence/verification status.
3. **Database Portability**: SQLAlchemy 2.0 ORM models work seamlessly with SQLite (`sqlite:///./data/rii.db`) for zero-setup local usage and PostgreSQL (`postgresql+psycopg://...`) for shared deployments.
4. **Human-in-the-Loop Outreach**: Outreach generation never dispatches emails automatically; drafts are persisted in `outreach_drafts` with `approved = False` until explicitly approved by the user.
5. **Privacy & Right to Delete**: `Repository.delete_candidate_profile()` and `Repository.delete_user_profile()` cleanly remove stored profiles and associated provenance/child records.
6. **Separation of Eligibility & Compatibility (Milestone 4)**: `src/matching/eligibility.py` evaluates hard constraints and expired deadlines independently from `src/matching/scoring.py`, which computes configurable 100-point compatibility scores, confidence based on available evidence, skill gaps, and supervisor/lab alignment (`src/matching/engine.py`).
