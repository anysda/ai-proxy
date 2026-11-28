"""Process settings and installed-tree paths, read from the environment.

Two frozen dataclasses live here:

* :class:`Settings` - everything ``serve`` needs (contract "API settings").
* :class:`InstallPaths` - files and directories ``init`` renders and the
  installer later consumes. ``init`` reads machine facts from its own
  environment (``AI_PROXY_IP``, ``AI_PROXY_ETC``, ``AI_PROXY_DATA``,
  ``AI_PROXY_OPT``, ``AI_PROXY_DB``).
"""

from __future__ import annotations

import ipaddress
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

PROVIDERS: tuple[str, str] = ("anthropic", "openai")

DEFAULT_DB = Path("/var/lib/ai-proxy/panel.db")
DEFAULT_ETC = Path("/etc/ai-proxy")
DEFAULT_DATA = Path("/var/lib/ai-proxy")
OPENAI_CATALOG = Path("relay/openai-models.json")
DEFAULT_OPT = Path("/opt/ai-proxy")
# Absent file means the panel keeps the password flow; a present file switches
# sign-in to the OIDC provider.
DEFAULT_OIDC_CONFIG = Path("/etc/ai-proxy/oidc.yaml")
# The Reality server tree: the installer writes server.json, the API renders
# config.json from it and the current client UUIDs.
DEFAULT_REALITY_DIR = Path("/etc/ai-proxy/reality")
DEFAULT_REALITY_UNIT = "ai-proxy-reality"
# The panel and the remote browser stream share one Caddy site on this port;
# TCP 443 belongs to the Xray Reality inbound.
PANEL_PORT = 8443
REALITY_PORT = 443

RELAY_PORTS: dict[str, int] = {"anthropic": 8317, "openai": 8318}

COOKIE_SECURE_DEFAULT = "1"
BROWSER_IDLE_SECONDS_DEFAULT = 300
BROWSER_PORT_DEFAULT = 8444
BROWSER_CDP_URL_DEFAULT = "http://127.0.0.1:9222"
API_HOST_DEFAULT = "127.0.0.1"
API_PORT_DEFAULT = 8090
LOG_LEVEL_DEFAULT = "info"


class SettingsError(ValueError):
    """Raised when the environment cannot produce usable settings."""


def _env(env: Mapping[str, str], name: str, default: str = "") -> str:
    return env.get(name, default).strip()


def validate_ipv4(value: str) -> str:
    """Return ``value`` when it is a public IPv4 address, raise otherwise."""
    try:
        address = ipaddress.IPv4Address(value)
    except ValueError as exc:
        raise SettingsError(f"AI_PROXY_IP is not a valid IPv4 address: {value!r}") from exc
    if address.is_loopback:
        return value
    if address.is_unspecified or address.is_multicast or address.is_reserved:
        raise SettingsError(f"AI_PROXY_IP must be a public IPv4 address: {value!r}")
    return value


