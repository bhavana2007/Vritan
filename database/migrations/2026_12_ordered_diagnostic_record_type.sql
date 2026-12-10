-- Apply explicitly to approved MariaDB schemas that still have VARCHAR(20).
-- The diagnostic upload flow stores the 25-character ordered_diagnostic_report discriminator.
ALTER TABLE medical_records MODIFY COLUMN record_type VARCHAR(32) NOT NULL;
