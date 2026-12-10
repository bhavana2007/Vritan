# Nationwide synthetic healthcare in VRITAN

The dataset `india-demo` was loaded on 2 December 2026 into the existing isolated SQLite sandbox at `E:\Vritan-Manual-Test-20261126-214845`. The generator added a separate synthetic namespace and used seven shared, watermarked document templates. It left existing account credentials and records in place. The permanent Windows service `VritanMariaDB` was stopped before and after the write.

## Counts and geography

| Entity | Disposable small | Existing isolated demo |
| --- | ---: | ---: |
| Cities | 5 | 15 |
| Primary patient profiles | 100 | 1,500 |
| Family profiles | 30 | 500 |
| Hospitals and other healthcare organizations | 10 | 45 |
| Branches | 15 | 75 |
| Doctors | 30 | 300 |
| Pharmacies | 10 | 90 |
| Laboratories | 10 | 60 |
| Medical records, including diagnostic reports | 200 | 6,000 |
| Appointments | 150 | 4,500 |
| Digital prescriptions | 65 | 2,000 |
| Diagnostic orders | 50 | 1,500 |
| Laboratory reports | 35 | 1,000 |
| Pharmacy orders | 50 | 1,500 |
| Consent requests | 135 | 2,000 |
| Available future appointment slots at load | 500 | 15,000 |
| Patient notifications | 165 | 5,000 |
| Audit events added | 222 | 6,387 |

The small profile covers Bhimavaram, Vijayawada, Hyderabad, Bengaluru and Mumbai. The demo also covers Visakhapatnam, Tirupati, Warangal, Chennai, Kochi, Pune, New Delhi, Kolkata, Ahmedabad and Bhubaneswar. Each demo city has 100 primary patients, 3 health organizations, 5 branches, 20 doctors, 6 pharmacies, 4 laboratories, 400 medical records, 300 appointments, 100 diagnostic orders, 100 pharmacy orders and 1,000 available future slots. Dividing the remaining targets across 15 cities gives 33–34 family members, 133–134 prescriptions and consent requests, 66–67 lab reports and 333–334 notifications per city.

The demo pharmacy queue contains 420 dispensed, 435 partially dispensed and 645 verified orders awaiting dispensing, including orders for a test-only medicine with no usable stock. Verified is the status of a claimed digital order. The dataset includes expired and empty inventory batches.

## Data ownership and workflow coverage

- `backend/synthetic_seed.py` plans and validates explicit targets. It loads one dataset in a database transaction and uses a uniquely identified audit event as its commit marker. Repeating an applied dataset ID and the same profile and seed is a no-op. An ID paired with changed settings fails. The small and demo IDs are separate.
- `backend/services/synthetic_ecosystem.py` creates synthetic stakeholders, household profiles, scoped staff memberships, visiting affiliations, schedules and consultation snapshots. It calls the normal prescription finalization, QR issuance, pharmacy claim and dispensing, and structured lab result operations so those events use normal application audit logic.
- `backend/services/synthetic_seed_files.py` creates seven provider-free PDF templates. The fixtures include English, Hindi, Telugu and Tamil, a handwriting-font sample and an image-only scanned PDF. Each carries a visible `SYNTHETIC DEMO DOCUMENT` label. Bulk extraction fields are deterministic fixtures. The PDF templates are generic and may be shared by multiple patient records. They omit exact encounter identity and are suitable only for software testing.
- Patient and family profiles have synthetic names and `example.test` addresses. Bulk profiles have no phone, password or Firebase identity. Household members share the appropriate primary account. Application login fixtures use independent random passwords. Cryptographic tokens and passwords come from the operating system, so the random seed controls scenario generation and stable identifiers rather than secrets or database-local IDs. Dates are anchored to the run in Asia/Kolkata.
- The generator connects to the named database, checks the file or MariaDB runtime identity, checks schema and space, and never updates a pre-existing account. SQLite enforces foreign keys for new writes. MariaDB requires an approved loopback server, a dedicated schema and InnoDB. Only `--new-sqlite` creates schema in a new disposable directory. Document and encrypted credential files are published without overwriting and can be reused after a rolled-back write.

## Run and validate

Open PowerShell in `D:\Vritan\backend`. Use a new directory for every disposable setup. A report contains counts, elapsed time, database size, document hashes and the private manifest path. Keep the manifest private.