@dataclass(frozen=True)
class Settings:
    """Runtime settings for the panel API, read once at process start."""

    ip: str
    panel_origin: str
    allowed_hosts: tuple[str, ...]
    db_path: Path
    cookie_secure: bool
    stream_url: str
    claude_relay_url: str
    claude_secret_file: Path
    openai_relay_url: str
    openai_secret_file: Path
    browser_unit: str
    browser_port: int
    browser_url_file: Path
    browser_idle_seconds: int
    log_level: str
    host: str = API_HOST_DEFAULT
    port: int = API_PORT_DEFAULT
    cdp_url: str = BROWSER_CDP_URL_DEFAULT
    oidc_config: Path = DEFAULT_OIDC_CONFIG
    reality_dir: Path = DEFAULT_REALITY_DIR
    reality_unit: str = DEFAULT_REALITY_UNIT
    reality_port: int = REALITY_PORT
    openai_catalog: Path = DEFAULT_DATA / OPENAI_CATALOG

    @property
    def reality_server_file(self) -> Path:
        return self.reality_dir / "server.json"

    @property
    def reality_config_file(self) -> Path:
        return self.reality_dir / "config.json"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        source = os.environ if env is None else env
        ip = _env(source, "AI_PROXY_IP")
        if not ip:
            raise SettingsError("AI_PROXY_IP is required")
        validate_ipv4(ip)
        panel_origin = _env(source, "AI_PROXY_PANEL_ORIGIN", f"https://{ip}:{PANEL_PORT}")
        hosts_default = f"{ip},{ip}:{PANEL_PORT}"
        allowed_hosts = _parse_hosts(_env(source, "AI_PROXY_ALLOWED_HOSTS", hosts_default))
        cookie_secure = _parse_bool(
            _env(source, "AI_PROXY_COOKIE_SECURE", COOKIE_SECURE_DEFAULT),
            "AI_PROXY_COOKIE_SECURE",
        )
        browser_url_file = Path(_env(source, "AI_PROXY_BROWSER_URL_FILE", str(DEFAULT_DATA / "browser-url")))
        return cls(
            ip=ip,
            openai_catalog=Path(_env(source, "AI_PROXY_DATA", str(browser_url_file.parent))) / OPENAI_CATALOG,
            panel_origin=panel_origin,
            allowed_hosts=allowed_hosts,
            db_path=Path(_env(source, "AI_PROXY_DB", str(DEFAULT_DB))),
            cookie_secure=cookie_secure,
            stream_url=_env(source, "AI_PROXY_STREAM_URL", f"https://{ip}:{PANEL_PORT}/websockify"),
            claude_relay_url=_env(source, "AI_PROXY_CLAUDE_RELAY_URL", "http://127.0.0.1:8317"),
            claude_secret_file=Path(
                _env(source, "AI_PROXY_CLAUDE_SECRET_FILE", "/var/lib/ai-proxy/secrets/relay-claude.key"),
            ),
            openai_relay_url=_env(source, "AI_PROXY_OPENAI_RELAY_URL", "http://127.0.0.1:8318"),
            openai_secret_file=Path(
                _env(source, "AI_PROXY_OPENAI_SECRET_FILE", "/var/lib/ai-proxy/secrets/relay-openai.key"),
            ),
            browser_unit=_env(source, "AI_PROXY_BROWSER_UNIT", "ai-proxy-browser"),
            browser_port=_parse_int(
                _env(source, "AI_PROXY_BROWSER_PORT", str(BROWSER_PORT_DEFAULT)),
                "AI_PROXY_BROWSER_PORT",
            ),
            browser_url_file=browser_url_file,
            browser_idle_seconds=_parse_int(
                _env(source, "AI_PROXY_BROWSER_IDLE_SECONDS", str(BROWSER_IDLE_SECONDS_DEFAULT)),
                "AI_PROXY_BROWSER_IDLE_SECONDS",
            ),
            log_level=_env(source, "AI_PROXY_LOG_LEVEL", LOG_LEVEL_DEFAULT).lower(),
            host=_env(source, "AI_PROXY_HOST", API_HOST_DEFAULT),
            port=_parse_int(_env(source, "AI_PROXY_PORT", str(API_PORT_DEFAULT)), "AI_PROXY_PORT"),
            cdp_url=_env(source, "AI_PROXY_BROWSER_CDP_URL", BROWSER_CDP_URL_DEFAULT),
            oidc_config=Path(_env(source, "AI_PROXY_OIDC_CONFIG", str(DEFAULT_OIDC_CONFIG))),
            reality_dir=Path(_env(source, "AI_PROXY_REALITY_DIR", str(DEFAULT_REALITY_DIR))),
            reality_unit=_env(source, "AI_PROXY_REALITY_UNIT", DEFAULT_REALITY_UNIT),
        )

    def relay_url(self, provider: str) -> str:
        return self.claude_relay_url if provider == "anthropic" else self.openai_relay_url

    def relay_secret_file(self, provider: str) -> Path:
        return self.claude_secret_file if provider == "anthropic" else self.openai_secret_file

    @property
    def browser_action_file(self) -> Path:
        return self.browser_url_file.with_name("browser-action")

    def endpoint(self, provider: str) -> str:
        path = "openai/v1" if provider == "openai" else provider
        return f"{self.panel_origin}/{path}"


