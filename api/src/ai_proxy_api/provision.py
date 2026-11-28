"""Prepare the database, relay configuration and browser control files.

Initialisation is idempotent and offline. Existing account data, secrets,
passwords and plaintext relay keys survive repairs.
"""

from __future__ import annotations

import grp
import hashlib
import os
import pwd
import secrets
import sqlite3
import stat
import tempfile
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

import yaml

from . import auth, render, store, vpn
from .browser import BROWSER_START_URL, BrowserError, Systemctl, SystemctlRunner
from .db import Database
from .relay_access import empty_provider_key
from .settings import InstallPaths, SettingsError, validate_ipv4

_FILE_CADDYFILE = (0o644, ("root", "caddy"))
_FILE_API_ENV = (0o600, None)
_FILE_BROWSER_ENV = (0o600, None)
_FILE_RELAY_CONFIG = (0o660, ("root", "relay"))
_FILE_REALITY_CONFIG = (0o640, ("root", "aip-reality"))
_FILE_SECRET = (0o600, None)
# Pages a previous install could write; the default is the search engine.
LEGACY_START_URLS = frozenset(
    {
        "https://mail.google.com",
        "https://claude.ai",
        "https://chatgpt.com",
        "about:blank",
        "file:///opt/ai-proxy/browser/start.html",
    }
)


class ProvisionError(RuntimeError):
    """Initialisation or password reset could not complete."""


@dataclass(frozen=True)
class InitResult:
    password: str | None


def init(paths: InstallPaths) -> InitResult:
    """Create or repair the database, secrets and rendered configuration."""
    try:
        validate_ipv4(paths.ip)
    except SettingsError as exc:
        raise ProvisionError(str(exc)) from exc

    database = Database(paths.db)
    database.migrate()
    with database.session() as connection:
        # With OIDC sign-in the panel has no password at all: nothing to generate
        # and nothing that could ever be printed.
        password = None if paths.oidc_path.is_file() else _ensure_password(connection)
        rows = store.list_all_tokens(connection)

    providers = ("anthropic", "openai")
    token_hashes = {provider: {row.token_hash for row in rows if row.provider == provider} for provider in providers}
    relay_secrets = {provider: _ensure_relay_secret(paths.relay_secret_file(provider)) for provider in providers}
    existing_keys = {
        provider: _existing_api_keys(paths.relay_config(provider), token_hashes[provider]) for provider in providers
    }

    _write_file(paths.caddyfile, render.render_caddyfile(paths), *_FILE_CADDYFILE)
    _write_file(paths.api_env, render.render_api_env(paths), *_FILE_API_ENV)
    _write_file(paths.browser_env, render.render_browser_env(paths), *_FILE_BROWSER_ENV)
    for provider in providers:
        secret = relay_secrets[provider]
        keys = existing_keys[provider] or [empty_provider_key(secret)]
        content = render.render_relay_yaml(paths, provider, secret, keys)
        _write_file(paths.relay_config(provider), content, *_FILE_RELAY_CONFIG)
    _ensure_directory(paths.browser_dir, 0o700, owner=("browser", "browser"))
    _ensure_directory(paths.browser_dir / "profile", 0o700, owner=("browser", "browser"))
    _ensure_browser_url_file(paths)
    _ensure_browser_action_file(paths)
    _ensure_reality_config(paths)
    return InitResult(password=password)


def reset_password(paths: InstallPaths, *, systemctl: Systemctl | None = None) -> str:
    """Stop the browser, replace the password hash and terminate every session."""
    if paths.oidc_path.is_file():
        raise ProvisionError(
            "password sign-in is disabled by the OIDC configuration "
            f"({paths.oidc_path}); remove that file and run ./install.sh to restore the panel password"
        )
    try:
        (systemctl or SystemctlRunner()).stop("ai-proxy-browser")
    except BrowserError as exc:
        raise ProvisionError("could not stop the browser; password was not changed") from exc
    database = Database(paths.db)
    database.migrate()
    password = auth.generate_password()
    with database.session() as connection:
        auth.set_password_hash(connection, auth.hash_password(password), auth.utc_now())
        auth.delete_all_sessions(connection)
    return password


def create_installer_session(paths: InstallPaths) -> str:
    """Create a short-lived session for the installer's authenticated checks."""
    database = Database(paths.db)
    database.migrate()
    with database.session() as connection:
        return auth.create_session(
            connection,
            now=auth.utc_now(),
            ip="127.0.0.1",
            user_agent=auth.INSTALLER_USER_AGENT,
            lifetime=auth.VERIFY_SESSION_LIFETIME,
        )


def revoke_installer_sessions(paths: InstallPaths) -> int:
    """Remove every session created by ``verify-session``."""
    database = Database(paths.db)
    database.migrate()
    with database.session() as connection:
        return auth.delete_sessions_by_user_agent(connection, auth.INSTALLER_USER_AGENT)


