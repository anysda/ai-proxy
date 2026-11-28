"""VLESS Reality clients of the VPN tab: UUIDs, the Xray config and the vless links.

The installer owns the server parameters in ``server.json`` (Reality key pair,
short id, camouflage destination and fixed port). This module owns the client
UUIDs in the database, renders ``config.json`` from those parameters and the
current UUIDs, and restarts the Reality unit. The private key never leaves
``server.json``/``config.json``; the panel only ever returns a vless link.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import sqlite3
import threading
import uuid as uuid_module
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from .auth import format_timestamp, utc_now
from .browser import BrowserError, Systemctl, SystemctlRunner
from .db import Database
from .service import ServiceError, validate_label
from .settings import Settings

LOGGER = logging.getLogger("ai_proxy_api.vpn")

KEY_LIMIT = 10
UNAVAILABLE = "The VPN service is unavailable."
LIMIT_REACHED = "Limit reached (10)"
# Plain VLESS over Reality: XTLS Vision is deliberately off because several
# Android clients (the owner's included) connect but drop traffic when they do
# not implement the flow correctly. Encryption comes from TLS, not from Vision.
FINGERPRINT = "chrome"
SERVER_FRAGMENT = "ai-proxy"
SHORT_ID_LENGTH = 16
HEX_DIGITS = frozenset("0123456789abcdef")


class VpnError(RuntimeError):
    """The installed Reality parameters are unusable."""


@dataclass(frozen=True)
class RealityServer:
    """The fixed server side of the Reality inbound, written by the installer."""

    private_key: str
    public_key: str
    short_id: str
    server_name: str
    dest: str
    port: int


@dataclass(frozen=True)
class VpnKeyRow:
    id: int
    label: str
    uuid: str
    created_at: str
    rotated_at: str | None


def parse_server_document(document: object) -> RealityServer:
    """Validate the installer's ``server.json`` document."""
    if not isinstance(document, dict):
        raise VpnError("the Reality server parameters are not an object")
    values: dict[str, str] = {}
    for field in ("private_key", "public_key", "short_id", "server_name", "dest"):
        value = document.get(field)
        if not isinstance(value, str) or not value:
            raise VpnError(f"the Reality server parameters have no {field}")
        values[field] = value
    port = document.get("port")
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        raise VpnError("the Reality server parameters have no valid port")
    short_id = values["short_id"]
    if len(short_id) != SHORT_ID_LENGTH or not set(short_id) <= HEX_DIGITS:
        raise VpnError("the Reality short id is not 16 lowercase hex characters")
    return RealityServer(
        private_key=values["private_key"],
        public_key=values["public_key"],
        short_id=short_id,
        server_name=values["server_name"],
        dest=values["dest"],
        port=port,
    )