@dataclass(frozen=True)
class InstallPaths:
    """Files and directories of one installation."""

    ip: str
    etc: Path
    data: Path
    opt: Path
    db: Path
    # Custom paths are for tests; an installation keeps both files under ``etc``.
    oidc_config: Path | None = None
    # Absent when the paths were built by hand (diagnostics then skip the
    # Reality checks); ``from_env`` always names the installed tree.
    reality_dir: Path | None = None

    @property
    def oidc_path(self) -> Path:
        return self.etc / "oidc.yaml" if self.oidc_config is None else self.oidc_config

    @property
    def reality_server_file(self) -> Path:
        directory = self.reality_dir if self.reality_dir is not None else self.etc / "reality"
        return directory / "server.json"

    @property
    def reality_config_file(self) -> Path:
        directory = self.reality_dir if self.reality_dir is not None else self.etc / "reality"
        return directory / "config.json"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None, *, require_ip: bool = False) -> InstallPaths:
        source = os.environ if env is None else env
        ip = _env(source, "AI_PROXY_IP")
        if require_ip:
            if not ip:
                raise SettingsError("AI_PROXY_IP is required")
            validate_ipv4(ip)
        etc = Path(_env(source, "AI_PROXY_ETC", str(DEFAULT_ETC)))
        data = Path(_env(source, "AI_PROXY_DATA", str(DEFAULT_DATA)))
        opt = Path(_env(source, "AI_PROXY_OPT", str(DEFAULT_OPT)))
        db = Path(_env(source, "AI_PROXY_DB", str(data / "panel.db")))
        oidc_config = Path(_env(source, "AI_PROXY_OIDC_CONFIG", str(etc / "oidc.yaml")))
        reality_dir = Path(_env(source, "AI_PROXY_REALITY_DIR", str(etc / "reality")))
        return cls(
            ip=ip,
            etc=etc,
            data=data,
            opt=opt,
            db=db,
            oidc_config=oidc_config,
            reality_dir=reality_dir,
        )

    @property
    def caddyfile(self) -> Path:
        return self.etc / "Caddyfile"

    @property
    def api_env(self) -> Path:
        return self.etc / "api.env"

    @property
    def browser_env(self) -> Path:
        return self.etc / "browser.env"

    @property
    def relay_dir(self) -> Path:
        return self.etc / "relay"

    def relay_config(self, provider: str) -> Path:
        return self.relay_dir / f"{_relay_name(provider)}.yaml"

    @property
    def secrets_dir(self) -> Path:
        return self.data / "secrets"

    def relay_secret_file(self, provider: str) -> Path:
        return self.secrets_dir / f"relay-{_relay_name(provider)}.key"

    def relay_auth_dir(self, provider: str) -> Path:
        return self.data / "relay" / _relay_name(provider) / "auths"

    @property
    def web_dir(self) -> Path:
        return self.opt / "web"

    @property
    def browser_dir(self) -> Path:
        return self.data / "browser"

    @property
    def browser_url_file(self) -> Path:
        # Root-owned data dir, not the browser home: the API unit runs without
        # CAP_DAC_OVERRIDE and cannot write inside the browser-owned home.
        return self.data / "browser-url"

    @property
    def browser_action_file(self) -> Path:
        return self.data / "browser-action"

    @property
    def snapshots_dir(self) -> Path:
        return self.data / "snapshots"

    @property
    def caddy_data_dir(self) -> Path:
        return self.data / "caddy"

    def relay_port(self, provider: str) -> int:
        return RELAY_PORTS[provider]

    def panel_origin(self) -> str:
        return f"https://{self.ip}:{PANEL_PORT}"


def _relay_name(provider: str) -> str:
    return "claude" if provider == "anthropic" else "openai"


def _parse_hosts(raw: str) -> tuple[str, ...]:
    hosts = tuple(part.strip() for part in raw.split(",") if part.strip())
    if not hosts:
        raise SettingsError("AI_PROXY_ALLOWED_HOSTS must contain at least one host")
    return hosts


def _parse_bool(raw: str, name: str) -> bool:
    if raw in ("1", "true", "True", "yes"):
        return True
    if raw in ("0", "false", "False", "no"):
        return False
    raise SettingsError(f"{name} must be 0 or 1")


def _parse_int(raw: str, name: str) -> int:
    try:
        return int(raw)
    except ValueError as exc:
        raise SettingsError(f"{name} must be an integer") from exc
