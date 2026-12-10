-- Apply only after confirming the referenced tables and their primary/unique keys.
-- Existing lab orders are preserved and remain unassigned.
CREATE TABLE IF NOT EXISTS diagnostic_order_assignments (
    order_id INT NOT NULL PRIMARY KEY,
    laboratory_id INT NOT NULL,
    doctor_id INT NOT NULL,
    organization_id INT NULL,
    branch_id INT NULL,
    request_id VARCHAR(36) NOT NULL,
    request_fingerprint VARCHAR(64) NOT NULL,
    report_id INT NULL,
    CONSTRAINT uq_diagnostic_doctor_request UNIQUE (doctor_id, request_id),
    CONSTRAINT uq_diagnostic_report UNIQUE (report_id),
    INDEX ix_diagnostic_lab_order (laboratory_id, order_id),
    INDEX ix_diagnostic_org_branch (organization_id, branch_id),
    FOREIGN KEY (order_id) REFERENCES lab_orders(id),
    FOREIGN KEY (laboratory_id) REFERENCES laboratories(id),
    FOREIGN KEY (doctor_id) REFERENCES doctors(user_id),
    FOREIGN KEY (organization_id) REFERENCES organizations(id),
    FOREIGN KEY (branch_id) REFERENCES branches(id),
    FOREIGN KEY (report_id) REFERENCES medical_records(id)
) ENGINE=InnoDB;
