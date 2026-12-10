# Phase 8 governance development

The local Phase 7 checkpoint is `codex/phase-7-checkpoint` at `d3116eb`. Its tree omits runtime files, recovery artifacts, private operator reports, original uploads and two previously tracked SQLite test files. The earlier Git history and active checkout were preserved.

## Existing implementation audit

| Feature | Phase 7 baseline classification |
| --- | --- |
| Super Admin sign-in and profile | Implemented. Separate administrator store, password validation, signed JWTs, and a current-account check. Security-sensitive. |
| Dashboard overview | Mock-data dependent. Single totals and charts used hardcoded values. |
| Doctor, hospital, branch, pharmacy and laboratory verification | Partial. Working onboarding and approval paths had overlapping APIs and incomplete transition rules, reason capture and decision history. Security-sensitive. |
| Directories, organizations and branches | Partial. Operational organization and branch pages already existed. The Super Admin shell lacked a common paginated directory with filtered status and affiliation data. |
| Branch-private documents | Implemented in Phase 7.3. Explicit branch-admin membership, private downloads, actor attribution and soft deletion. |
| Account lifecycle | Missing a central suspension control. Existing model flags and audit events required consistent interpretation across API and WebSocket entry points. Security-sensitive. |
| Audit review | Partial. Existing services write audit rows, including consent and branch-document events. The legacy admin audit view lacked safe field projection and paginated governance filters. |
| Health, data integrity and backups | HTTP liveness and database readiness implemented. The admin panels used placeholder information. File, relationship and backup checks belong in an operator-generated snapshot outside the dashboard request. |
| Administrative settings | Partial or mock-data dependent. Settings require specific server permissions and an explicit write contract before offering editable controls. |
| Schema and integrity | Requires owner decisions before further migrations. Existing orphan references and document findings remain evidence for remediation, and neither unmatched medical relationship can be reconstructed from an assumed mapping. |

## Authorization

| Role | Governance permissions |
| --- | --- |
| Active Super Admin | Read governance aggregates, verification queues, scoped operational account information, projected audit events, and integrity snapshots. Perform supported verification and suspension decisions with a reason. The last administrator must remain active. |
| Inactive Super Admin | No Super Admin routes. The active-account guard applies even when a signed token has yet to expire. |
| Hospital administrator | Existing organization permissions. The role grants neither global governance access nor automatic access to branch-private documents. |
| Branch administrator | Existing branch membership and approval checks. Branch-private documents are scoped to the actor’s assigned branch. |
| Doctor, laboratory technician and pharmacist | Existing role, assignment, organization and consent gates for operational work. |
| Patient | Existing rights for their own profiles and document controls. Medical-record authorization remains separate from governance. |
| Government authority | Existing government portal authorization applies. Expanded analytics require a separate scope and privacy review. |
| Anonymous or invalid token | Public entry points only. No governance data or operations. |

Super Admin governance grants access to verification evidence required for the review workflow. Patient medical records continue to require the existing medical access policy. There is no emergency override.

## API and page inventory

| Super Admin view | Authorized API |
| --- | --- |
| Overview | `GET /admin/governance/dashboard`. Current aggregate counts, verification totals, recent projected events, and pharmacy and diagnostic workflow summaries. The page refreshes every 30 seconds while visible. |
| Verification | `GET /admin/governance/verification`. Filter by stakeholder type, review status or identifier. `POST /admin/organizations/{type}/{id}/action` records an allowed transition and reason. |
| Evidence | `GET /admin/verification-document/{type}/{id}`. Doctor and laboratory evidence is served from the private verification directory and audited. Historical hospital references are excluded from interactive retrieval. |
| Stakeholders | `GET /admin/governance/accounts`. Role, account status, verification, and direct organization or branch membership filters. `POST /admin/governance/accounts/{user_or_admin}/{id}/status` changes a governance hold. |
| Organizations and branches | Uses the verification listing, with a parent organization filter and parent identity for branch rows. Operational organization staff controls remain in their existing scoped pages. |
| Audit log | `GET /admin/governance/audit`. Filters by category, outcome, resource, record ID or time. The legacy audit endpoint uses the same safe projection. |
| System health | `GET /admin/governance/health` plus the existing public liveness and readiness endpoints. The restricted view depends on a current database-backed Super Admin identity. |
| Data integrity | `GET /admin/governance/integrity`. Reads the operator-generated aggregate report. |
| Settings | Shows the authenticated account and role. There is no settings mutation endpoint. |

The account decision and audit event use one transaction. Administrator suspension locks the administrator rows before checking the active count. Both user and administrator sessions issued before the most recent account decision stay invalid after reactivation. Existing voice connections recheck user status before accepting another message. The directory exposes direct memberships and preserves the current roles. Role changes remain subject to their existing authorization paths.

Verification changes require a recognized reason. The reviewer can request corrected evidence and record its receipt when restarting review. A new self-service resubmission channel and interactive evidence previews for hospitals, branches and pharmacies remain follow-up work. Existing onboarding notification delivery remains separate from the completed decision. The audit projection excludes raw actions, IP addresses, opaque record identifiers, credentials and authentication material. The console has no audit editing or deletion endpoints. Database-level audit permissions and historical attribution require separate review.

A doctor invitation binds the new clinician account to the invited scope and sends it to the Super Admin queue. The invitation does not approve the clinician or change an existing account's role. An organization name or identifier supplied during independent registration does not create organization or branch membership.

## Offline integrity reporting

