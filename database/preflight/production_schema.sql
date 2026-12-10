-- Run with a read-only account after selecting the approved deployment database.
-- The result sets expose schema metadata and aggregate estimates only.
SELECT DATABASE() AS selected_schema, VERSION() AS server_version, @@port AS server_port;

-- Apply the accepted migrations in this order. A present name requires a definition comparison.
WITH destinations AS (
    SELECT 1 AS step, 'pharmacy_prescription_orders' AS table_name UNION ALL
    SELECT 1, 'pharmacy_inventory_batches' UNION ALL
    SELECT 1, 'pharmacy_dispense_receipts' UNION ALL
    SELECT 2, 'diagnostic_order_assignments' UNION ALL
    SELECT 3, 'diagnostic_result_versions' UNION ALL
    SELECT 3, 'branch_laboratory_affiliations'
)
SELECT d.step, d.table_name, t.TABLE_TYPE, t.ENGINE, t.TABLE_ROWS AS estimated_rows,
       CASE WHEN t.TABLE_NAME IS NULL THEN 'ABSENT'
            ELSE 'PRESENT - COMPARE DEFINITION AND REVIEW EXISTING DATA' END AS preflight
FROM destinations AS d
LEFT JOIN information_schema.TABLES AS t
    ON t.TABLE_SCHEMA = DATABASE() AND t.TABLE_NAME = d.table_name
ORDER BY d.step, d.table_name;

-- Every external FK parent should have a signed INT in InnoDB with its own unique index.
WITH parents AS (
    SELECT 1 AS step, 'pharmacy_orders' AS table_name, 'id' AS column_name UNION ALL
    SELECT 1, 'prescriptions', 'id' UNION ALL
    SELECT 1, 'pharmacies', 'id' UNION ALL
    SELECT 1, 'prescription_verifications', 'id' UNION ALL
    SELECT 1, 'users', 'id' UNION ALL
    SELECT 2, 'lab_orders', 'id' UNION ALL
    SELECT 2, 'laboratories', 'id' UNION ALL
    SELECT 2, 'doctors', 'user_id' UNION ALL
    SELECT 2, 'organizations', 'id' UNION ALL
    SELECT 2, 'branches', 'id' UNION ALL
    SELECT 2, 'medical_records', 'id' UNION ALL
    SELECT 3, 'diagnostic_order_assignments', 'order_id' UNION ALL
    SELECT 3, 'medical_records', 'id' UNION ALL
    SELECT 3, 'branches', 'id' UNION ALL
    SELECT 3, 'laboratories', 'id' UNION ALL
    SELECT 3, 'users', 'id'
)
SELECT p.step, p.table_name, p.column_name, t.ENGINE, c.COLUMN_TYPE, c.IS_NULLABLE,
       CASE
           WHEN t.TABLE_NAME IS NULL AND p.table_name = 'diagnostic_order_assignments' THEN 'RECHECK AFTER STEP 2'
           WHEN c.COLUMN_NAME IS NULL THEN 'MISSING'
           WHEN t.TABLE_TYPE <> 'BASE TABLE' OR COALESCE(t.ENGINE, '') <> 'InnoDB' THEN 'ENGINE OR TABLE TYPE MISMATCH'
           WHEN c.DATA_TYPE <> 'int' OR LOCATE('unsigned', LOWER(c.COLUMN_TYPE)) > 0 THEN 'TYPE MISMATCH'
           WHEN c.IS_NULLABLE <> 'NO' THEN 'NULLABLE PARENT KEY'
           WHEN NOT EXISTS (
               SELECT 1 FROM information_schema.STATISTICS AS first_column
               WHERE first_column.TABLE_SCHEMA = DATABASE() AND first_column.TABLE_NAME = p.table_name
                 AND first_column.COLUMN_NAME = p.column_name AND first_column.NON_UNIQUE = 0
                 AND first_column.SEQ_IN_INDEX = 1 AND first_column.SUB_PART IS NULL
                 AND NOT EXISTS (
                     SELECT 1 FROM information_schema.STATISTICS AS next_column
                     WHERE next_column.TABLE_SCHEMA = first_column.TABLE_SCHEMA
                       AND next_column.TABLE_NAME = first_column.TABLE_NAME
                       AND next_column.INDEX_NAME = first_column.INDEX_NAME AND next_column.SEQ_IN_INDEX > 1
                 )
           ) THEN 'MISSING SINGLE-COLUMN UNIQUE INDEX'
           ELSE 'COMPATIBLE PARENT KEY'
       END AS preflight
FROM parents AS p
LEFT JOIN information_schema.TABLES AS t
    ON t.TABLE_SCHEMA = DATABASE() AND t.TABLE_NAME = p.table_name
