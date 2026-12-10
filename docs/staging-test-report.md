# VRITAN Phase 9 test report

Validation on 30 November 2026 used synthetic data and isolated loopback services. Hosted verification and project-owner acceptance have not been performed.

| Check | Evidence |
| --- | --- |
| Vite staging build | Passed with synthetic public Firebase values and an `.invalid` HTTPS origin. The largest minified JavaScript chunk was approximately 947 KB, or 228 KB gzip. Vite emitted one bundle-size warning. |
| Empty MariaDB and migration repeat | A fresh MariaDB 11.4.14 instance accepted the baseline in 2.75 seconds. A second run passed. The resulting 59 tables include the 57 application tables, migration ledger and provider usage table. Application columns and foreign keys matched the ORM. The session used UTC. |
| Database runtime privileges | The dedicated runtime test user could write application data and received a DDL denial. |
| Backup and restore | The dedicated backup account produced a logical dump. Restoring to a separate schema preserved the synthetic sentinel row. |
| Operating limits | Railway's Free RAM and volume ceilings were reviewed. Hosted Linux RSS, cold starts, volume growth, storage persistence after cloud redeploy, and proxy/caching behavior remain unmeasured. |

## Hosted acceptance still required

| Role | Verify with approved synthetic testers |
| --- | --- |
| Patient | Real Firebase provider exchange using fictional numbers, fresh registration, linked UID, profiles, document classification and private download, consent grant/revocation, appointment booking and cancellation, reports and prescriptions. |
| Doctor | Registration evidence, captured email and verification, branch affiliations, schedules, consent-gated patient access and informational summaries, consultation, finalized prescription and QR, diagnostic orders. |
| Hospital administrator | Organization and branch setup, departments, employee invitations, staff role and doctor affiliation changes, appointment oversight, denial of cross-organization access. |
| Branch administrator | Branch-scoped documents, approved upload/read controls, denial for a sibling branch. |
| Pharmacy | Inventory, QR verification, partial and full dispensing, duplicate submission, concurrent stock updates. |
| Laboratory | Verification, affiliations, diagnostic order and sample handling, report upload, result draft and finalization, corrected versions and restricted access. |
| Super administrator | Approvals, suspensions, reactivations, audit and integrity views, denial of access to private clinical data. |
| Government authority | Stakeholder sign-in and aggregate dashboard, denial of private clinical data. Distinguish sample indicators from measured data. |
| Voice assistant | Patient-only WSS origin and token checks, expiry or suspension, text and appointment assistance, explicit confirmation before booking. |

Record test date, build identifiers, provider settings and result counts with synthetic identifiers only. Before sharing staging, verify database and bucket persistence, tests for invalid and expired sessions, stale consent, cross-branch requests, QR replay, concurrent booking and dispensing, plus a backup and isolated restore on the chosen provider. Retain evidence for any skipped flow.