Run the following using the local database operator account. The report contains aggregate counts, schema footprints and backup verification status. The script opens a read-only MariaDB transaction, examines local document signatures without altering files, and checks the newest encrypted backup’s SHA-256 manifest. It never contacts remote document storage. The API reads the finished report without performing document, database relationship, or backup scans.

```powershell
Set-Location -LiteralPath D:\Vritan
.\backend\venv\Scripts\python.exe .\database\tools\build-governance-report.py --publish
```

In an isolated development backend, set `VRITAN_GOVERNANCE_REPORT_FILE` to the absolute path of the resulting `governance-integrity.json` in the restricted operator directory. Treat `measured_at` as the snapshot timestamp. Migration footprints report whether the expected schema objects are present. The separate reviewed migration ledger is the source for executed filenames and hashes. A verified ciphertext checksum and a recorded restore test are distinct backup states.

The snapshot keeps the two unmatched medical-record references separate from the orphan total on existing foreign keys. Keep all affected rows and files available for owner review. A future migration must identify the correct parents, verify them against a fresh restore, and obtain approval before permanent DDL.

The last verified permanent baseline contained **87 foreign-key violations**, **six unresolved hospital documents** and **one invalid medical PDF signature**, plus one unmatched laboratory reference and one unmatched technician reference in `medical_records`. The dedicated database service was stopped with exit code `1067` on November 26. A fresh permanent snapshot was unavailable. The latest local encrypted backup matched its manifest and had a successful restore entry for that artifact.

## Compatibility and outstanding infrastructure

Phase 8 uses existing tables and requires no new permanent migration. The [Phase 7.3 schema review](phase-7.3-local-validation.md#schema-drift-decisions) classifies the remaining column, index and foreign-key differences, including the disposable forward and rollback results. The two existing role enum differences can be addressed by appending `BRANCH_ADMIN` if the invitation and staff-assignment writers require it. Preserve existing enum ordinals and check for rows using the new value before attempting rollback. The laboratory and technician foreign keys still require data-owner evidence for the missing relationships.

A disposable MariaDB 11.4.14 instance exited with an access violation while cleaning up an internal Aria temporary table after the preflight's grouped metadata query. The read-only preflight now checks for a single-column unique index without that grouped metadata join. Windows separately reported `0xc0000005` and `0xc0000006` in `ntdll.dll` on November 26. The permanent service failure needs event and dump correlation before an engine or service change.

Keep the invalid medical PDF and unresolved hospital documents for owner review. The synthetic QR benchmark supported a test-only local fallback. The production prescription token and dispensing policies remain unchanged. Portable backup key escrow and off-machine copies with real data, hosted Firebase acceptance, and HTTPS/WSS and proxy privacy checks remain open. Keep crash dumps, credentials, healthcare records, and recovery keys in approved restricted storage.

The read-only scan found 87 orphan references on existing foreign keys, one invalid PDF signature and six unresolved hospital-document references. The verified disposable restore showed that the two unmatched proposed relationships affect a single medical-record row. No explicit diagnostic order links that row to a reliable replacement. All four approved migration footprints were present in the restore.

On November 26, 2026, Windows recorded faults in the dedicated MariaDB binary at 10:53:33 IST (`0xc0000005`) and 12:19:15 IST (`0xc0000006`). The service showed exit 1067 and no listener on 3316. The later exception indicates an in-page I/O failure. No matching storage event or crash dump was found in the checks, and direct access to the MariaDB error log was denied. The underlying fault remains unresolved. The latest encrypted backup passed its offline checksum and matched a restore attestation. [Microsoft NTSTATUS definitions](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-erref/596a1078-e883-4972-9bbc-49e60bebca55)

## Verification

The current backend suite passed 215 tests with nine skips and no failures. It includes a doctor invitation regression that checks that existing roles stay intact and the invited clinician cannot sign in before review. The isolated runs passed seven pharmacy, nine diagnostics with authenticated Chrome, four branch-document, and ten governance tests. The governance concurrency case ran against MariaDB and verified that two simultaneous suspension requests left one Super Admin active. The frontend production build and scoped ESLint passed.

The first full backend run failed a voice fixture that supplied a mock token to the new per-message guard. Retesting with a real synthetic signed session passed. Chrome first caught accessible names that included decorative navigation icons, then an ambiguous role filter label. The corrected pilot exercised authenticated governance views, seven password-based role sign-ins, a synthetic patient session, verification history, private files, dispensing replay protection, WebSocket authentication and consent revocation. One earlier governance fixture omitted the required synthetic pharmacy licence. The subsequent run passed after the fixture supplied it.

One additional full-suite skip requires the isolated MariaDB governance concurrency fixture. The prior eight skips cover opt-in MariaDB branch and workflow scenarios, authenticated Chrome and an existing organization fixture. The isolated runs covered the opt-in concurrency and Chrome scenarios. No tests were deselected from the full suite.

## Phase 9 government analytics roadmap

1. Agree on approved questions, geography, cadence, and minimum cohort size with the data owner. Publish only purpose-limited aggregate responses.
2. Define audited metric specifications and a synthetic reference dataset. Reconcile counts across hospital, pharmacy and laboratory workflows before rollout.
3. Enforce jurisdiction and organization scope on the backend. Use small-cell suppression, safe filtering, and query limits to reduce re-identification through repeated queries.
4. Pilot restricted aggregate exports and review authorization, data provenance, retention, and incident response before considering deployment.
