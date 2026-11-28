-- Initial panel schema (version 1).
--
-- Applied by `python -m ai_proxy_api migrate`; the installer runs it before
-- starting the services. The application only verifies the journal.

CREATE TABLE auth (
    id INTEGER PRIMARY KEY,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE session (
    id INTEGER PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    ip TEXT NOT NULL,
    user_agent TEXT NOT NULL
);

CREATE INDEX session_expires_at ON session (expires_at);

CREATE TABLE login_attempt (
    id INTEGER PRIMARY KEY,
    ip TEXT NOT NULL,
    at TEXT NOT NULL
);

CREATE INDEX login_attempt_ip_at ON login_attempt (ip, at);

CREATE TABLE account (
    id INTEGER PRIMARY KEY,
    provider TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL,
    email TEXT,
    plan TEXT,
    status_message TEXT,
    relay_name TEXT,
    login_ends_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE token (
    id INTEGER PRIMARY KEY,
    provider TEXT NOT NULL,
    account_id INTEGER,
    label TEXT NOT NULL,
    prefix TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    rotated_at TEXT,
    FOREIGN KEY (account_id) REFERENCES account (id) ON DELETE CASCADE
);

-- Labels are unique per provider case-insensitively (SPEC section 5).
CREATE UNIQUE INDEX token_provider_label_ci ON token (provider, lower(label));
