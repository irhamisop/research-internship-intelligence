# Security & Privacy Policy

## Data Protection & Privacy Principles

Research Internship Intelligence processes publicly available academic and professional information. Contributors and operators must adhere to these safeguards:

1. **No Private PII**: Do not store private email addresses, phone numbers, home addresses, or non-public academic records.
2. **Right to Deletion**: The platform provides explicit deletion commands (`python -m src.main delete-profile`) and API endpoints to remove stored profiles and associated provenance records cleanly.
3. **No Credential Hardcoding**: All API tokens and database credentials must be supplied via environment variables (`.env`) and never committed to source control.
4. **Access Control Respect**: Collectors must never bypass authentication, CAPTCHAs, paywalls, or `robots.txt` directives.

## Reporting a Vulnerability

If you discover a security vulnerability, credential leak, or privacy issue:
- Do **not** open a public GitHub issue with exploit details.
- Report privately to the maintainers with reproduction steps and affected modules.
- We aim to acknowledge reports within 48 hours and remediate confirmed issues promptly.