def read_server_file(path: Path) -> RealityServer:
    """Read and validate the installer's Reality server parameters."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise VpnError(f"the Reality server parameters are unreadable: {path}") from exc
    try:
        document = json.loads(text)
    except json.JSONDecodeError as exc:
        raise VpnError(f"the Reality server parameters are not valid JSON: {path}") from exc
    return parse_server_document(document)


def render_xray_config(server: RealityServer, uuids: Iterable[str]) -> str:
    """The runtime Xray config: the fixed Reality inbound plus the client UUIDs."""
    document = {
        "log": {"loglevel": "warning"},
        # The stand has IPv6 disabled: resolving a name to AAAA and dialling it
        # silently breaks Android clients whose first request is dual-stack.
        "dns": {"servers": ["1.1.1.1", "8.8.8.8"], "queryStrategy": "UseIPv4"},
        "inbounds": [
            {
                "tag": "vless-reality",
                "listen": "0.0.0.0",
                "port": server.port,
                "protocol": "vless",
                "settings": {
                    "clients": [{"id": key_uuid} for key_uuid in uuids],
                    "decryption": "none",
                },
                "streamSettings": {
                    "network": "tcp",
                    "security": "reality",
                    "realitySettings": {
                        "show": False,
                        "dest": server.dest,
                        "xver": 0,
                        "serverNames": [server.server_name],
                        "privateKey": server.private_key,
                        "shortIds": [server.short_id],
                    },
                },
                "sniffing": {"enabled": True, "destOverride": ["http", "tls", "quic"]},
            }
        ],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom", "settings": {"sockopt": {"domainStrategy": "UseIPv4"}}},
            {"tag": "block", "protocol": "blackhole"},
        ],
        "routing": {
            "domainStrategy": "AsIs",
            "rules": [
                {
                    "type": "field",
                    "ip": [
                        "127.0.0.0/8",
                        "10.0.0.0/8",
                        "172.16.0.0/12",
                        "192.168.0.0/16",
                        "169.254.0.0/16",
                        "::1/128",
                        "fc00::/7",
                        "fe80::/10",
                    ],
                    "outboundTag": "block",
                }
            ],
        },
    }
    return json.dumps(document, indent=2) + "\n"


def render_vless_link(server: RealityServer, ip: str, key_uuid: str) -> str:
    """The QR payload for an Xray-compatible client."""
    query = "&".join(
        (
            "encryption=none",
            "security=reality",
            f"sni={quote(server.server_name, safe='')}",
            f"fp={FINGERPRINT}",
            f"pbk={quote(server.public_key, safe='')}",
            f"sid={server.short_id}",
            "type=tcp",
        )
    )
    return f"vless://{key_uuid}@{ip}:{server.port}?{query}#{quote(SERVER_FRAGMENT)}"


def list_keys(connection: sqlite3.Connection) -> list[VpnKeyRow]:
    rows = connection.execute("SELECT * FROM vpn_key ORDER BY id").fetchall()
    return [_key_from_row(row) for row in rows]


def get_key(connection: sqlite3.Connection, key_id: int) -> VpnKeyRow | None:
    row = connection.execute("SELECT * FROM vpn_key WHERE id = ?", (key_id,)).fetchone()
    return None if row is None else _key_from_row(row)


def key_count(connection: sqlite3.Connection) -> int:
    row = connection.execute("SELECT COUNT(*) AS total FROM vpn_key").fetchone()
    return 0 if row is None else int(row["total"])


def insert_key(connection: sqlite3.Connection, *, label: str, key_uuid: str, now: datetime) -> VpnKeyRow:
    cursor = connection.execute(
        """
        INSERT INTO vpn_key (label, uuid, created_at, rotated_at)
        VALUES (?, ?, ?, NULL)
        """,
        (label, key_uuid, format_timestamp(now)),
    )
    row = get_key(connection, int(cursor.lastrowid or 0))
    if row is None:
        raise sqlite3.DatabaseError("inserted VPN key row is missing")
    return row


def delete_key_row(connection: sqlite3.Connection, key_id: int) -> None:
    connection.execute("DELETE FROM vpn_key WHERE id = ?", (key_id,))


def _key_from_row(row: sqlite3.Row) -> VpnKeyRow:
    rotated_at = row["rotated_at"]
    return VpnKeyRow(
        id=int(row["id"]),
        label=str(row["label"]),
        uuid=str(row["uuid"]),
        created_at=str(row["created_at"]),
        rotated_at=None if rotated_at is None else str(rotated_at),
    )


def _view(key: VpnKeyRow) -> dict[str, object]:
    # The UUID is the client credential: it is only delivered inside the vless
    # link, never in list responses.
    return {
        "id": key.id,
        "label": key.label,
        "created_at": key.created_at,
        "rotated_at": key.rotated_at,
    }


def _unavailable() -> ServiceError:
    return ServiceError(503, "vpn_unavailable", UNAVAILABLE)


class VpnService:
    """The VPN tab: up to ten VLESS Reality client UUIDs on one server inbound."""

    def __init__(
        self,
        settings: Settings,
        database: Database,
        *,
        systemctl: Systemctl | None = None,
    ) -> None:
        self._settings = settings
        self._database = database
        self._systemctl = systemctl if systemctl is not None else SystemctlRunner()
        self._lock = threading.Lock()

    @property
    def endpoint(self) -> str:
        return f"{self._settings.ip}:{self._settings.reality_port}"

    def view(self) -> dict[str, object]:
        with self._database.session() as connection:
            keys = list_keys(connection)
        return {"endpoint": self.endpoint, "keys": [_view(key) for key in keys]}

    def reveal(self, key_id: int) -> dict[str, object]:
        with self._database.session() as connection:
            key = get_key(connection, key_id)
        if key is None:
            raise ServiceError(404, "not_found", "Not found")
        server = self._read_server()
        return {"key": _view(key), "config": render_vless_link(server, self._settings.ip, key.uuid)}

    def create(self, label: str) -> dict[str, object]:
        label = validate_label(label)
        with self._lock, self._database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            keys = list_keys(connection)
            if len(keys) >= KEY_LIMIT:
                raise ServiceError(409, "limit_reached", LIMIT_REACHED)
            server = self._read_server()
            key_uuid = str(uuid_module.uuid4())
            candidate = VpnKeyRow(
                id=0,
                label=label,
                uuid=key_uuid,
                created_at=format_timestamp(utc_now()),
                rotated_at=None,
            )
            self._apply(server, [*keys, candidate])
            key = insert_key(connection, label=label, key_uuid=key_uuid, now=utc_now())
        LOGGER.info("VPN key %d created", key.id)
        return {"key": _view(key), "config": render_vless_link(server, self._settings.ip, key.uuid)}

    def delete(self, key_id: int) -> None:
        with self._lock, self._database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            key = get_key(connection, key_id)
            if key is None:
                raise ServiceError(404, "not_found", "Not found")
            server = self._read_server()
            keys = [item for item in list_keys(connection) if item.id != key_id]
            self._apply(server, keys)
            delete_key_row(connection, key_id)
        LOGGER.info("VPN key %d deleted", key.id)

    def _read_server(self) -> RealityServer:
        try:
            return read_server_file(self._settings.reality_server_file)
        except VpnError as exc:
            LOGGER.warning("the Reality server parameters are unusable: %s", exc)
            raise _unavailable() from exc

    def _write_config(self, content: str) -> None:
        # The API unit has an empty capability bounding set: it cannot chown or
        # bypass file permissions. ``init`` installs the file as
        # root:aip-reality 0640, so the API rewrites it in place (it owns it)
        # and the unprivileged Reality process reads it through the group.
        # Xray reads the file on start, after this write and the restart.
        path = self._settings.reality_config_file
        try:
            path.write_text(content, encoding="utf-8")
        except OSError as exc:
            LOGGER.warning("could not write the Xray configuration: %s", type(exc).__name__)
            raise _unavailable() from exc

    def _apply(self, server: RealityServer, keys: list[VpnKeyRow]) -> None:
        path = self._settings.reality_config_file
        previous: str | None
        try:
            previous = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            previous = None
        except OSError as exc:
            raise _unavailable() from exc
        self._write_config(render_xray_config(server, (key.uuid for key in keys)))
        try:
            self._systemctl.restart(self._settings.reality_unit)
        except BrowserError as exc:
            LOGGER.warning("could not restart the Reality unit: %s", type(exc).__name__)
            # The database change is rolled back with the transaction, so the
            # file must not keep a UUID the panel does not know about.
            self._restore_config(previous)
            raise _unavailable() from exc

    def _restore_config(self, previous: str | None) -> None:
        path = self._settings.reality_config_file
        try:
            if previous is None:
                with contextlib.suppress(OSError):
                    os.unlink(path)
                return
            self._write_config(previous)
        except ServiceError:
            LOGGER.warning("could not restore the previous Xray configuration")
