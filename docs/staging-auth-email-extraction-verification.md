# VRITAN staging sign-in, email and extraction

## Stakeholder sign-in

The old staging launcher imported the application and invoked the previous seed every time it started. The startup status backfill defaulted unsupported roles to `PENDING_EMAIL_VERIFICATION`. Branch administrators store their approval on the account, so this replaced an existing approval even where the branch and its linked membership were active. The repair restored 74 synthetic branch accounts whose branch email, active membership, email verification and super-administrator approval matched. It logged one audit event per account. Startup now skips development backfills and the old seed for the existing SQLite sandbox.

Staging password records use bcrypt `$2b$` hashes. The installed bcrypt 4.3.0 emitted Passlib’s compatibility warning about its version attribute. Password tests still successfully verified the hashes. Account approval, role and branch checks remain in the sign-in path. The isolated SQLite database was also missing nine identity tables required by current Account and Google-linking code. The additive migration passed on a disposable database before the nine tables were created in the existing sandbox. Existing account, patient, record, appointment and verification-token counts matched before and after the migration. SQLite integrity and foreign-key checks passed. Chrome verified password sign-in and the normal dashboard redirect for doctor, hospital administrator, branch administrator, pharmacist, laboratory technician, government authority and super administrator. The patient phone form was checked in staging. Registration, returning sign-in and proof replay denial were exercised with a disposable offline patient fixture.

