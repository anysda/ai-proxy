-- Client keys of the VPN tab: at most ten AmneziaWG peers, each with its own
-- address in the server subnet. The private and preshared keys are kept so the
-- panel can show the client configuration again; they never leave the panel.

CREATE TABLE vpn_key (
    id INTEGER PRIMARY KEY,
    label TEXT NOT NULL,
    address TEXT NOT NULL UNIQUE,
    private_key TEXT NOT NULL,
    public_key TEXT NOT NULL UNIQUE,
    preshared_key TEXT NOT NULL,
    created_at TEXT NOT NULL,
    rotated_at TEXT
);
