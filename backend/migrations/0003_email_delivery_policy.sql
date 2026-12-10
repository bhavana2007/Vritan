CREATE TABLE IF NOT EXISTS vritan_provider_usage (
    provider VARCHAR(24) NOT NULL,
    period DATE NOT NULL,
    used INT NOT NULL DEFAULT 0,
    PRIMARY KEY (provider, period)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS vritan_approved_documents (
    sha256 VARCHAR(64) PRIMARY KEY,
    label VARCHAR(255),
    approved_by VARCHAR(255),
    source VARCHAR(64) NOT NULL DEFAULT 'admin',
    created_at DATETIME NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS vritan_staging_policies (
    policy_key VARCHAR(64) PRIMARY KEY,
    policy_value VARCHAR(255) NOT NULL,
    updated_by VARCHAR(255),
    updated_at DATETIME NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS vritan_allowed_test_recipients (
    email VARCHAR(255) PRIMARY KEY,
    label VARCHAR(255),
    added_by VARCHAR(255),
    created_at DATETIME NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS vritan_allowed_email_domains (
    domain VARCHAR(253) PRIMARY KEY,
    added_by VARCHAR(255) NOT NULL,
    created_at DATETIME NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS vritan_integration_events (
    service VARCHAR(64) PRIMARY KEY,
    last_status VARCHAR(32) NOT NULL,
    last_operation VARCHAR(128),
    last_success_at DATETIME,
    last_error_at DATETIME,
    last_error VARCHAR(500),
    updated_at DATETIME NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
