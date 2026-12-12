# Contributing to Research Internship Intelligence

Thank you for helping build an open, ethical, and evidence-driven research internship intelligence platform.

## Guiding Principles

1. **General-Purpose Design**: Never hardcode personal names, universities, degrees, locations, or disciplines. Everything must be configurable and discipline-agnostic.
2. **Evidence & Provenance**: Every extracted claim (candidate profile, internship, funding, professor supervision) must retain source URL, platform, retrieval timestamp, supporting excerpt, confidence level, and verification status.
3. **Ethical Collection**: Respect `robots.txt`, platform Terms of Service, and rate limits. Never bypass authentication, paywalls, or CAPTCHAs. Never store private emails or sensitive personal data.
4. **No Fabrication**: Mark unverified information as `unknown` or `unavailable` rather than guessing.
5. **Modular Architecture**: Keep collectors, extractors, analysers, matchers, and storage cleanly separated.

## Development Workflow

1. Fork the repository and create a feature branch (`git checkout -b feat/your-feature`).
2. Create a virtual environment and install dependencies:
   ```bash
   python -m venv .venv
   # Windows PowerShell: .\.venv\Scripts\Activate.ps1
   # macOS/Linux: source .venv/bin/activate
   pip install -e ".[dev]"
   ```
3. Run tests and linters before submitting a pull request:
   ```bash
   pytest
   ruff check src tests
   ```
4. Document any new data sources in `docs/data_sources.md` and update `config/platforms.yaml` with explicit rate limits and access methods.
