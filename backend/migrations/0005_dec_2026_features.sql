-- Revision 0005: December 2026 schema features for hosted MariaDB deployment.
-- Covers:
--   1. medical_records.record_type length for ordered_diagnostic_report (25 chars)
--   2. Affordable medicine alternatives, pricing observations & substitution audits
--   3. Clinic/branch/pharmacy/lab/appointment location & Google Maps navigation fields
--   4. Doctor affiliation invitations & end-of-affiliation tracking
--   5. Prescription issue/consultation/extraction dates & re-analysis version snapshots

ALTER TABLE medical_records
    MODIFY COLUMN record_type VARCHAR(32) NOT NULL;

ALTER TABLE medical_records
    ADD COLUMN prescription_issue_date DATE NULL,
    ADD COLUMN prescription_date_raw VARCHAR(64) NULL,
    ADD COLUMN prescription_date_status VARCHAR(32) NULL,
    ADD COLUMN consultation_date DATE NULL,
    ADD COLUMN extraction_date DATETIME NULL,
    ADD COLUMN last_modified_at DATETIME NULL,
    ADD COLUMN extraction_version INT NOT NULL DEFAULT 1,
    ADD COLUMN last_reanalyzed_at DATETIME NULL;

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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

ALTER TABLE organization_invitations
    ADD COLUMN employment_type ENUM('EMPLOYED', 'VISITING', 'CONTRACT') NOT NULL DEFAULT 'EMPLOYED' AFTER designation,
    ADD COLUMN message TEXT NULL AFTER employment_type,
    ADD COLUMN invited_user_id INT NULL AFTER email,
    ADD COLUMN declined_at DATETIME NULL AFTER accepted_at,
    ADD COLUMN cancelled_at DATETIME NULL AFTER declined_at,
    ADD INDEX ix_org_invitations_invited_user_id (invited_user_id),
    ADD CONSTRAINT fk_org_invitations_invited_user
        FOREIGN KEY (invited_user_id) REFERENCES users(id);

ALTER TABLE branch_doctor_affiliations
    ADD COLUMN designation VARCHAR(100) NULL AFTER department_id,
    ADD COLUMN ended_at DATETIME NULL AFTER status,
    ADD COLUMN ended_by_id INT NULL AFTER ended_at,
    ADD COLUMN end_reason TEXT NULL AFTER ended_by_id,
    ADD CONSTRAINT fk_branch_doc_aff_ended_by
        FOREIGN KEY (ended_by_id) REFERENCES users(id);

ALTER TABLE doctors
    ADD COLUMN clinic_landmark VARCHAR(255) NULL,
    ADD COLUMN clinic_latitude VARCHAR(50) NULL,
    ADD COLUMN clinic_longitude VARCHAR(50) NULL,
    ADD COLUMN clinic_google_place_id VARCHAR(128) NULL,
    ADD COLUMN clinic_location_verified BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN clinic_location_verification_status VARCHAR(50) NOT NULL DEFAULT 'UNVERIFIED',
    ADD COLUMN clinic_location_updated_at DATETIME NULL;

ALTER TABLE branches
    ADD COLUMN city VARCHAR(100) NULL,
    ADD COLUMN district VARCHAR(100) NULL,
    ADD COLUMN state VARCHAR(100) NULL,
    ADD COLUMN pincode VARCHAR(20) NULL,
    ADD COLUMN landmark VARCHAR(255) NULL,
    ADD COLUMN google_place_id VARCHAR(128) NULL,
    ADD COLUMN location_verified BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN location_verification_status VARCHAR(50) NOT NULL DEFAULT 'UNVERIFIED',
    ADD COLUMN location_updated_at DATETIME NULL;

ALTER TABLE pharmacies
    ADD COLUMN landmark VARCHAR(255) NULL,
    ADD COLUMN google_place_id VARCHAR(128) NULL,
    ADD COLUMN location_verified BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN location_updated_at DATETIME NULL;