def _ensure_password(connection: sqlite3.Connection) -> str | None:
    if auth.get_password_hash(connection) is not None:
        return None
    password = auth.generate_password()
    auth.set_password_hash(connection, auth.hash_password(password), auth.utc_now())
    return password


def _ensure_browser_url_file(paths: InstallPaths) -> None:
    if paths.browser_url_file.exists():
        current = _read_text(paths.browser_url_file).strip()
        if current and current.rstrip("/") not in LEGACY_START_URLS:
            with suppress(PermissionError):
                paths.browser_url_file.chmod(0o640)
            _chown_best_effort(paths.browser_url_file, ("root", "browser"))
            return
    _write_file(paths.browser_url_file, BROWSER_START_URL, 0o640, ("root", "browser"))


def _ensure_browser_action_file(paths: InstallPaths) -> None:
    path = paths.browser_action_file
    _ensure_directory(path.parent, 0o755)
    try:
        if path.is_symlink() or (path.exists() and not stat.S_ISFIFO(path.stat().st_mode)):
            raise ProvisionError(f"browser action path is not a FIFO: {path}")
        if not path.exists():
            os.mkfifo(path, 0o660)
        path.chmod(0o660)
    except OSError as exc:
        raise ProvisionError(f"could not create browser action FIFO: {path}") from exc
    _chown_best_effort(path, ("root", "browser"))


def _ensure_reality_config(paths: InstallPaths) -> None:
    """Render the Xray runtime config from the installed server parameters.

    The vpn step writes ``server.json`` before ``init`` runs. A hand-built test
    installation without that file keeps the tree as is; ``doctor`` reports it.
    """
    if paths.reality_dir is None or not paths.reality_server_file.is_file():
        return
    try:
        server = vpn.read_server_file(paths.reality_server_file)
    except vpn.VpnError as exc:
        raise ProvisionError(str(exc)) from exc
    database = Database(paths.db)
    with database.session() as connection:
        uuids = [key.uuid for key in vpn.list_keys(connection)]
    _write_file(paths.reality_config_file, vpn.render_xray_config(server, uuids), *_FILE_REALITY_CONFIG)
    with suppress(PermissionError):
        # ``_write_file`` normalises the directory to 0755; the Reality tree is
        # group-readable only.
        paths.reality_dir.chmod(0o750)


def _ensure_relay_secret(path: Path) -> str:
    if path.exists():
        secret = _read_text(path).strip()
        if not secret:
            raise ProvisionError(f"relay secret file is empty: {path}")
        return secret
    secret = secrets.token_hex(32)
    _write_file(path, secret, *_FILE_SECRET, newline=False)
    return secret


def _existing_api_keys(config_path: Path, token_hashes: set[str]) -> list[str]:
    """Carry client keys over from the previous relay config, matching DB hashes."""
    if not config_path.exists():
        return []
    try:
        document = yaml.safe_load(_read_text(config_path))
    except yaml.YAMLError as exc:
        raise ProvisionError(f"relay config is not valid YAML: {config_path}") from exc
    if not isinstance(document, dict):
        raise ProvisionError(f"relay config is empty or invalid: {config_path}")
    access = document.get("access")
    if not isinstance(access, dict):
        return []
    keys = access.get("api-keys")
    if not isinstance(keys, list):
        return []
    return [
        key for key in keys if isinstance(key, str) and hashlib.sha256(key.encode("utf-8")).hexdigest() in token_hashes
    ]


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ProvisionError(f"could not read {path}") from exc


def _write_file(
    path: Path,
    content: str,
    mode: int,
    owner: tuple[str, str] | None,
    *,
    newline: bool = True,
) -> None:
    directory = path.parent
    _ensure_directory(directory, 0o755)
    try:
        # Stage secrets in a private directory even when the parent is traversable.
        with tempfile.TemporaryDirectory(dir=directory) as staging:
            temporary = Path(staging) / path.name
            temporary.write_text(content + ("\n" if newline else ""), encoding="utf-8")
            temporary.chmod(mode)
            if owner is not None:
                _chown_best_effort(temporary, owner)
            temporary.replace(path)
    except OSError as exc:
        raise ProvisionError(f"could not write {path}") from exc


def _ensure_directory(path: Path, mode: int, owner: tuple[str, str] | None = None) -> None:
    try:
        path.mkdir(parents=True, exist_ok=True)
        with suppress(PermissionError):
            path.chmod(mode)
    except OSError as exc:
        raise ProvisionError(f"could not create directory {path}") from exc
    if owner is not None:
        _chown_best_effort(path, owner)


def _chown_best_effort(path: Path, owner: tuple[str, str]) -> None:
    if os.geteuid() != 0:
        return
    try:
        uid = pwd.getpwnam(owner[0]).pw_uid
        gid = grp.getgrnam(owner[1]).gr_gid
    except KeyError:
        return
    with suppress(PermissionError):
        os.chown(path, uid, gid)