```powershell
$python = 'D:\Vritan\backend\venv\Scripts\python.exe'
& $python synthetic_seed.py plan --profile small
& $python synthetic_seed.py plan --profile demo

$small = 'D:\Vritan\.codex-runtime\Vritan-Manual-Test-Nationwide-Recheck'
& $python synthetic_seed.py apply --profile small --new-sqlite $small --confirm-target $small
$smallDb = Join-Path $small 'test_vritan.db'
& $python synthetic_seed.py preflight --profile small --sqlite $smallDb
& $python synthetic_seed.py apply --profile small --sqlite $smallDb --confirm-target $smallDb

$demo = 'E:\Vritan-Manual-Test-20261126-214845\test_vritan.db'
& $python synthetic_seed.py preflight --profile demo --sqlite $demo
Get-Service VritanMariaDB
```

For a fresh demo load after preflight and successful disposable validation, run `synthetic_seed.py apply --profile demo --sqlite $demo --confirm-target $demo`. The existing sandbox already has that dataset. Use `plan --profile stress --stress-multiplier 2` to estimate the stress profile. Applying stress requires separate owner approval and `--approve-stress`.

For disposable MariaDB validation, provide an explicit non-default loopback port, the `vritan_synthetic_*` schema URL in private environment variable `VRITAN_SYNTHETIC_MARIA_URL`, and the canonical `vritan-synthetic-maria-*` server data directory via `--maria-datadir`. Prepare the schema before preflight. The generator verifies the server's reported data directory and schema and will refuse the permanent instance. Run checks in a new schema and keep the disposable uploads local.

## Start the isolated portals and open credentials

Use Windows PowerShell to start the database-preserving path. If the sandbox already has a launcher-managed pair on the chosen ports, use `-Action Restart` to load the present code and configuration. Offline mode uses the isolated local phone-auth fixture with no real SMS.

```powershell
$launcher = 'D:\Vritan\scripts\Start-VritanPatientTest.ps1'
powershell.exe -NoProfile -File $launcher -Action Start -Mode Offline -PreserveDatabaseOnStartup
powershell.exe -NoProfile -File 'D:\Vritan\scripts\Show-VritanSyntheticCredentials.ps1'
```

The viewer opens the manifest using Windows DPAPI under the Windows identity that applied the seed. It displays seven passwords in a local window. The manifest never includes the patient code, Firebase credentials or reusable session tokens.

| Interactive role | Portal path on `http://127.0.0.1:5173` |
| --- | --- |
| Patient | `/login/patient` and `/dashboard` |
| Doctor | `/doctor` |
| Hospital representative | `/hospital/dashboard` with an organization workspace |
| Branch administrator | `/hospital/dashboard` with a branch workspace |
| Pharmacist | `/pharmacy/dashboard` |
| Laboratory technician | `/lab/dashboard` |
| Government authority | `/government/dashboard` |
| Super administrator | `/admin/login` then `/admin` |

Laboratory approval is managed by governance. The interactive lab portal uses `lab_tech`. The app has staff assignment models for nursing and reception but no dedicated standalone portal for those roles. For the patient account, use the approved fictional Firebase fixture already linked to the isolated sandbox or register an unused reserved number in local Offline mode. The Firebase configuration and reserved-number policy are documented in [Patient phone sign-in](patient-phone-auth-testing.md).

## Connected demonstration scenarios

1. Register a local fictional patient and complete the profile. Add a family profile and confirm the active profile changes the displayed timeline.
2. As that patient, ask the voice assistant for a Bhimavaram cardiologist. Pick an eligible synthetic clinician and a future slot. Check duplication prevention before accepting a second booking.
3. Use a same-day consultation for the chosen clinician and patient. Open the patient history after approval of the scoped consent request. A second clinician should receive a denial.
4. Finalize a synthetic digital prescription from the consultation. Confirm the patient receives an in-app notification and the application renders a verifiable QR code.
5. Claim that QR in the verified pharmacy portal. Dispense partially, then complete the balance. Retry the same confirmation and compare receipt and stock. Use the expired and unavailable stock examples to verify denial.
6. From the consultation, place a diagnostic order with an affiliated laboratory. Confirm the foreign laboratory and branch cannot see it.
7. Record sample collection, attach the matching synthetic PDF and finalize the structured result. Open the corrected version and check the original version remains available to authorized readers.
8. Switch back to the patient portal. Check the result notification, timeline and private PDF retrieval. Verify a second patient cannot retrieve the document.
9. Revoke the doctor's consent and retry history and private document access. Repeat with an expired grant and an expired session.
10. Open the government portal, review geographic facility counts and national status breakdowns, and check suppression of small patient cohorts. Use the governance portal to review a pending doctor, organization, laboratory or pharmacy. Verify that super administrator status alone grants no access to patient medical files.