LEFT JOIN information_schema.COLUMNS AS c
    ON c.TABLE_SCHEMA = DATABASE() AND c.TABLE_NAME = p.table_name AND c.COLUMN_NAME = p.column_name
ORDER BY p.step, p.table_name;

-- If a destination exists, compare these result sets and its SHOW CREATE TABLE with the migration.
SELECT TABLE_NAME, ORDINAL_POSITION, COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT, EXTRA
FROM information_schema.COLUMNS
WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME IN (
    'pharmacy_prescription_orders', 'pharmacy_inventory_batches', 'pharmacy_dispense_receipts',
    'diagnostic_order_assignments', 'diagnostic_result_versions', 'branch_laboratory_affiliations'
)
ORDER BY TABLE_NAME, ORDINAL_POSITION;

SELECT TABLE_NAME, INDEX_NAME, NON_UNIQUE, SEQ_IN_INDEX, COLUMN_NAME, SUB_PART
FROM information_schema.STATISTICS
WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME IN (
    'pharmacy_prescription_orders', 'pharmacy_inventory_batches', 'pharmacy_dispense_receipts',
    'diagnostic_order_assignments', 'diagnostic_result_versions', 'branch_laboratory_affiliations'
)
ORDER BY TABLE_NAME, INDEX_NAME, SEQ_IN_INDEX;

SELECT k.TABLE_NAME, k.CONSTRAINT_NAME, k.ORDINAL_POSITION, k.COLUMN_NAME,
       k.REFERENCED_TABLE_SCHEMA, k.REFERENCED_TABLE_NAME, k.REFERENCED_COLUMN_NAME,
       r.UPDATE_RULE, r.DELETE_RULE
FROM information_schema.KEY_COLUMN_USAGE AS k
JOIN information_schema.REFERENTIAL_CONSTRAINTS AS r
    ON r.CONSTRAINT_SCHEMA = k.CONSTRAINT_SCHEMA AND r.TABLE_NAME = k.TABLE_NAME
       AND r.CONSTRAINT_NAME = k.CONSTRAINT_NAME
WHERE k.TABLE_SCHEMA = DATABASE() AND k.TABLE_NAME IN (
    'pharmacy_prescription_orders', 'pharmacy_inventory_batches', 'pharmacy_dispense_receipts',
    'diagnostic_order_assignments', 'diagnostic_result_versions', 'branch_laboratory_affiliations'
)
ORDER BY k.TABLE_NAME, k.CONSTRAINT_NAME, k.ORDINAL_POSITION;

SELECT t.TABLE_NAME, t.CONSTRAINT_NAME, c.CHECK_CLAUSE
FROM information_schema.TABLE_CONSTRAINTS AS t
JOIN information_schema.CHECK_CONSTRAINTS AS c
    ON c.CONSTRAINT_SCHEMA = t.CONSTRAINT_SCHEMA AND c.CONSTRAINT_NAME = t.CONSTRAINT_NAME
WHERE t.TABLE_SCHEMA = DATABASE() AND t.CONSTRAINT_TYPE = 'CHECK' AND t.TABLE_NAME IN (
    'pharmacy_inventory_batches', 'pharmacy_dispense_receipts', 'diagnostic_result_versions'
);

-- Run the remaining queries once the baseline tables and columns pass schema review.
-- These aggregates count existing records without returning patient or account details.
SELECT 'legacy pharmacy orders' AS category, COUNT(*) AS records FROM pharmacy_orders
UNION ALL SELECT 'legacy diagnostic orders', COUNT(*) FROM lab_orders
UNION ALL SELECT 'prescriptions', COUNT(*) FROM prescriptions
UNION ALL SELECT 'medical records', COUNT(*) FROM medical_records
UNION ALL SELECT 'active organization laboratory links', COUNT(*) FROM organization_labs WHERE is_deleted = 0;

SELECT
    COALESCE(SUM(o.id IS NULL OR l.id IS NULL), 0) AS orphan_links,
    COALESCE(SUM(o.id IS NOT NULL AND (o.is_deleted <> 0 OR o.status <> 'ACTIVE'
        OR COALESCE(UPPER(o.verification_status), '') NOT IN ('APPROVED', 'VERIFIED'))), 0) AS unavailable_organizations,
    COALESCE(SUM(l.id IS NOT NULL AND (COALESCE(l.is_active, 0) <> 1
        OR COALESCE(UPPER(l.verification_status), '') NOT IN ('APPROVED', 'VERIFIED'))), 0) AS unavailable_laboratories
FROM organization_labs AS link
LEFT JOIN organizations AS o ON o.id = link.organization_id
LEFT JOIN laboratories AS l ON l.id = link.laboratory_id
WHERE link.is_deleted = 0;
