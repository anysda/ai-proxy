-- Single-use states of panel sign-in through the OIDC provider. Only the hash
-- is stored, so a database copy cannot be replayed against the callback.

CREATE TABLE oidc_login_state (
    state_hash TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);
