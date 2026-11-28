"""``status`` and ``doctor`` output.

Both commands are read-only and never print secrets: no password hashes, no
session tokens, no client tokens and no relay management secrets. ``doctor``
reports one ``OK``/``FAIL`` line per check and the CLI exits non-zero when a
check fails.
"""

from __future__ import annotations

import ipaddress
import os
import shutil
import socket
import sqlite3
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import __version__, store, vpn
from .browser import BrowserError, SystemctlRunner
from .db import Database, SchemaError, connect
from .settings import API_PORT_DEFAULT, PANEL_PORT, REALITY_PORT, InstallPaths

API_UNIT = "ai-proxy-api"
CADDY_UNIT = "caddy"
CLAUDE_UNIT = "ai-proxy-claude"
OPENAI_UNIT = "ai-proxy-openai"
RELAY_UNITS = (CLAUDE_UNIT, OPENAI_UNIT)
BROWSER_UNIT = "ai-proxy-browser"
REALITY_UNIT = "ai-proxy-reality"
IPV6_ADDRESS_FILE = Path("/proc/net/if_inet6")
CERTIFICATE_MINIMUM_REMAINING_SECONDS = 24 * 60 * 60
MINIMUM_FREE_DISK_BYTES = 2 * 1024**3
MINIMUM_AVAILABLE_MEMORY_BYTES = 256 * 1024**2


@dataclass(frozen=True)
class Check:
    ok: bool
    text: str


def status_lines(
    paths: InstallPaths,
    *,
    unit_active: Callable[[str], bool] | None = None,
) -> list[str]:
    """Human-readable status without secrets."""
    active = unit_active or _default_unit_active()
    lines = [
        f"Address: https://{paths.ip}:{PANEL_PORT}" if paths.ip else "Address: unknown",
        f"Version: ai-proxy {__version__}",
        f"Database: {paths.db}",
        f"Certificate: {_certificate_summary(paths.caddy_data_dir)}",
    ]
    services = [API_UNIT, CADDY_UNIT, *RELAY_UNITS, REALITY_UNIT, BROWSER_UNIT]
    lines.append("Services: " + ", ".join(f"{unit}={_unit_state(active, unit)}" for unit in services))
    lines.extend(_token_summary(paths))
    lines.extend(_vpn_summary(paths))
    return lines


def doctor_lines(
    paths: InstallPaths,
    *,
    unit_active: Callable[[str], bool] | None = None,
    port_open: Callable[[str, int], bool] | None = None,
    global_ipv6: Callable[[], list[str]] | None = None,
) -> list[Check]:
    """All diagnostics; the caller prints ``OK``/``FAIL`` and exits non-zero on failure."""
    active = unit_active or _default_unit_active()
    is_open = port_open or _port_open
    checks = [
        _check_ip(paths),
        _check_ipv6(global_ipv6 or _global_ipv6_addresses),
        _check_database(paths),
        _check_password(paths),
        _check_secrets(paths),
        _check_configs(paths),
        _check_certificate(paths.caddy_data_dir),
        _check_services(active),
        _check_ports(paths, active, is_open),
        _check_disk(paths),
        _check_memory(),
    ]
    reality_check = _check_reality(paths, active)
    if reality_check is not None:
        checks.append(reality_check)
    return checks


def _default_unit_active() -> Callable[[str], bool]:
    runner = SystemctlRunner()
    return runner.is_active


def _unit_state(active: Callable[[str], bool], unit: str) -> str:
    try:
        return "active" if active(unit) else "inactive"
    except (BrowserError, OSError):
        return "unknown"


def _token_summary(paths: InstallPaths) -> list[str]:
    if not paths.db.is_file():
        return ["Tokens: unavailable"]
    try:
        with connect(paths.db) as connection:
            counts = {provider: store.count_tokens(connection, provider) for provider in ("anthropic", "openai")}
            accounts = {provider: store.get_account(connection, provider) for provider in ("anthropic", "openai")}
    except sqlite3.Error:
        return ["Tokens: unavailable"]
    lines = [
        "Tokens: " + ", ".join(f"{provider} {count}/{store.TOKEN_LIMIT}" for provider, count in counts.items()),
    ]
    account_parts = []
    for provider in ("anthropic", "openai"):
        account = accounts[provider]
        account_parts.append(f"{provider}={account.status if account is not None else 'none'}")
    lines.append("Accounts: " + ", ".join(account_parts))
    return lines


