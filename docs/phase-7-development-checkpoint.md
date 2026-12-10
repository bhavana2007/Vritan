# Phase 7 development checkpoint

VRITAN uses a React and Vite frontend, a FastAPI backend with SQLAlchemy and PyMySQL, and a loopback MariaDB 11.4 LTS database. Authentication separates the Super Admin account store from stakeholder identities. Existing patient consent and private document checks remain in the application services. The database runtime account uses schema-scoped DML and approved migrations use a separate account.

Phase 7 verified production-mode read-only startup and applied four reviewed migrations in order. The migration inventory lives under `database/migrations/`. The verified baseline has 59 application tables and retains all 111,486 original records. The Phase 7.3 checks passed with 203 backend tests, 8 skips, 20 tests in the isolated MariaDB and Chrome run, a frontend production build and scoped ESLint.

The known Windows MariaDB access violation remains unresolved. The portable encrypted backup was tested with synthetic data. Historical orphan and document remediation, additional schema changes, hosted Firebase, and HTTPS/WSS production verification remain separate work.

Keep local secrets, database files, original uploads, recovery artifacts and private operator reports in the restricted environment. The public development checkpoint contains application sources, migration sources, synthetic tests and this sanitized baseline.
