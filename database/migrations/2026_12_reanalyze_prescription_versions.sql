-- Additive, non-destructive migration for safe prescription re-analysis,
-- version snapshots, side-by-side comparison diffs, and idempotency tracking.
-- Apply only after 2026_12_prescription_extraction_and_safety.sql and an approved schema preflight.

ALTER TABLE medical_records
    ADD COLUMN IF NOT EXISTS extraction_version INT NOT NULL DEFAULT 1,
    ADD COLUMN IF NOT EXISTS last_reanalyzed_at DATETIME NULL;

CREATE TABLE IF NOT EXISTS medical_record_extraction_versions (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    medical_record_id INT NOT NULL,
    version_number INT NOT NULL,
    idempotency_key VARCHAR(128) NULL,
    triggered_by_user_id INT NULL,
    trigger_source VARCHAR(32) NOT NULL DEFAULT 'patient_reanalyze',
    status VARCHAR(32) NOT NULL DEFAULT 'pending_review',
    ai_status VARCHAR(50) NULL,
    confidence_score FLOAT NULL,
    ocr_quality_score FLOAT NULL,
    prescription_issue_date DATE NULL,
    prescription_date_raw VARCHAR(64) NULL,
    prescription_date_status VARCHAR(32) NULL,
    consultation_date DATE NULL,
    detected_medicines_json LONGTEXT NULL,
    treatment_groups_json LONGTEXT NULL,
    structured_data_json LONGTEXT NULL,
    comparison_diff_json LONGTEXT NULL,
    failure_reason VARCHAR(500) NULL,
    reviewed_by_user_id INT NULL,
    reviewed_at DATETIME NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    applied_at DATETIME NULL,
    CONSTRAINT uq_mr_extraction_version UNIQUE (medical_record_id, version_number),
    CONSTRAINT uq_mr_extraction_idem UNIQUE (medical_record_id, idempotency_key),
    INDEX ix_mr_extraction_status (medical_record_id, status),
    FOREIGN KEY (medical_record_id) REFERENCES medical_records(id),
    FOREIGN KEY (triggered_by_user_id) REFERENCES users(id),
    FOREIGN KEY (reviewed_by_user_id) REFERENCES users(id)
) ENGINE=InnoDB;
