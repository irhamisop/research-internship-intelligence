# Methodology

## 1. Evidence Provenance & Verification

Every extracted claim must record:
- `source_url`: Exact URL where the evidence was retrieved.
- `platform`: Source platform identifier.
- `retrieved_at`: UTC timestamp of retrieval.
- `supporting_text`: Verbatim quote or structured API snippet supporting the claim.
- `confidence_level`: `high`, `medium`, or `low`.
- `verification_status`:
  1. `directly_verified`: Confirmed on an official university, laboratory, programme, or primary academic registry (e.g., OpenAlex/Crossref DOI).
  2. `self_reported`: Reported by the individual in a public post, portfolio, CV, video, or interview.
  3. `inferred`: Synthesized from multiple public signals (explicitly labeled as inferred, never presented as fact).
  4. `unknown`: Cannot be verified from available evidence.

## 2. Funding Classification (Categories A–G)

Opportunities are never labeled "Fully Funded" based on institutional prestige. Classification strictly follows verified financial coverage:

- **Category A — Fully Funded**: Travel + accommodation + living stipend + programme fees verified covered.
- **Category B — Funded Research**: Stipend + accommodation + partial travel or research expenses covered.
- **Category C — Partially Funded**: Partial stipend, accommodation only, or travel reimbursement only.
- **Category D — Paid Internship**: Hourly wage, monthly salary, or fixed stipend without full relocation coverage.
- **Category E — Unpaid but Supported**: Housing, meals, or travel assistance provided without cash compensation.
- **Category F — Unpaid**: Explicitly confirmed unpaid with no financial support.
- **Category G — Unknown**: Financial coverage has not been verified.

## 3. Matching & Ranking Rubric

Default 100-point rubric (customizable in `config/scoring.yaml` or per user):
- Research interest alignment: **25**
- Academic eligibility: **20**
- Technical skills match: **15**
- Funding suitability: **15**
- Geographic suitability: **10**
- Work arrangement suitability: **10**
- Application feasibility: **5**

Recommendations prioritize genuine research alignment over institutional prestige and always report gaps, eligibility constraints, funding status, deadlines, and official application URLs.