ALTER TABLE laboratories
    ADD COLUMN city VARCHAR(100) NULL,
    ADD COLUMN district VARCHAR(100) NULL,
    ADD COLUMN state VARCHAR(100) NULL,
    ADD COLUMN pincode VARCHAR(20) NULL,
    ADD COLUMN landmark VARCHAR(255) NULL,
    ADD COLUMN latitude VARCHAR(50) NULL,
    ADD COLUMN longitude VARCHAR(50) NULL,
    ADD COLUMN google_place_id VARCHAR(128) NULL,
    ADD COLUMN location_verified BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN location_updated_at DATETIME NULL;

ALTER TABLE appointments
    ADD COLUMN booked_location_name VARCHAR(255) NULL,
    ADD COLUMN booked_branch_name VARCHAR(255) NULL,
    ADD COLUMN booked_department_name VARCHAR(255) NULL,
    ADD COLUMN booked_address TEXT NULL,
    ADD COLUMN booked_city VARCHAR(100) NULL,
    ADD COLUMN booked_district VARCHAR(100) NULL,
    ADD COLUMN booked_state VARCHAR(100) NULL,
    ADD COLUMN booked_pincode VARCHAR(20) NULL,
    ADD COLUMN booked_landmark VARCHAR(255) NULL,
    ADD COLUMN booked_latitude VARCHAR(50) NULL,
    ADD COLUMN booked_longitude VARCHAR(50) NULL,
    ADD COLUMN booked_google_place_id VARCHAR(128) NULL,
    ADD COLUMN booked_location_verified BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN booked_location_updated_at DATETIME NULL,
    ADD COLUMN location_change_status VARCHAR(50) NOT NULL DEFAULT 'NONE',
    ADD COLUMN location_change_notice TEXT NULL,
    ADD COLUMN location_changed_at DATETIME NULL,
    ADD COLUMN location_confirmed_at DATETIME NULL;