def _vpn_summary(paths: InstallPaths) -> list[str]:
    if not paths.db.is_file():
        return ["VPN: unavailable"]
    try:
        with connect(paths.db) as connection:
            count = vpn.key_count(connection)
    except sqlite3.Error:
        return ["VPN: unavailable"]
    return [f"VPN: {count}/{vpn.KEY_LIMIT} keys (VLESS Reality)"]


def _certificate_summary(caddy_dir: Path) -> str:
    certificate = _certificate_file(caddy_dir)
    if certificate is None:
        return "not found"
    result = _openssl(["-enddate", "-noout", "-in", str(certificate)])
    if result is None:
        return "present"
    for line in result.splitlines():
        _, separator, value = line.partition("=")
        if separator and value.strip():
            return f"expires {value.strip()}"
    return "present"


def _certificate_file(caddy_dir: Path) -> Path | None:
    if not caddy_dir.is_dir():
        return None
    certificates = sorted(caddy_dir.rglob("*.crt"), key=lambda path: path.stat().st_mtime, reverse=True)
    return certificates[0] if certificates else None


def _openssl(arguments: list[str]) -> str | None:
    try:
        result = subprocess.run(
            ["openssl", "x509", *arguments],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def _check_ip(paths: InstallPaths) -> Check:
    return Check(ok=bool(paths.ip), text=f"public address {paths.ip}" if paths.ip else "AI_PROXY_IP is not set")


def _check_ipv6(global_addresses: Callable[[], list[str]]) -> Check:
    addresses = global_addresses()
    if addresses:
        return Check(
            ok=False,
            text="global IPv6 addresses are present, but the installation expects IPv6 disabled: "
            + ", ".join(addresses),
        )
    return Check(ok=True, text="no global IPv6 addresses")


def _global_ipv6_addresses() -> list[str]:
    """Scope-global IPv6 addresses from procfs, as ``address (interface)``."""
    try:
        lines = IPV6_ADDRESS_FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    addresses = []
    for line in lines:
        fields = line.split()
        if len(fields) < 6:
            continue
        try:
            if int(fields[3], 16) != 0:
                continue
            address = ipaddress.IPv6Address(int(fields[0], 16))
        except ValueError:
            continue
        addresses.append(f"{address} ({fields[5]})")
    return addresses


def _check_database(paths: InstallPaths) -> Check:
    if not paths.db.is_file():
        return Check(ok=False, text=f"database missing: {paths.db}")
    try:
        Database(paths.db).check()
    except SchemaError as exc:
        return Check(ok=False, text=f"database schema: {exc}")
    except sqlite3.Error:
        return Check(ok=False, text=f"database unreadable: {paths.db}")
    return Check(ok=True, text=f"database schema up to date: {paths.db}")


def _check_password(paths: InstallPaths) -> Check:
    if paths.oidc_path.is_file():
        return Check(ok=True, text="password sign-in is disabled (OIDC)")
    if not paths.db.is_file():
        return Check(ok=False, text="panel password not checked: database missing")
    try:
        with connect(paths.db) as connection:
            row = connection.execute("SELECT COUNT(*) AS total FROM auth").fetchone()
    except sqlite3.Error:
        return Check(ok=False, text="panel password unreadable")
    present = bool(row is not None and int(row["total"]) > 0)
    return Check(ok=present, text="panel password is set" if present else "panel password is not set")


def _check_reality(paths: InstallPaths, active: Callable[[str], bool]) -> Check | None:
    if paths.reality_dir is None:
        return None
    required = [paths.reality_server_file, paths.reality_config_file]
    missing = [str(path) for path in required if not path.is_file()]
    xray = paths.opt / "bin" / "xray"
    if not os.access(xray, os.X_OK):
        missing.append(str(xray))
    if missing:
        return Check(ok=False, text="Reality files missing: " + ", ".join(missing))
    if not _unit_is_active(active, REALITY_UNIT):
        return Check(ok=False, text=f"Reality unit {REALITY_UNIT} is not active")
    return Check(ok=True, text=f"VLESS Reality server is up on TCP {REALITY_PORT}")


def _check_secrets(paths: InstallPaths) -> Check:
    missing = [
        str(paths.relay_secret_file(provider))
        for provider in ("anthropic", "openai")
        if not paths.relay_secret_file(provider).is_file() or not _file_non_empty(paths.relay_secret_file(provider))
    ]
    if missing:
        return Check(ok=False, text="relay secrets missing or empty: " + ", ".join(missing))
    return Check(ok=True, text="relay secrets present")


def _check_configs(paths: InstallPaths) -> Check:
    required = [
        paths.caddyfile,
        paths.api_env,
        paths.browser_env,
        paths.relay_config("anthropic"),
        paths.relay_config("openai"),
    ]
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        return Check(ok=False, text="configuration files missing: " + ", ".join(missing))
    return Check(ok=True, text="configuration files present")


def _check_certificate(caddy_dir: Path) -> Check:
    certificate = _certificate_file(caddy_dir)
    if certificate is None:
        return Check(ok=False, text=f"no certificate in {caddy_dir}")
    result = _openssl(["-checkend", str(CERTIFICATE_MINIMUM_REMAINING_SECONDS), "-noout", "-in", str(certificate)])
    if result is None:
        return Check(ok=False, text="certificate expiry could not be checked")
    return Check(ok=True, text=f"certificate valid for at least 24 hours: {certificate.name}")


def _check_services(active: Callable[[str], bool]) -> Check:
    stopped = [unit for unit in (API_UNIT, CADDY_UNIT, *RELAY_UNITS) if not _unit_is_active(active, unit)]
    if stopped:
        return Check(ok=False, text="services not active: " + ", ".join(stopped))
    return Check(ok=True, text="api, caddy and both relays are active")


def _check_ports(paths: InstallPaths, active: Callable[[str], bool], is_open: Callable[[str, int], bool]) -> Check:
    expected = [
        ("api", API_PORT_DEFAULT),
        ("claude relay", paths.relay_port("anthropic")),
        ("openai relay", paths.relay_port("openai")),
        ("panel", PANEL_PORT),
        ("reality", REALITY_PORT),
    ]
    if _unit_is_active(active, BROWSER_UNIT):
        expected.append(("browser", 8444))
    closed = [f"{name}:{port}" for name, port in expected if not is_open("127.0.0.1", port)]
    if closed:
        return Check(ok=False, text="ports not listening: " + ", ".join(closed))
    return Check(ok=True, text="ports listening: " + ", ".join(f"{name}:{port}" for name, port in expected))


def _check_disk(paths: InstallPaths) -> Check:
    directory = paths.data if paths.data.is_dir() else paths.data.parent
    try:
        free = shutil.disk_usage(directory).free
    except OSError:
        return Check(ok=True, text="disk space could not be measured")
    gigabytes = free / 1024**3
    return Check(
        ok=free >= MINIMUM_FREE_DISK_BYTES,
        text=f"free disk space {gigabytes:.1f} GiB",
    )


def _check_memory() -> Check:
    meminfo = Path("/proc/meminfo")
    if not meminfo.is_file():
        return Check(ok=True, text="available memory could not be measured")
    try:
        lines = meminfo.read_text(encoding="utf-8").splitlines()
    except OSError:
        return Check(ok=True, text="available memory could not be measured")
    for line in lines:
        if line.startswith("MemAvailable:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                available = int(parts[1]) * 1024
                return Check(
                    ok=available >= MINIMUM_AVAILABLE_MEMORY_BYTES,
                    text=f"available memory {available / 1024**2:.0f} MiB",
                )
    return Check(ok=True, text="available memory could not be measured")


def _unit_is_active(active: Callable[[str], bool], unit: str) -> bool:
    try:
        return active(unit)
    except (BrowserError, OSError):
        return False


def _file_non_empty(path: Path) -> bool:
    try:
        return bool(path.read_text(encoding="utf-8").strip())
    except (OSError, UnicodeDecodeError):
        return False


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1.0):
            return True
    except OSError:
        return False
