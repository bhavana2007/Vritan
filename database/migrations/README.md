# VRITAN production migration preflight

Production approval is pending. This review used repository definitions and isolated test databases. No verified production connection was available for schema inspection. Use [production_schema.sql](../preflight/production_schema.sql) to collect read-only evidence. Execute the baseline aggregate queries after confirming the referenced tables and columns exist.

## Read-only checks on the deployment target

1. With the deployment owner's authorization, connect using a read-only account. Confirm the intended database and server with `SELECT DATABASE(), VERSION(), @@port`. Compare the result with the approved target inventory. Keep credentials and connection strings out of logs.
2. Inspect `information_schema.TABLES`, `COLUMNS`, `STATISTICS`, `KEY_COLUMN_USAGE`, and `REFERENTIAL_CONSTRAINTS` for the tables below. Compare existing definitions using `SHOW CREATE TABLE`. Every FK parent must be InnoDB, the referenced column must be indexed, and integer types and signedness must match the migration's signed `INT` columns. Check the installed MariaDB or MySQL version's handling of JSON and CHECK constraints.
3. Check for every destination table name below. If one already exists, compare its full definition with the migration before permitting a retry. `CREATE TABLE IF NOT EXISTS` can hide an incompatible pre-existing table. MariaDB DDL commits implicitly. Preserve data if a run stops partway through.
4. Confirm that the baseline schema satisfies the production startup model check. Inventory any missing columns previously added at startup and review separate migrations for those differences.

| Migration | Destination tables | Required existing FK columns |
| --- | --- | --- |
| Pharmacy fulfillment | `pharmacy_prescription_orders`, `pharmacy_inventory_batches`, `pharmacy_dispense_receipts` | `pharmacy_orders.id`, `prescriptions.id`, `pharmacies.id`, `prescription_verifications.id`, `users.id` |
| Diagnostic workflow | `diagnostic_order_assignments` | `lab_orders.id`, `laboratories.id`, `doctors.user_id`, `organizations.id`, `branches.id`, `medical_records.id` |
| Diagnostic results and affiliations | `diagnostic_result_versions`, `branch_laboratory_affiliations` | `diagnostic_order_assignments.order_id`, `medical_records.id`, `branches.id`, `laboratories.id`, `users.id` |
| Branch document audit columns | Five columns on `branch_documents` | Existing InnoDB `branch_documents` and indexed, signed `users.id` |

The Phase 5 migration follows the diagnostic workflow migration. Existing lab orders and uploaded reports need no backfill. Existing organization-wide lab links continue to make approved laboratories available unless the branch has an explicit affiliation decision for that lab. Verify the intended branches and laboratory approvals before enabling new routing. New branch links require laboratory acceptance.

## Branch document audit preflight

Run the branch document audit migration first in this release sequence. It depends only on `branch_documents` and `users`. The pharmacy and diagnostic migrations are independent of it, and diagnostic results and affiliations must still follow diagnostic workflow.

1. Confirm the target identity and inspect `SHOW CREATE TABLE branch_documents` and `SHOW CREATE TABLE users`. Record the branch document row count and a digest of its existing rows and definitions. Verify a recoverable pre-migration backup.
2. If `is_deleted` is absent, verify the legacy table is empty or that an authorized data owner has independently established that all retained rows are active. Stop if any historical deletion state is unknown. `is_deleted` defaults to `0` for rows without a recorded deletion. This migration never resets an existing deletion flag, actor, or timestamp.
3. On a partial or repeated run, compare any existing audit columns, indexes, and constraint names with the SQL file. Confirm that populated audit actor columns reference existing users. Stop on a conflicting definition or unresolved reference. `IF NOT EXISTS` skips objects by name and cannot establish that their definitions match.
4. Apply [2026_11_branch_document_audit_columns.sql](2026_11_branch_document_audit_columns.sql) as one statement. Validate the five definitions, three supporting indexes, and three `users.id` foreign keys. Compare existing row values and schema before moving to the next migration. An unknown historical actor or deletion timestamp remains `NULL`. `uploaded_by`, `verified_by`, and verification status retain their original meanings and values.
5. Treat each migration statement as a commit boundary. If a later step fails, freeze writes and inspect the actual definitions. Resume only after reconciling any committed steps. For a rollback, restore the verified backup into a separate database, verify it, and switch only after handling any writes accepted since that backup.

## Deployment release gates

- Verify the deployed JWT signing configuration and approved invalidation plan for previously exposed credentials and sessions. Review any existing demo accounts. Historical logs and credentials require separate authorization to change.
- Verify the proxy and CDN with synthetic accounts. Honor private `no-store` on report responses, block legacy private uploads, and keep QR path tokens, authorization headers, and WebSocket authentication subprotocol values out of access logs. Confirm authenticated WebSocket upgrades without echoing the credential.
- Confirm approved backups and a recovery approach before migrations. After use begins, preserve dispensing receipts, original documents, finalized result versions, and the audit trail during any recovery.
