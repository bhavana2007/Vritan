-- Additive account identities and credentials. Existing workspace and clinical rows remain in place.

CREATE TABLE IF NOT EXISTS account_identities (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	name VARCHAR(100), 
	suspended BOOL NOT NULL, 
	created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, 
	PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS account_credentials (
	identity_id INTEGER NOT NULL, 
	provider VARCHAR(10) NOT NULL, 
	project VARCHAR(128) NOT NULL, 
	uid VARCHAR(128) NOT NULL, 
	address VARCHAR(255) NOT NULL, 
	PRIMARY KEY (identity_id, provider), 
	CONSTRAINT uq_account_provider_uid UNIQUE (project, uid, provider), 
	FOREIGN KEY(identity_id) REFERENCES account_identities (id), 
	UNIQUE (address)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS account_firebase_subjects (
	project VARCHAR(128) NOT NULL, 
	uid VARCHAR(128) NOT NULL, 
	identity_id INTEGER NOT NULL, 
	PRIMARY KEY (project, uid), 
	FOREIGN KEY(identity_id) REFERENCES account_identities (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS account_professional_addresses (
	email VARCHAR(255) NOT NULL, 
	user_id INTEGER NOT NULL, 
	PRIMARY KEY (email), 
	UNIQUE (user_id), 
	FOREIGN KEY(user_id) REFERENCES users (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS account_role_drafts (
	identity_id INTEGER NOT NULL, 
	`role` VARCHAR(50) NOT NULL, 
	fields TEXT NOT NULL, 
	PRIMARY KEY (identity_id, `role`), 
	FOREIGN KEY(identity_id) REFERENCES account_identities (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS account_role_evidence (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	identity_id INTEGER NOT NULL, 
	`role` VARCHAR(50) NOT NULL, 
	reference VARCHAR(255) NOT NULL, 
	created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, 
	PRIMARY KEY (id), 
	FOREIGN KEY(identity_id) REFERENCES account_identities (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS account_roles (
	user_id INTEGER NOT NULL, 
	identity_id INTEGER NOT NULL, 
	`role` VARCHAR(50) NOT NULL, 
	PRIMARY KEY (user_id), 
	CONSTRAINT uq_account_identity_role UNIQUE (identity_id, `role`), 
	FOREIGN KEY(user_id) REFERENCES users (id), 
	FOREIGN KEY(identity_id) REFERENCES account_identities (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS account_sessions (
	id VARCHAR(64) NOT NULL, 
	identity_id INTEGER NOT NULL, 
	expires_at DATETIME NOT NULL, 
	revoked BOOL NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(identity_id) REFERENCES account_identities (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE INDEX ix_account_sessions_identity_id ON account_sessions (identity_id);

CREATE TABLE IF NOT EXISTS admin_google_credentials (
	admin_id INTEGER NOT NULL, 
	project VARCHAR(128) NOT NULL, 
	uid VARCHAR(128) NOT NULL, 
	PRIMARY KEY (admin_id), 
	CONSTRAINT uq_admin_google_uid UNIQUE (project, uid), 
	FOREIGN KEY(admin_id) REFERENCES admins (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
