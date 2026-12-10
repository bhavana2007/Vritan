-- Run the branch document audit preflight in README.md before applying this file.
-- Leave unknown historical actors and deletion timestamps NULL.
ALTER TABLE branch_documents
    ADD COLUMN IF NOT EXISTS created_by INT NULL DEFAULT NULL,
    ADD COLUMN IF NOT EXISTS updated_by INT NULL DEFAULT NULL,
    ADD COLUMN IF NOT EXISTS deleted_by INT NULL DEFAULT NULL,
    ADD COLUMN IF NOT EXISTS deleted_at DATETIME NULL DEFAULT NULL,
    ADD COLUMN IF NOT EXISTS is_deleted TINYINT(1) NOT NULL DEFAULT 0,
    ADD INDEX IF NOT EXISTS ix_branch_documents_created_by (created_by),
    ADD INDEX IF NOT EXISTS ix_branch_documents_updated_by (updated_by),
    ADD INDEX IF NOT EXISTS ix_branch_documents_deleted_by (deleted_by),
    ADD CONSTRAINT fk_branch_documents_created_by FOREIGN KEY IF NOT EXISTS (created_by) REFERENCES users (id),
    ADD CONSTRAINT fk_branch_documents_updated_by FOREIGN KEY IF NOT EXISTS (updated_by) REFERENCES users (id),
    ADD CONSTRAINT fk_branch_documents_deleted_by FOREIGN KEY IF NOT EXISTS (deleted_by) REFERENCES users (id);
