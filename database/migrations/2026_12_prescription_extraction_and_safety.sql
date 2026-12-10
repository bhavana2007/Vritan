-- Additive, non-destructive migration for prescription extraction dates,
-- treatment relationship metadata, and clinical verification tracking.

ALTER TABLE medical_records
    ADD COLUMN IF NOT EXISTS prescription_issue_date DATE NULL,
    ADD COLUMN IF NOT EXISTS prescription_date_raw VARCHAR(64) NULL,
    ADD COLUMN IF NOT EXISTS prescription_date_status VARCHAR(32) NULL,
    ADD COLUMN IF NOT EXISTS consultation_date DATE NULL,
    ADD COLUMN IF NOT EXISTS extraction_date DATETIME NULL,
    ADD COLUMN IF NOT EXISTS last_modified_at DATETIME NULL;
