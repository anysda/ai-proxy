"""Optional Authentik OIDC sign-in for the panel.

The module owns the ``oidc.yaml`` contract, discovery and the callback exchange,
and the single-use login state. The API reads the configuration once at start:
an absent file keeps the password flow, an invalid file stops the process. A
callback that cannot be accepted raises :class:`OidcFlowError` carrying the error
code the login page understands.
"""

from __future__ import annotations

import secrets
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import cast
from urllib.parse import urlencode

import httpx
import yaml

from . import auth
from .db import Database
from .settings import SettingsError

LABEL = "OIDC"
LOGIN_STATE_TTL = timedelta(minutes=5)
LOGIN_STATE_BYTES = 32
SCOPE = "openid profile email"
HTTP_TIMEOUT_SECONDS = 10.0
SSO_FAILED = "sso_failed"
SSO_NOT_ALLOWED = "sso_not_allowed"
DISCOVERY_ENDPOINTS = ("authorization_endpoint", "token_endpoint", "userinfo_endpoint")


class OidcConfigError(SettingsError):
    """The OIDC configuration is present but unusable; the API refuses to start."""


class OidcFlowError(RuntimeError):
    """A sign-in step failed or the account is not allowed; ``code`` is the redirect code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class OidcConfig:
    """The validated OIDC configuration."""

    issuer: str
    client_id: str
    client_secret: str
    redirect_url: str
    allowed_subs: tuple[str, ...]


def load_config(path: Path) -> OidcConfig | None:
    """Return the parsed configuration, or ``None`` when the panel keeps its password."""
    if not path.is_file():
        return None
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise OidcConfigError(f"cannot read the OIDC config {path}") from exc
    except yaml.YAMLError as exc:
        raise OidcConfigError(f"the OIDC config {path} is not valid YAML") from exc
    if not isinstance(document, dict):
        raise OidcConfigError(f"the OIDC config {path} must be a mapping")

    issuer = _required_text(document, "issuer", path)
    if not issuer.startswith("https://"):
        raise OidcConfigError(f"the OIDC config {path}: issuer must be an https URL")
    client_id = _required_text(document, "client_id", path)
    client_secret = _required_text(document, "client_secret", path)
    redirect_url = _required_text(document, "redirect_url", path)
    if not redirect_url.startswith("https://"):
        raise OidcConfigError(f"the OIDC config {path}: redirect_url must be an https URL")

    allowed = document.get("allowed_subs")
    if not isinstance(allowed, list):
        raise OidcConfigError(f"the OIDC config {path}: allowed_subs must be a list of sub values")
    allowed_subs = tuple(item.strip() for item in allowed if isinstance(item, str) and item.strip())
    if not allowed_subs or len(allowed_subs) != len(allowed):
        raise OidcConfigError(f"the OIDC config {path}: allowed_subs must be a non-empty list of sub values")
    return OidcConfig(
        issuer=issuer,
        client_id=client_id,
        client_secret=client_secret,
        redirect_url=redirect_url,
        allowed_subs=allowed_subs,
    )


def _required_text(document: Mapping[object, object], key: str, path: Path) -> str:
    value = document.get(key)
    if not isinstance(value, str) or not value.strip():
        raise OidcConfigError(f"the OIDC config {path}: {key} must be a non-empty string")
    return value.strip()


class OidcService:
    """Sign-in through the provider: state, code exchange, userinfo, panel session."""

    def __init__(self, config: OidcConfig | None, database: Database, *, http: httpx.Client | None = None) -> None:
        self._config = config
        self._database = database
        self._http = http if http is not None else httpx.Client(timeout=HTTP_TIMEOUT_SECONDS, follow_redirects=False)
        self._endpoints: dict[str, str] | None = None

    @property
    def enabled(self) -> bool:
        return self._config is not None

    def close(self) -> None:
        self._http.close()

    def start(self, *, now: datetime | None = None) -> str:
        """Register a single-use state and return the provider authorization URL."""
        config = self._require_config()
        endpoints = self._discover(config)
        state = secrets.token_urlsafe(LOGIN_STATE_BYTES)
        moment = auth.utc_now() if now is None else now
        with self._database.session() as connection:
            connection.execute(
                "DELETE FROM oidc_login_state WHERE created_at <= ?",
                (auth.format_timestamp(moment - LOGIN_STATE_TTL),),
            )
            connection.execute(
                "INSERT INTO oidc_login_state (state_hash, created_at) VALUES (?, ?)",
                (auth.hash_token(state), auth.format_timestamp(moment)),
            )
        query = urlencode(
            {
                "response_type": "code",
                "client_id": config.client_id,
                "redirect_uri": config.redirect_url,
                "scope": SCOPE,
                "state": state,
            }
        )
        return f"{endpoints['authorization_endpoint']}?{query}"

    def finish(self, code: str, state: str, *, ip: str, user_agent: str, now: datetime | None = None) -> str:
        """Consume the state, verify the account and return a panel session token."""
        config = self._require_config()
        if not code or not state:
            raise OidcFlowError(SSO_FAILED)
        moment = auth.utc_now() if now is None else now
        with self._database.session() as connection:
            accepted = _consume_state(connection, state, moment)
        if not accepted:
            raise OidcFlowError(SSO_FAILED)
        endpoints = self._discover(config)
        access_token = self._exchange_code(endpoints["token_endpoint"], code)
        sub = self._fetch_sub(endpoints["userinfo_endpoint"], access_token)
        if sub not in config.allowed_subs:
            raise OidcFlowError(SSO_NOT_ALLOWED)
        with self._database.session() as connection:
            return auth.create_session(connection, now=auth.utc_now(), ip=ip, user_agent=user_agent)

    def _require_config(self) -> OidcConfig:
        if self._config is None:
            raise OidcFlowError(SSO_FAILED)
        return self._config

    def _discover(self, config: OidcConfig) -> dict[str, str]:
        if self._endpoints is not None:
            return self._endpoints
        url = f"{config.issuer.rstrip('/')}/.well-known/openid-configuration"
        try:
            response = self._http.get(url, headers={"Accept": "application/json"})
            response.raise_for_status()
            document = _json_object(response)
            issuer = document.get("issuer")
            if not isinstance(issuer, str) or issuer.rstrip("/") != config.issuer.rstrip("/"):
                raise OidcFlowError(SSO_FAILED)
            endpoints = {name: _https_endpoint(document, name) for name in DISCOVERY_ENDPOINTS}
        except (httpx.HTTPError, ValueError) as exc:
            raise OidcFlowError(SSO_FAILED) from exc
        self._endpoints = endpoints
        return endpoints

    def _exchange_code(self, endpoint: str, code: str) -> str:
        config = self._require_config()
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": config.redirect_url,
            "client_id": config.client_id,
            "client_secret": config.client_secret,
        }
        try:
            response = self._http.post(endpoint, data=data, headers={"Accept": "application/json"})
            response.raise_for_status()
            access_token = _json_object(response).get("access_token")
        except (httpx.HTTPError, ValueError) as exc:
            raise OidcFlowError(SSO_FAILED) from exc
        if not isinstance(access_token, str) or not access_token:
            raise OidcFlowError(SSO_FAILED)
        return access_token

    def _fetch_sub(self, endpoint: str, access_token: str) -> str:
        try:
            response = self._http.get(endpoint, headers={"Authorization": f"Bearer {access_token}"})
            response.raise_for_status()
            sub = _json_object(response).get("sub")
        except (httpx.HTTPError, ValueError) as exc:
            raise OidcFlowError(SSO_FAILED) from exc
        if not isinstance(sub, str) or not sub:
            raise OidcFlowError(SSO_FAILED)
        return sub


def _json_object(response: httpx.Response) -> Mapping[str, object]:
    document = response.json()
    if not isinstance(document, dict):
        raise ValueError("response is not a JSON object")
    return cast(Mapping[str, object], document)


def _https_endpoint(document: Mapping[str, object], name: str) -> str:
    value = document.get(name)
    if not isinstance(value, str) or not value.startswith("https://"):
        raise ValueError(f"discovery document has no https {name}")
    return value


def _consume_state(connection: sqlite3.Connection, state: str, now: datetime) -> bool:
    """Delete the state row and report whether it was younger than the TTL."""
    state_hash = auth.hash_token(state)
    row = connection.execute("SELECT created_at FROM oidc_login_state WHERE state_hash = ?", (state_hash,)).fetchone()
    if row is None:
        return False
    connection.execute("DELETE FROM oidc_login_state WHERE state_hash = ?", (state_hash,))
    return str(row["created_at"]) > auth.format_timestamp(now - LOGIN_STATE_TTL)