The registration identifier supplied for the requested doctor acceptance run belongs to a pending government-authority application in this SQLite sandbox. It has no doctor profile and is outside the current SMTP allowlist. The government application was preserved. The completed live Google acceptance run needs the correct doctor application and an owner-controlled Google identity. The automated tests complete explicit Google linking and sign-in through the app with verified-token fixtures. A pending role can open Account and remains ineligible for a doctor workspace. [Firebase Google sign-in](https://firebase.google.com/docs/auth/web/google-signin)

## SMTP verification and owner setup

The existing protected staging configuration authenticated to Gmail on port 587. The provider accepted one message to the explicitly configured test mailbox on 2 December 2026. Gmail confirmed `VRITAN staging SMTP check VR-QA-02DEC26` in the inbox. The probe contained synthetic text and no registration code or patient data. OTP, resend, reset and approval or invitation flows were exercised through disposable tests. The inbox probe verified the configured transport and recipient, while the workflow tests covered failures and pending application preservation. Appointment email submission follows the same recipient and transport controls.

To rotate the credential, use a dedicated staging sender and create a fresh Gmail app password under a Google account with 2-Step Verification, if that account supports app passwords. Specify the authorized test recipients privately. The setup script prompts for the password with masked input, checks the known compromised credential, and stores the new password using Windows DPAPI under the current Windows identity. Port 587 uses certificate-validated STARTTLS and port 465 uses implicit TLS. The production SMTP host must accept the intended sender address. [Google app passwords](https://support.google.com/mail/answer/185833?hl=en)

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File 'D:\Vritan\scripts\Set-VritanStagingSmtp.ps1'
```

The launcher loads the protected settings by default in Staging mode. System Health reports configuration and probe results. The SMTP transport treats rejected submissions as failures. A submitted message can be confirmed in the destination inbox. The authorized recipient list is explicit. It excludes reserved synthetic domains and compatibility entries formerly added automatically by the old seeder.

## Extraction evidence

The [historical confidence audit](extraction-confidence-audit.md) records the old calculation and code references. In an offline replay of generated documents, the previous pipeline gave 76.35 to a printed fixture it labeled a general medical report, 47.01 to a blood report it labeled a prescription, and 69.00 to a Hindi radiology fixture it labeled a radiology report. The scanned PDF without a transcription yielded zero. These are fresh reproductions on synthetic documents.

The patient card now shows evidence points from 0 to 100. For component scores on a 0–100 scale, the calculation is

```text
E = 0.15 × image readability + 0.20 × transcription readability
  + 0.25 × independent source agreement + 0.20 × format validation
  + 0.15 × source evidence + 0.05 × completeness
```

An unavailable component contributes zero and keeps its original weight. Agreement uses independently transcribed fields available from both sources. Format validation checks numeric and unit syntax. Source evidence records matching excerpts and page information. Completeness tracks the expected fields for the recognized structure. Image readability uses source resolution, contrast and edge clarity. Classification is displayed separately and has no weight in the evidence score. The starting weights were retained for this benchmark. The synthetic sample is too small for accuracy calibration.

For example, `Paracetamol 500 mg | twice daily | oral | 5 days` records the name, dosage, unit, frequency, route and duration separately. Every clinical field requires the patient to compare it with the original. If another transcription reads `250 mg`, dosage remains unknown and both source excerpts are retained. A lab row such as `Hemoglobin | 13.4 | g/dL | 11.0 - 15.0` retains the test value, unit and reference range independently. Native PDF excerpts include page coordinates when available. The patient can confirm or correct each value while the original extracted value, source evidence and audit history remain available.

Uploaded originals are preserved byte-for-byte. OCR works on copies with EXIF orientation, contour-based perspective correction when a page outline is detected, deskewing, adaptive contrast and noise reduction, and JPEG compression. PDFs use native text where possible and OCR on scanned pages within the first three pages. The UI shows unavailable pages and the processing cap. Gemini transcribes the attachment independently when available. OCR.Space returns text that the app can use and no calibrated OCR confidence score is consumed. [OCR.Space API contract](https://ocr.space/ocrapi)

## Reproducible benchmark

Run from `D:\Vritan\backend` with a new fixture directory.

```powershell
& .\venv\Scripts\python.exe benchmark_document_extraction.py --fixture-dir D:\Vritan\.codex-runtime\extraction-selected-fixtures
```

The benchmark contains 13 labelled cases with printed and handwriting-font prescriptions, blur, rotation, low lighting, Telugu text, multi-unit labs, radiology, a discharge summary, a multi-page report, a contradiction, non-medical text and illegibility. It measures both versions using the same synthetic OCR transcripts. The rendered inputs are available for provider-specific testing. The transcript replay measures downstream extraction, and the shared input has the same character and word error rates in both runs.

| Measure | Historical | Evidence pipeline |
| --- | ---: | ---: |
| Exact field matches | 17 / 56 | 46 / 56 |
| Field precision | 94.4% | 95.8% |
| Field recall | 30.4% | 82.1% |
| Field F1 | 45.9% | 88.5% |
| Document classification | 11 / 13 | 11 / 13 |
| Medication name and dosage matches | 11 / 13 | 11 / 13 |
| Values absent from the input transcript | 0 / 18 | 0 / 48 |
| Transcript character error rate | 14.9% | 14.9% |
| Transcript word error rate | 19.4% | 19.4% |
| Median processing time | 1.19 ms | 2.66 ms |
| Provider calls and provider cost | 0 | 0 |

On one watermarked image in the live staging environment, OCR.Space produced 167 characters in one request. The first Gemini request timed out. The pipeline retained six fields supported by OCR, assigned 72.0 evidence points and recorded the unavailable agreement component. After the Vision prompt was shortened, a final run used one request per provider and produced six fields, full agreement on the compared fields and 97.0 evidence points. The probe establishes observed provider behavior for that fixture. Provider billing charges were unavailable.

## Staging command and changed files

The existing demo database now has the required tables. For another approved isolated SQLite target, `backend/migrate_manual_identity.py` supports read-only preflight. Pass `--apply --confirm-target` with the same canonical path supplied to `--sqlite` to apply just the missing tables. The staging launcher checks the schema before restarting a managed process. The command below passed against the existing demo sandbox. It binds the app to loopback and preserves the existing demo data. Permanent MariaDB remained stopped.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File 'D:\Vritan\scripts\Start-VritanStaging.ps1' -Action Restart -Mode Staging
```

| Area | Files |
| --- | --- |
| Staging, authentication and mail | `backend/main.py`, `backend/routers/auth.py`, `backend/utils/middleware.py`, `backend/services/email_service.py`, `backend/services/doctor_affiliation_service.py`, `backend/repair_staging_branch_accounts.py`, `backend/migrate_manual_identity.py`, `scripts/Start-VritanStaging.ps1`, `scripts/Set-VritanStagingSmtp.ps1` |
| Evidence and OCR | `backend/services/extraction_evidence.py`, `backend/services/ocr_service.py`, `backend/services/gemini_service.py`, `backend/benchmark_document_extraction.py` |
| Patient interface and staging banner | `frontend/src/App.jsx`, `frontend/src/components/StagingEnrollment.jsx`, `frontend/src/components/ExtractionEvidence.jsx`, `frontend/src/components/MedicalRecordCard.jsx`, `frontend/src/api/records.js`, `scripts/staging-source.txt` |
| Tests | `backend/tests/test_extraction_evidence_upgrade.py`, `backend/tests/test_staging_deployment.py`, `backend/tests/test_stakeholder_portals_e2e.py`, `backend/tests/test_diagnostic_workflow.py`, `frontend/tests/stakeholder-pilot.cjs`, `frontend/tests/staging-password-smoke.cjs` |
| Documentation | `docs/staging-deployment.md`, `docs/extraction-confidence-audit.md`, `docs/staging-auth-email-extraction-verification.md` |

The deployment export produced 303 reviewed files with SHA-256 checksums. The source manifest includes the Account and extraction modules used by the current frontend and backend. The build and export stayed local.
