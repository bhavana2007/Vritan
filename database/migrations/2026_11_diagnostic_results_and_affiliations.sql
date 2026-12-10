-- Apply only after the diagnostic workflow migration and an approved schema preflight.
CREATE TABLE IF NOT EXISTS diagnostic_result_versions (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    order_id INT NOT NULL,
    report_id INT NOT NULL,
    version INT NOT NULL,
    revision INT NOT NULL DEFAULT 1,
    status VARCHAR(12) NOT NULL DEFAULT 'Draft',
    panels JSON NOT NULL,
    change_reason VARCHAR(500) NULL,
    updated_by INT NOT NULL,
    reviewed_by INT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finalized_at DATETIME NULL,
    CONSTRAINT uq_diagnostic_result_version UNIQUE (order_id, version),
    FOREIGN KEY (order_id) REFERENCES diagnostic_order_assignments(order_id),
    FOREIGN KEY (report_id) REFERENCES medical_records(id),
    FOREIGN KEY (updated_by) REFERENCES users(id),
    FOREIGN KEY (reviewed_by) REFERENCES users(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS branch_laboratory_affiliations (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    branch_id INT NOT NULL,
    laboratory_id INT NOT NULL,
    status VARCHAR(16) NOT NULL,
    updated_by INT NOT NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_branch_laboratory UNIQUE (branch_id, laboratory_id),
    INDEX ix_branch_laboratory_status (laboratory_id, status),
    FOREIGN KEY (branch_id) REFERENCES branches(id),
    FOREIGN KEY (laboratory_id) REFERENCES laboratories(id),
    FOREIGN KEY (updated_by) REFERENCES users(id)
) ENGINE=InnoDB;
