# VRITAN Public Health Surveillance — Governance, Privacy & Legal Prerequisites

> **Important Notice**: Automated clinical disease surveillance in VRITAN is currently validated against **isolated synthetic demonstration data (`NOT A REAL OUTBREAK`)**. Real patient records must **not** be ingested, backfilled, or transmitted to external AI providers until all legal, clinical, ethical, and technical governance prerequisites below are formally signed off.

---

## 1. Regulatory & Legal Approvals Required Before Processing Real Patient Data

1. **Statutory Public Health Mandate (India / State IDSP Alignment)**:
   - Written designation, data-sharing MoU, or statutory notification under applicable Central/State public health reporting frameworks (e.g., National Centre for Disease Control / Integrated Disease Surveillance Programme — IDSP / Integrated Health Information Platform — IHIP, and state Epidemic Diseases Act rules) authorizing VRITAN to aggregate notifiable disease signals from participating facilities.
   - Do **not** infer public-health reporting authority solely from a VRITAN government portal registration or Super Admin approval.

2. **Digital Personal Data Protection Act, 2023 (DPDPA) Compliance**:
   - Lawful processing basis recorded per facility and per patient cohort: either explicit informed consent covering anonymized epidemiological surveillance or a verified statutory public-health exemption.
   - Data Fiduciary / Data Processor agreements (DPAs) signed between VRITAN and every participating hospital/clinic organization.
   - Documented retention & minimization schedule (raw clinical text and internal extraction provenance restricted to clinical care / authorized audit roles; regional aggregates retain no direct patient identifiers).

3. **ABDM / Health Data Management Policy & Institutional Ethics Review**:
   - Ethics Committee / Institutional Review Board (IRB) approval where epidemiological analysis or retrospective clinical backfill is undertaken.
   - Clinical governance sign-off defining disease-specific confirmation rules (e.g., laboratory RT-PCR / IgM ELISA confirmation criteria vs. AI-extracted suspected signals).

4. **External AI Processor Controls (Minimum Necessary Data Principle)**:
   - Enterprise zero-retention API agreement / BAA-equivalent terms with external LLM providers before sending de-identified clinical snippets.
   - Local PII scrubbing (`_scrub_pii_for_ai`) must strip names, phone numbers, emails, Aadhaar/VRITAN IDs, and exact street/house addresses prior to any external API call.
   - Local rule-based & catalog normalization remains the default fallback so patient care workflows never depend on external AI availability.

---

## 2. Built-In Technical Safeguards Enforced by VRITAN

| Control | Implementation |
|---|---|
| **No Raw Clinical Text Exposure** | `GET /api/v1/government/surveillance/overview` returns only aggregate counts; free-text clinical notes, prescriptions, lab reports, and exact patient addresses are excluded by schema and query design. |
| **Strict Jurisdiction Isolation** | Government accounts resolve scope (`national` / `state` / `district`) via `SurveillanceJurisdiction` / verified authority registration. Out-of-scope `state` or `district` filter requests fail with HTTP `403`. |
| **Independent 3-Dimension Tracking** | Patient Residential Address (`res_*`), Treatment Facility Location (`treat_*`), and Verified Probable Exposure (`exp_*`) are stored and queried independently without cross-dimension assumptions or double-counting. |
| **Small-Cohort & Complementary Suppression** | Live surveillance releases fixed cohorts with at least five distinct people. Totals, trends and exports use the same released cases. Locality and cross-state care tables apply additional complementary suppression when a peer row would reveal a small count. |
| **Repeated Query Re-Identification Guard** | Cohort eligibility is computed before user-adjustable geographic and date filters. Narrow requests are rate-limited and audited. Comparing saved releases across clinical corrections or successive reporting snapshots still requires a separate disclosure-risk assessment. |
| **AI Never Independently Confirms** | Extraction marks signals as `suspected` / `pending_verification`; confirmed status requires explicit clinician `final_diagnosis` without uncertainty qualifiers and/or positive confirmatory lab evidence. |
| **Historical Backfill Safety Guard** | `run_surveillance_backfill` defaults to `include_synthetic_only=True` and blocks processing non-synthetic historical reports unless explicitly authorized. |
| **Clinical Workflow Non-Blocking** | Finalized consultation reports, pending job creation and failed completion payloads are persisted in the clinical database. The worker processes queued jobs and reconciles consultation outbox entries. The worker keeps clinical text local. |

---

## 3. Scope & Interpretation Guardrails

- VRITAN statistics measure **near-real-time reports from participating VRITAN facilities**, **not** true population-wide disease prevalence or incidence across non-participating providers.
- Suspected cases, ruled-out differentials, family history mentions, test orders (`"Test for dengue"`), and historical illnesses (`"5 years ago"`) are separated from active confirmed counts.
- Post-finalization clinical corrections automatically revise the episode classification, recompute impacted daily/regional aggregates, and withdraw invalidated alerts while preserving full immutable revision history in `consultation_report_revisions`.
