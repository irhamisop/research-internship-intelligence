# Data Sources & Ethical Collection Policy

Every external data source used by Research Internship Intelligence must be documented here and configured in `config/platforms.yaml`.

## Ethical & Legal Guardrails

- **No Auth / CAPTCHA / Paywall Bypass**: Collectors only access public, unauthenticated pages or documented public APIs with user-provided credentials.
- **Robots & Rate Limits**: HTML collectors verify `robots.txt` rules and enforce per-platform `requests_per_minute` limits.
- **No Private PII**: Private emails, phone numbers, and non-public records are never extracted or persisted.
- **Toggleable Sources**: Any source can be disabled cleanly via `enabled: false` in `config/platforms.yaml`.

## Supported Platforms

| Platform | Key | Access Method | Auth Required | Notes |
|---|---|---|---|---|
| GitHub | `github` | Official REST API | Optional (`GITHUB_TOKEN`) | Public profiles, repos, READMEs, open-source research artifacts. |
| OpenAlex | `openalex` | Official REST API | Optional (`OPENALEX_API_KEY` / `RII_CONTACT_EMAIL`) | Works, authors, affiliations, co-authorship, funding metadata. |
| Crossref | `crossref` | Official REST API | Optional (`RII_CONTACT_EMAIL`) | DOI metadata, publication dates, funder registries. |
| Reddit | `reddit` | Official API / public JSON | Optional (`REDDIT_CLIENT_ID`) | First-hand application & funding discussions in academic subreddits. |
| YouTube | `youtube` | YouTube Data API v3 | Yes (`YOUTUBE_API_KEY`) for API | Application breakdowns, lab talks, student experience videos. |
| University Sites | `university_sites` | Public HTML (`robots.txt` respected) | No | Official fellowship pages, news announcements, alumni spotlights. |
| Research Lab Sites | `lab_sites` | Public HTML (`robots.txt` respected) | No | Lab member directories, undergraduate researcher rosters, open calls. |
| Personal Portfolios | `portfolios` | Public HTML (`robots.txt` respected) | No | Public CVs, project writeups, research experience timelines. |
| LinkedIn | `linkedin` | `indexed_search` / `user_supplied` | N/A | Automated scraping disallowed; relies on public search snippets or user-supplied public links. |
| Google Scholar | `google_scholar` | `indexed_search` / `user_supplied` | N/A | Automated scraping restricted; cross-referenced via OpenAlex/Crossref or user-supplied URLs. |
| X / Twitter | `x_twitter` | Official API (optional) / `indexed_search` / `user_supplied` | Optional | Public research & internship announcements. |
| ResearchGate | `researchgate` | `indexed_search` / `user_supplied` | N/A | Automated scraping restricted; relies on public indexed metadata or user-supplied links. |
