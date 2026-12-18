-- Migration 0007: Scenario isolation & outbreak response workflow tables (MySQL 8.0 / TiDB / MariaDB compatible)

ALTER TABLE surveillance_cases
    ADD COLUMN scenario_key VARCHAR(48) NOT NULL DEFAULT 'live';

CREATE INDEX ix_surveillance_cases_scenario_key ON surveillance_cases (scenario_key);

ALTER TABLE surveillance_alerts
    ADD COLUMN scenario_key VARCHAR(48) NOT NULL DEFAULT 'live',
    ADD COLUMN assigned_to_user_id INT NULL,
    ADD COLUMN assigned_to_name VARCHAR(120) NULL,
    ADD COLUMN acknowledged_by_user_id INT NULL,
    ADD COLUMN acknowledged_at DATETIME NULL,
    ADD COLUMN human_verified_by_user_id INT NULL,
    ADD COLUMN human_verified_at DATETIME NULL,
    ADD COLUMN outbreak_declared TINYINT(1) NOT NULL DEFAULT 0,
    ADD COLUMN outbreak_declaration_note TEXT NULL,
    ADD COLUMN closed_by_user_id INT NULL,
    ADD COLUMN closed_at DATETIME NULL,
    ADD COLUMN closure_summary TEXT NULL;

CREATE TABLE IF NOT EXISTS surveillance_alert_actions (
    id INT AUTO_INCREMENT PRIMARY KEY,
    alert_id INT NOT NULL,
    actor_user_id INT NULL,
    actor_name VARCHAR(120) NOT NULL,
    action_type VARCHAR(48) NOT NULL,
    notes TEXT NULL,
    metadata_json TEXT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_surv_alert_action_alert FOREIGN KEY (alert_id) REFERENCES surveillance_alerts(id) ON DELETE CASCADE,
    CONSTRAINT fk_surv_alert_action_actor FOREIGN KEY (actor_user_id) REFERENCES users(id) ON DELETE SET NULL,
    INDEX ix_surveillance_alert_actions_alert_id (alert_id)
);
