-- Doctor independent registration & hospital affiliation invitations migration
-- Apply to MariaDB/MySQL only after preflight review and backup verification.

ALTER TABLE organization_invitations
    ADD COLUMN IF NOT EXISTS employment_type ENUM('EMPLOYED', 'VISITING', 'CONTRACT') NOT NULL DEFAULT 'EMPLOYED' AFTER designation,
    ADD COLUMN IF NOT EXISTS message TEXT NULL AFTER employment_type,
    ADD COLUMN IF NOT EXISTS invited_user_id INT NULL AFTER email,
    ADD COLUMN IF NOT EXISTS declined_at DATETIME NULL AFTER accepted_at,
    ADD COLUMN IF NOT EXISTS cancelled_at DATETIME NULL AFTER declined_at,
    ADD INDEX IF NOT EXISTS ix_org_invitations_invited_user_id (invited_user_id),
    ADD CONSTRAINT fk_org_invitations_invited_user
        FOREIGN KEY (invited_user_id) REFERENCES users(id);

ALTER TABLE branch_doctor_affiliations
    ADD COLUMN IF NOT EXISTS designation VARCHAR(100) NULL AFTER department_id,
    ADD COLUMN IF NOT EXISTS ended_at DATETIME NULL AFTER status,
    ADD COLUMN IF NOT EXISTS ended_by_id INT NULL AFTER ended_at,
    ADD COLUMN IF NOT EXISTS end_reason TEXT NULL AFTER ended_by_id,
    ADD CONSTRAINT fk_branch_doc_aff_ended_by
        FOREIGN KEY (ended_by_id) REFERENCES users(id);
