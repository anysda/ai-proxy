-- Client keys of the VPN tab: at most ten VLESS Reality UUIDs. The previous
-- AmneziaWG peers are dropped because that transport is blocked on the owner's
-- networks and its key material cannot be used by the Reality server.

DROP TABLE vpn_key;

CREATE TABLE vpn_key (
    id INTEGER PRIMARY KEY,
    label TEXT NOT NULL,
    uuid TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    rotated_at TEXT
);
