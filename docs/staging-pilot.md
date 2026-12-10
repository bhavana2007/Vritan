# VRITAN staging pilot

Production approval remains on hold. The repository has a local synthetic pilot. An authorized hosted staging service, database, and identity project were unavailable in this session.

## Hosted staging setup

1. Use a dedicated staging database, an empty persistent upload volume, a staging Firebase project and test phone numbers, and non-production email credentials. Configure the public frontend and API under staging HTTPS origins. Restrict pilot access to invited reviewers.
2. Set `APP_ENV=production`, a unique `MEDILOCKER_JWT_SECRET`, the staging `DATABASE_URL`, and the exact `FRONTEND_URL` in the API service secret store or environment. Build the frontend with `VITE_API_URL` pointed at the staging API and the staging Firebase web settings. Provision a staging administrator with a bcrypt-hashed, randomly generated password through the approved operator workflow.
3. Provision the baseline on the empty staging database using an approved schema definition. Run [the read-only preflight](../database/preflight/production_schema.sql) against staging and apply the pharmacy, diagnostic workflow, and structured-results migrations in that order. Set the runtime database account's grants for application serving and keep schema changes in a separate deployment step.
4. Serve uploaded files through the authenticated API. Keep the upload volume separate from static assets. Do not publish a browser-accessible mount for the upload directory.
5. Configure CORS for the exact staging frontend origin and restrict the database to the API network. Keep API secrets in the host secret store and expose only Firebase web configuration to the frontend build. Verify that the reverse proxy forwards WSS upgrade and subprotocol headers without logging the credential. Disable CDN caching for private files and QR verification responses and deny the legacy upload prefix at the edge.

## Hosted acceptance

| Workflow | Required evidence |
| --- | --- |
| Patient | Sign in with staging Firebase phone verification, register a synthetic profile, upload a valid synthetic PDF, and confirm private download and rejection of an invalid document type. |
| Doctor and consent | Approve a pending doctor through the administrator portal, book and start a consultation, request and approve consent, and verify access changes after expiry and revocation. |
| Pharmacy | Finalize a synthetic prescription, scan the QR, verify role checks and expiry, dispense against inventory, and replay the same request. |
| Laboratory | Approve a pending lab account, accept an affiliation and order, collect a sample, upload the report, finalize structured results, and preserve the original through a correction. |
| Organization and branch | Sign in as both roles, inspect appointments and affiliations, and confirm a branch administrator receives a denial for a sibling branch. |
| Super-admin and government | Verify approval actions and audit access. Confirm government sessions cannot retrieve private documents. Regional surveillance values on the government page are examples. |
| Proxy | Check HTTPS and WSS on the staged domains. Confirm valid voice connections echo only the protocol name, invalid sessions are rejected, and private document responses remain `private, no-store`. Verify denial for a synthetic legacy upload URL. |
| Logs | Use synthetic QR and WebSocket credentials to verify that proxy, CDN, access, error, and tracing logs omit QR codes and authorization, WebSocket subprotocol credentials, reset tokens, and document contents. Preserve historical logs. |

For repeatable local coverage, `backend/tests/test_diagnostic_workflow.py` runs the Chrome scripts against a guarded, migrated MariaDB fixture. The local fixture uses synthetic users and randomly generated passwords. The patient starts from a locally issued test session because the hosted Firebase project is a separate dependency. The browser scripts require a loopback origin and do not connect to public services. Test Firebase provider verification, messaging, and proxy behavior again on the hosted deployment.

To reproduce the local pilot, use an empty `vritan_phase4_test_*` database on an isolated MariaDB service bound to `127.0.0.1` on a port of 20000 or higher. The disposable data directory must be under a parent named `vritan-phase4-maria-*`. Supply its URL and actual data directory through `VRITAN_ISOLATED_DIAGNOSTICS_URL` and `VRITAN_ISOLATED_DIAGNOSTICS_DATADIR`. Set `VRITAN_DIAGNOSTICS_BROWSER_ROOT` to the frontend directory and provide Chrome and Playwright via `CHROME_EXECUTABLE` and `PLAYWRIGHT_MODULE`. With the backend and frontend test dependencies available, run `python -m pytest tests/test_diagnostic_workflow.py` from the backend directory with `APP_ENV=test`. Use an isolated checkout and synthetic credentials.

## Before production approval

- Record the host, domains, Firebase project, staging database identity, and who approved their use. Verify the [database and security approval plan](database-recovery-and-release.md) before configuring any production target.
- Have the deployment owner run the [preflight](../database/preflight/production_schema.sql) with the production read-only account and compare the findings with the [migration review](../database/migrations/README.md).
- Agree on the credential invalidation window. Invalidate previously exposed SMTP credentials and any affected application signing keys through the credential owner. After a signing-key cutover, restart API workers and close existing WebSocket sessions, verify old tokens are rejected, and verify fresh sign-in per role. Handle affected Firebase sessions with the identity project owner.
- Verify the production proxy redaction and caching controls against synthetic activity before release. Review access to historical logs with the deployment owner.
- Recover XAMPP only after obtaining a verified backup and reproducing recovery on a disposable copy. Review the system grant tables and InnoDB consistency together. Identify the original `medilocker` data from table and record evidence before changing the application port.