CREATE TABLE IF NOT EXISTS medicine_ingredients (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    canonical_name VARCHAR(255) NOT NULL UNIQUE,
    inn_name VARCHAR(255) NULL,
    synonyms JSON NULL,
    is_nti BOOLEAN NOT NULL DEFAULT FALSE,
    is_biologic BOOLEAN NOT NULL DEFAULT FALSE,
    is_high_risk BOOLEAN NOT NULL DEFAULT FALSE,
    substitution_restricted BOOLEAN NOT NULL DEFAULT FALSE,
    restriction_reason TEXT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS medicine_formulations (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    ingredient_id INT NOT NULL,
    formulation_key VARCHAR(255) NOT NULL UNIQUE,
    active_ingredients JSON NOT NULL,
    is_combination BOOLEAN NOT NULL DEFAULT FALSE,
    dosage_form VARCHAR(100) NOT NULL,
    route VARCHAR(100) NOT NULL DEFAULT 'Oral',
    release_mechanism VARCHAR(50) NOT NULL DEFAULT 'IR',
    strength_display VARCHAR(150) NOT NULL,
    therapeutic_equivalence_code VARCHAR(100) NULL,
    equivalence_evidence TEXT NULL,
    substitution_allowed BOOLEAN NOT NULL DEFAULT TRUE,
    restriction_note TEXT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (ingredient_id) REFERENCES medicine_ingredients(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS medicine_products (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    formulation_id INT NOT NULL,
    product_uid VARCHAR(36) NOT NULL UNIQUE,
    brand_name VARCHAR(255) NOT NULL,
    generic_name VARCHAR(255) NOT NULL,
    manufacturer VARCHAR(255) NOT NULL,
    pack_size INT NOT NULL DEFAULT 10,
    pack_unit VARCHAR(50) NOT NULL DEFAULT 'tablets',
    dosage_form VARCHAR(100) NOT NULL,
    strength_display VARCHAR(150) NOT NULL,
    release_mechanism VARCHAR(50) NOT NULL DEFAULT 'IR',
    route VARCHAR(100) NOT NULL DEFAULT 'Oral',
    is_pmbjp BOOLEAN NOT NULL DEFAULT FALSE,
    pmbjp_drug_code VARCHAR(64) NULL,
    cdsco_approved BOOLEAN NOT NULL DEFAULT TRUE,
    source VARCHAR(100) NOT NULL DEFAULT 'SYNTHETIC_STAGING',
    source_id VARCHAR(100) NULL,
    is_synthetic_staging BOOLEAN NOT NULL DEFAULT FALSE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX ix_medicine_products_formulation_active (formulation_id, is_active),
    INDEX ix_medicine_products_brand_generic (brand_name, generic_name),
    FOREIGN KEY (formulation_id) REFERENCES medicine_formulations(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS medicine_price_observations (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    product_id INT NOT NULL,
    pharmacy_id INT NULL,
    pack_price_inr FLOAT NOT NULL,
    unit_price_inr FLOAT NOT NULL,
    mrp_inr FLOAT NULL,
    nppa_ceiling_price_inr FLOAT NULL,
    source_name VARCHAR(255) NOT NULL,
    source_type VARCHAR(50) NOT NULL DEFAULT 'pmbjp',
    is_verified BOOLEAN NOT NULL DEFAULT TRUE,
    is_synthetic_staging BOOLEAN NOT NULL DEFAULT FALSE,
    observed_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX ix_med_price_product_pharmacy (product_id, pharmacy_id),
    FOREIGN KEY (product_id) REFERENCES medicine_products(id),
    FOREIGN KEY (pharmacy_id) REFERENCES pharmacies(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS prescription_alternative_requests (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    request_uid VARCHAR(36) NOT NULL UNIQUE,
    patient_id INT NOT NULL,
    prescription_id INT NULL,
    medical_record_id INT NULL,
    original_medicine_name VARCHAR(255) NOT NULL,
    original_strength VARCHAR(150) NULL,
    original_dosage_form VARCHAR(100) NULL,
    original_quantity INT NULL,
    original_unit_price_inr FLOAT NULL,
    requested_product_id INT NOT NULL,
    proposed_product_name VARCHAR(255) NOT NULL,
    proposed_manufacturer VARCHAR(255) NOT NULL,
    proposed_pack_size INT NULL,
    proposed_unit_price_inr FLOAT NULL,
    estimated_savings_inr FLOAT NULL,
    estimated_savings_pct FLOAT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'PENDING_REVIEW',
    patient_consent_given BOOLEAN NOT NULL DEFAULT TRUE,
    patient_notes TEXT NULL,
    reviewer_user_id INT NULL,
    reviewer_role VARCHAR(50) NULL,
    reviewer_name VARCHAR(255) NULL,
    review_reason TEXT NULL,
    reviewed_at DATETIME NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX ix_rx_alt_req_patient_status (patient_id, status),
    INDEX ix_rx_alt_req_rx (prescription_id, medical_record_id),
    FOREIGN KEY (patient_id) REFERENCES patients(id),
    FOREIGN KEY (prescription_id) REFERENCES prescriptions(id),
    FOREIGN KEY (medical_record_id) REFERENCES medical_records(id),
    FOREIGN KEY (requested_product_id) REFERENCES medicine_products(id),
    FOREIGN KEY (reviewer_user_id) REFERENCES users(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS prescription_substitution_audits (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    request_id INT NULL,
    prescription_id INT NULL,
    medical_record_id INT NULL,
    action VARCHAR(64) NOT NULL,
    actor_user_id INT NOT NULL,
    actor_role VARCHAR(50) NOT NULL,
    actor_name VARCHAR(255) NOT NULL,
    previous_status VARCHAR(32) NULL,
    new_status VARCHAR(32) NOT NULL,
    reason TEXT NULL,
    snapshot_json JSON NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (request_id) REFERENCES prescription_alternative_requests(id),
    FOREIGN KEY (prescription_id) REFERENCES prescriptions(id),
    FOREIGN KEY (medical_record_id) REFERENCES medical_records(id),
    FOREIGN KEY (actor_user_id) REFERENCES users(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
