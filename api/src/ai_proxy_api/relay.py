"""CLIProxyAPI management client.

Talks to the two local relay instances over loopback with the management secret
from the root-only key file. Only the endpoints the panel needs are wrapped:
OAuth sign-in, credentials, and client API keys. Response shapes were verified
against CLIProxyAPI 8.1.8 (``/v8/management``).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx

from .provider_usage import Usage, parse_usage
from .relay_access import empty_provider_key

RELAY_PROVIDERS: dict[str, str] = {"anthropic": "claude", "openai": "codex"}

OAUTH_AUTH_URL = "/v8/management/oauth/auth-url"
OAUTH_STATUS = "/v8/management/oauth/status"
CREDENTIALS = "/v8/management/credentials"
API_KEYS = "/v8/management/config/access/api-keys"
CONFIG_ROOT = "/v8/management/config"
CONFLICT_STATUSES = frozenset({409, 412})


class RelayError(RuntimeError):
    """The relay is unavailable or answered something unexpected."""


def relay_provider(provider: str) -> str:
    """Map a panel provider to the relay provider name."""
    try:
        return RELAY_PROVIDERS[provider]
    except KeyError as exc:
        raise RelayError(f"unknown provider: {provider}") from exc


@dataclass(frozen=True)
class Credential:
    id: str
    name: str
    provider: str
    status: str
    status_message: str | None
    unavailable: bool
    requires_sign_in: bool
    email: str | None
    plan: str | None
    usage: Usage = field(default_factory=Usage)
    auth_index: str = ""
    account_id: str = ""


@dataclass(frozen=True)
class OAuthStart:
    url: str
    state: str


@dataclass(frozen=True)
class OAuthStatus:
    status: str
    message: str | None = None
    credential_id: str | None = None


class _RelayConflict(RelayError):
    """A conditional api-keys write lost a race."""


class RelayClient:
    """A management client for one relay instance."""

    def __init__(
        self,
        base_url: str,
        secret: str,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 10.0,
    ) -> None:
        if not secret.strip():
            raise RelayError("relay management secret is empty")
        self._empty_key = empty_provider_key(secret)
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {secret.strip()}"},
            timeout=timeout,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> RelayClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # -- OAuth ---------------------------------------------------------

    def oauth_start(self, provider: str, *, name: str | None = None) -> OAuthStart:
        body: dict[str, Any] = {"provider": relay_provider(provider)}
        if name:
            body["name"] = name
        response = self._request("POST", OAUTH_AUTH_URL, params={"is_webui": "1"}, json=body)
        _ensure_success(response, "start OAuth sign-in")
        payload = _decode_object(response)
        url = _as_str(payload.get("url"))
        state = _as_str(payload.get("state"))
        parsed_url = urlsplit(url)
        if (
            payload.get("status") != "ok"
            or not state
            or parsed_url.scheme != "https"
            or not parsed_url.netloc
            or any(character in url for character in "\r\n")
        ):
            raise RelayError("relay did not return a sign-in link")
        return OAuthStart(url=url, state=state)

    def oauth_status(self, state: str) -> OAuthStatus:
        response = self._request("GET", OAUTH_STATUS, params={"state": state})
        _ensure_success(response, "read OAuth state")
        payload = _decode_object(response)
        status = _as_str(payload.get("status"))
        if status == "wait":
            return OAuthStatus(status="pending")
        if status == "ok":
            return OAuthStatus(status="done", credential_id=_as_str(payload.get("auth_id")) or None)
        message = _as_str(payload.get("error")) or "Sign-in failed"
        return OAuthStatus(status="error", message=message)

    # -- Credentials ---------------------------------------------------

    def list_credentials(self) -> list[Credential]:
        response = self._request("GET", CREDENTIALS)
        _ensure_success(response, "read relay credentials")
        payload = _decode_object(response)
        files = payload.get("files")
        if not isinstance(files, list):
            raise RelayError("relay returned an unexpected credentials payload")
        credentials: list[Credential] = []
        for entry in files:
            if not isinstance(entry, dict):
                continue
            provider = _as_str(entry.get("provider")) or _as_str(entry.get("type"))
            name = _as_str(entry.get("name")) or _as_str(entry.get("id"))
            if not provider or not name:
                continue
            identity = entry.get("id_token")
            identity = identity if isinstance(identity, dict) else {}
            credentials.append(
                Credential(
                    id=_as_str(entry.get("id")) or name,
                    name=name,
                    provider=provider,
                    status=_as_str(entry.get("status")) or "unknown",
                    status_message=_as_str(entry.get("status_message")) or None,
                    unavailable=_as_bool(entry.get("unavailable")),
                    requires_sign_in=_as_bool(entry.get("requires_sign_in")),
                    email=_as_str(entry.get("email")) or None,
                    plan=_as_str(identity.get("plan_type")) or None,
                    account_id=_as_str(identity.get("chatgpt_account_id")),
                    auth_index=_as_str(entry.get("auth_index")),
                    usage=parse_usage(provider, entry.get("quota")),
                )
            )
        return credentials

    def entitlement(self, credential: Credential, *, models: bool = False) -> dict[str, Any]:
        """The management relay substitutes OAuth on its side, only at fixed provider URLs."""
        headers = {"Authorization": "Bearer $TOKEN$", "Accept": "application/json"}
        if credential.provider == "codex":
            if credential.account_id:
                headers["ChatGPT-Account-Id"] = credential.account_id
            headers.update({"Originator": "codex_cli_rs", "User-Agent": "codex_cli_rs/0.169.0"})
            path = "codex/models?client_version=0.169.0" if models else "wham/usage"
            url = f"https://chatgpt.com/backend-api/{path}"
        elif credential.provider == "claude" and not models:
            url = "https://api.anthropic.com/api/oauth/profile"
            headers["anthropic-beta"] = "oauth-2025-04-20"
        else:
            raise RelayError("unsupported provider metadata")
        response = self._request(
            "POST",
            "/v8/management/requests/api-call",
            json={
                "auth_index": credential.auth_index,
                "method": "GET",
                "url": url,
                "header": headers,
            },
        )
        _ensure_success(response, "check entitlement")
        envelope = _decode_object(response)
        if envelope.get("status_code") != 200 or not isinstance(envelope.get("body"), str):
            raise RelayError("provider metadata unavailable")
        try:
            data = json.loads(envelope["body"])
        except ValueError as exc:
            raise RelayError("invalid provider metadata") from exc
        if not isinstance(data, dict):
            raise RelayError("invalid provider metadata")
        return data

    def refresh_credential(self, credential: Credential) -> None:
        response = self._request(
            "POST",
            CREDENTIALS + "/refresh",
            json={
                "name": credential.name,
                "auth_index": credential.auth_index,
            },
        )
        if not response.is_success or _decode_object(response).get("ok") is not True:
            raise RelayError("credential refresh failed")

    def refresh_models(self) -> None:
        response = self._request("POST", "/v8/management/models/refresh")
        if not response.is_success or _decode_object(response).get("ok") is not True:
            raise RelayError("model refresh failed")

    def delete_credential(self, name: str) -> None:
        response = self._request("DELETE", CREDENTIALS, params={"name": name})
        if response.status_code == 404:
            # Already gone: disconnect is idempotent.
            return
        _ensure_success(response, "delete relay credential")

    # -- Client API keys -----------------------------------------------

    def add_api_key(self, key: str) -> None:
        self._mutate_api_keys(lambda keys: keys if key in keys else [*keys, key])

    def remove_api_keys_by_hashes(self, token_hashes: Collection[str]) -> int:
        """Remove every relay key whose SHA-256 is in ``token_hashes``; returns the count."""
        removed: list[int] = []

        def mutate(keys: list[str]) -> list[str]:
            kept = [key for key in keys if hashlib.sha256(key.encode("utf-8")).hexdigest() not in token_hashes]
            removed.append(len(keys) - len(kept))
            return kept

        self._mutate_api_keys(mutate)
        return removed[-1] if removed else 0

    def replace_api_key(self, old_hash: str, new_key: str) -> str | None:
        """Replace a hashed key and return its previous plaintext for rollback."""
        previous: list[str | None] = []

        def mutate(keys: list[str]) -> list[str]:
            old_key = next(
                (key for key in keys if hashlib.sha256(key.encode("utf-8")).hexdigest() == old_hash),
                None,
            )
            previous.append(old_key)
            result = [new_key if hashlib.sha256(key.encode("utf-8")).hexdigest() == old_hash else key for key in keys]
            if new_key not in result:
                result.append(new_key)
            return result

        self._mutate_api_keys(mutate)
        return previous[-1] if previous else None

    def get_api_keys(self) -> tuple[list[str], str | None]:
        response = self._request("GET", API_KEYS)
        if response.status_code == 404:
            keys, etag = self._read_api_keys_from_root()
        else:
            _ensure_success(response, "read client keys")
            payload = _decode_json(response)
            if isinstance(payload, dict):
                payload = payload.get("api-keys")
            keys, etag = _string_list(payload), response.headers.get("ETag")
        return [key for key in keys if key != self._empty_key], etag

    def _read_api_keys_from_root(self) -> tuple[list[str], str | None]:
        response = self._request("GET", CONFIG_ROOT)
        _ensure_success(response, "read relay config")
        payload = _decode_object(response)
        access = payload.get("access")
        keys: list[str] = []
        if isinstance(access, dict):
            keys = _string_list(access.get("api-keys"))
        return keys, response.headers.get("ETag")

    def _mutate_api_keys(self, mutator: Callable[[list[str]], list[str]]) -> None:
        keys, etag = self.get_api_keys()
        updated = mutator(list(keys))
        if updated == keys:
            return
        try:
            self._patch_api_keys(updated, etag)
        except _RelayConflict:
            # Another writer saved between our read and write. Re-read once,
            # re-apply the mutation and try again; a second conflict is fatal.
            keys, etag = self.get_api_keys()
            self._patch_api_keys(mutator(list(keys)), etag)

    def _patch_api_keys(self, keys: list[str], etag: str | None) -> None:
        headers = {"If-Match": etag} if etag else {}
        response = self._request("PATCH", API_KEYS, json=keys or [self._empty_key], headers=headers)
        if response.status_code in CONFLICT_STATUSES:
            raise _RelayConflict("relay client-key list changed during the update")
        _ensure_success(response, "update client keys")

    # -- Plumbing ------------------------------------------------------

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            return self._client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise RelayError(f"relay request failed: {type(exc).__name__}") from exc


def _ensure_success(response: httpx.Response, action: str) -> None:
    if response.status_code < 400:
        return
    message = _relay_error_message(response)
    detail = f": {message}" if message else ""
    raise RelayError(f"could not {action} (HTTP {response.status_code}){detail}")


def _relay_error_message(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return ""
    if isinstance(payload, dict):
        return _as_str(payload.get("error")) or _as_str(payload.get("message"))
    return ""


def _decode_json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError as exc:
        raise RelayError("relay returned invalid JSON") from exc


def _decode_object(response: httpx.Response) -> dict[str, Any]:
    payload = _decode_json(response)
    if not isinstance(payload, dict):
        raise RelayError("relay returned an unexpected JSON payload")
    return payload


def _as_str(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _as_bool(value: object) -> bool:
    return value is True


def _string_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]