Existing bulk consultations are historical snapshots linked to clinical data. New interactive patients have a fresh timeline and can build out the full journey. Keep QR codes, live proofs and passwords out of screenshots or test reports.

## Staging and remaining implementation gaps

SQLite passed integrity and foreign-key checks after the demo load. The demo grew from 1,073,152 bytes to 23,109,632 bytes and took 121.04 seconds. The fresh verified small run finished in 15.38 seconds and produced a 1,683,456-byte database. Read-only checks reconciled all 17 demo counts. The demo rerun found one application marker and made no new inserts. Seven fixture PDFs were rendered and visually checked. Their SHA-256 digests matched the installed copies. The seven protected login entries were verified against the stored password hashes.

The small seed also passed against disposable MariaDB 11.4.14. Separate MariaDB tests passed for concurrent booking, prescription issuance, dispensing and diagnostic updates. Headless Chrome passed the stakeholder and diagnostic walkthroughs and the offline patient registration and returning sign-in flow. The frontend production build passed. Lint reported 102 errors in existing files.

The maintained backend run reported 302 passed and 9 skipped. The nine skipped cases passed in targeted runs with the required MariaDB or hospital-directory fixtures. These companion runs reported 8 diagnostic passes, 8 pharmacy and booking passes, 4 branch document passes, and 11 governance and organization passes, including overlap with the backend run.

- Use the approved staging setup in [Staging deployment](staging-deployment.md) and [Staging database migrations](staging-database-migrations.md) to prepare the dedicated hosted schema and storage. Importing these local PDF-backed fixtures into hosted staging requires preparing private objects under the existing storage key rules. The local generator does not deploy or transfer files. Keep expired QR and slot dates in mind when preparing a fresh staging dataset.
- MariaDB schemas with `medical_records.record_type` limited to 20 characters need the explicit `2026_12_ordered_diagnostic_record_type.sql` migration before the ordered-diagnostic workflow. Apply it only to an approved target. SQLite accepts the existing declared width and required no schema changes to load the demo.
- Current government analytics covers national counts, city/state facility distribution, specialization and controlled condition counts, plus national statuses. District reporting, geographic filtering and time-series appointment and diagnostic reports need further application work. Regional activity and clinical breakdowns apply a minimum of ten distinct patients. Avoid treating aggregate totals as complete protection against all statistical inference.
- The lab schema supports orders, samples, and versioned reports. It does not offer a managed diagnostic test pricing catalog. Pharmacy order data includes verified, partially dispensed and dispensed examples. Historical rescheduled appointments are snapshots of the supported state.
- Bulk OCR and live speech, Gemini, OCR.Space, Firebase enrollment and hosted staging were outside this provider-free run. Real Firebase interaction requires the owner's existing approved fixture and private confirmation. Use the established digest allowlist and budget controls before authorizing any live synthetic document test.

## Files changed

| Area | Files |
| --- | --- |
| Generator | `backend/synthetic_seed.py`, `backend/services/synthetic_ecosystem.py`, `backend/services/synthetic_seed_plan.py`, `backend/services/synthetic_seed_files.py` |
| Startup and credentials | `backend/main.py`, `scripts/Start-VritanPatientTest.ps1`, `scripts/Show-VritanSyntheticCredentials.ps1` |
| Analytics privacy | `backend/routers/api/v1/government.py`, `frontend/src/pages/GovernmentDashboard.jsx` |
| MariaDB record type | `backend/models.py`, `database/migrations/2026_12_ordered_diagnostic_record_type.sql` |
| Backend tests | `backend/tests/test_nationwide_synthetic_seed.py`, `backend/tests/test_full_featured_staging.py`, `backend/tests/test_diagnostic_workflow.py`, `backend/tests/test_org_doctors.py` |
| Browser tests | `frontend/tests/patient-phone-auth.cjs`, `frontend/tests/stakeholder-pilot.cjs` |
| Runbook | `docs/nationwide-synthetic-healthcare.md` |
