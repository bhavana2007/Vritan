# VRITAN Healthcare Platform

VRITAN is a multi-stakeholder healthcare coordination and patient health record (PHR) platform connecting **Patients**, **Doctors**, **Hospital Networks & Branches**, **Pharmacies**, **Laboratories**, **Government Health Authorities**, and **Super Admin Governance**.

---

## Key Features Implemented

### Identity, Authentication & Access Control
- **Unified Multi-Role Identity & Workspace Switching**: Single-account sign-in (`account_identities`, `account_credentials`, `account_roles`, `/account`) enabling linked credentials across stakeholder roles, workspace switching (`/account/switch`), and branch administrator invitation claiming.
- **Google Registration, Account Linking & Security**: Firebase phone OTP for patients, Google sign-in and account linking across stakeholder portals and Super Admin **Settings → Account & Security** (with password reauthentication for unlinking), plus password setup/reset flows and browser password-manager compatibility.
- **Role-Based & Consent-Gated Access**: Strict RBAC across portals and WebSockets (`enforce_governance_access`), governance session revocation on suspension/revocation, and patient-mediated consent grants (`access_requests`).

### Stakeholder Onboarding, Governance & Notifications
- **Stakeholder Registration & Verification**: Registration wizards and resumable pending OTP states across doctors, hospitals, branches, pharmacies, laboratories, and government authorities, including synchronized self-service email correction (`/correct-verification-email`).
- **Hospital Portal & Branch Admin Access**: Multi-branch organization management, branch creation two-stage OTP verification, branch-private documents, and doctor affiliation invitations.
- **Super Admin Queue & Evidence Review**: Filterable registration directory with IST submission/update timestamps, submitted profile details, private supporting document inspection, timeline audit projections, and state transitions (`START_REVIEW`, `APPROVE`, `REJECT`, `REQUEST_RESUBMISSION`, `SUSPEND`, `REACTIVATE`, `REVOKE`).
- **SMTP Delivery Policies & Diagnostics**: Configurable delivery modes (`Individual allowlist`, `Allowlist and approved domains`, `Time-limited registration pilot`, `Production delivery`), domain authorization with inactive-mode warnings and confirmed mode-switch shortcuts, recipient allowlist management, global daily/monthly & per-recipient UTC quotas, and dry-run policy validation (`/admin/governance/email-policy/validate`).
- **Automated Decision Notifications & Outbox**: Durable transaction-safe notification outbox (`stakeholder_notices`, `stakeholder_mail_attempts`) covering submission, email verification, review start, approval, rejection, resubmission requested/received, suspension, reinstatement, and revocation—paired with branded responsive HTML & plain-text templates (IST timestamps, structured applicant-facing reasons, never exposing internal reviewer notes or secrets), automatic retry backoff, idempotency, template previews, policy-aware manual resends, and role-scoped in-app notifications.

### Clinical Workflows, Medicines, Locations & AI/Voice
- **Affordable Medicine Alternatives & Safety**: Normalized medicine catalog, price observations, therapeutic-equivalent alternatives, allergy/contraindication safety validation, and substitution audits.
- **Doctor & Hospital Locations**: Verified clinic and branch coordinates, geocoding validation, location-change notifications, and Google Maps navigation links.
- **AI / OCR Extraction & Reanalysis**: Prescription/report OCR + Gemini structured extraction with versioned extraction history (`medical_record_extraction_versions`), confidence/evidence tracking, and manual/versioned reanalysis.
- **VRITAN Voice Assistant**: Wake-word (`"Hello Vritan"` / `"Hey Vritan"`) state machine (`WAKE_LISTENING` → `LISTENING` → `THINKING` → `SPEAKING`), subprotocol JWT WebSocket auth (`vritan.voice`), consent/appointment discovery tools, and privacy-preserving client-side speech transcription (no raw audio stored).

---

## Repository Structure

- `backend/` — FastAPI API, SQLAlchemy models, routers, services (`stakeholder_notices.py`, `notice_templates.py`, `email_service.py`, `governance.py`, `identity.py`, `medicine_alternatives.py`, `location_service.py`), additive staging migrations (`backend/migrations/`), and `pytest` regression suites (`backend/tests/`).
- `frontend/` — React + Vite + TailwindCSS web application (`src/pages/`, `src/components/`, `src/pages/admin/`) and browser Playwright checks (`frontend/tests/`).
- `database/` — Versioned SQL migrations (`database/migrations/`), preflight checks (`database/preflight/`), and local backup/integrity verification tools (`database/tools/`).
- `docs/` — Architecture, governance, staging deployment, migration, security checklist, and acceptance test documentation.
- `scripts/` — Isolated staging startup, SMTP configuration, and operator helper scripts (`Start-VritanStaging.ps1`, etc.).

---

## Local & Isolated Staging Setup

1. **Backend**:
   ```powershell
   cd backend
   python -m venv venv
   .\venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   copy .env.example .env
   python main.py
   ```
2. **Frontend**:
   ```powershell
   cd frontend
   npm install
   copy .env.example .env
   npm run dev
   ```
3. **Isolated Staging Runner** (keeps any permanent database service stopped and runs against an isolated SQLite sandbox):
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Start-VritanStaging.ps1 -Action Start
   ```

See [docs/staging-deployment.md](docs/staging-deployment.md), [docs/staging-database-migrations.md](docs/staging-database-migrations.md), and [docs/governance-development.md](docs/governance-development.md) for detailed configuration and operational workflows.

---

## Remaining Limitations & Open Operational Items

- **Local Service Isolation**: Permanent Windows `VritanMariaDB` service history (Windows service stop / I/O fault audit documented in `docs/governance-development.md`) remains intentionally stopped in local development while isolated SQLite staging is active.
- **Email Inbox Receipt Confirmation**: SMTP provider acceptance (`250 OK`) is tracked automatically; external mailbox delivery/bounce webhooks are not integrated yet, so `inbox_confirmed_at` remains unrecorded unless independently confirmed.
- **Hosted Infrastructure Acceptance**: Full production cloud deployment checks (multi-worker S3 storage, TLS/WSS proxy headers, and remote backup key escrow verification) remain open pre-release items tracked in `docs/staging-test-report.md` and `docs/staging-security-checklist.md`.
- **Legacy Hospital Document Previews**: Historical hospital document URL formats outside private upload storage remain excluded from interactive admin downloads pending data-owner remediation.

---

## Security Practices

- Never commit `.env` files, Firebase service account keys (`serviceAccountKey.json`, `backend/secrets/`), SMTP passwords, API tokens, `.db`/`.sqlite` databases, logs, or patient/applicant documents.
- Environment templates (`backend/.env.example`, `backend/.env.staging.example`, `frontend/.env.example`, `frontend/.env.staging.example`) contain keys only with empty values.
- Helper & diagnostic test scripts (`backend/test_dashboard_api.py`, `backend/test_ws_agent.py`) require environment-injected tokens (`VRITAN_DEV_TEST_TOKEN`) and never hardcode live JWTs.
