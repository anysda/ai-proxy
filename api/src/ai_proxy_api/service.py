"""Business logic for the panel API.

Routes stay thin: every operation the panel performs is implemented here, so
the same rules (limits, label validation, relay side effects, account state
mapping) are testable without HTTP.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import timedelta

from . import auth, store
from .browser import (
    BROWSER_START_URL,
    BrowserError,
    BrowserManager,
    InvalidTab,
    InvalidUrl,
    TabsView,
    validate_tab_id,
    validate_url,
)
from .cdp import PageAction
from .db import Database
from .provider_usage import Usage
from .relay import Credential, RelayClient, RelayError, relay_provider
from .settings import PROVIDERS, Settings

LOGGER = logging.getLogger("ai_proxy_api.service")
LABEL_MAX_LENGTH = 40
LABEL_PATTERN = re.compile(rf"[A-Za-z\u0400-\u0481\u048a-\u052f0-9 ._-]{{1,{LABEL_MAX_LENGTH}}}")
LIMIT_REACHED = "Limit reached (10)"
OAUTH_LIFETIME = timedelta(minutes=5)
LINK_EXPIRED = "Link expired, start again"
BROWSER_NOT_RUNNING = "Start the browser first."
BROWSER_FAILED = "The browser could not be updated."
_PASSWORD_LOCK = threading.Lock()


class ServiceError(RuntimeError):
    """An expected failure that maps to a panel error response."""

    def __init__(self, status_code: int, error: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error = error
        self.message = message


@dataclass(frozen=True)
class LoginOutcome:
    status: str
    token: str | None = None


def authenticate(
    database: Database,
    password: str,
    *,
    ip: str,
    user_agent: str,
) -> LoginOutcome:
    """Check the panel password, updating the login-attempt window."""
    now = auth.utc_now()
    with _PASSWORD_LOCK, database.session() as connection:
        auth.purge_expired_sessions(connection, now)
        if auth.login_blocked(connection, ip, now):
            return LoginOutcome(status="blocked")
        password_hash = auth.get_password_hash(connection)
        if password_hash is None or not auth.verify_password(password_hash, password):
            auth.record_login_failure(connection, ip, now)
            if auth.login_blocked(connection, ip, now):
                return LoginOutcome(status="blocked")
            return LoginOutcome(status="wrong")
        auth.clear_login_failures(connection, ip)
        token = auth.create_session(connection, now=now, ip=ip, user_agent=user_agent)
        return LoginOutcome(status="ok", token=token)


def change_password(
    database: Database,
    current_token: str,
    *,
    ip: str,
    current_password: str,
    new_password: str,
) -> LoginOutcome:
    """Change the password atomically and retain only the current session."""
    now = auth.utc_now()
    with _PASSWORD_LOCK, database.session() as connection:
        if auth.login_blocked(connection, ip, now):
            return LoginOutcome(status="blocked")
        if not auth.session_valid(connection, current_token, now):
            return LoginOutcome(status="unauthorized")
        problems = auth.password_problems(new_password)
        if problems:
            raise ServiceError(400, "invalid_password", " ".join(problems))
        password_hash = auth.get_password_hash(connection)
        if password_hash is None or not auth.verify_password(password_hash, current_password):
            auth.record_login_failure(connection, ip, now)
            status = "blocked" if auth.login_blocked(connection, ip, now) else "wrong"
            return LoginOutcome(status=status)
        auth.set_password_hash(connection, auth.hash_password(new_password), now)
        auth.delete_other_sessions(connection, current_token)
        auth.clear_login_failures(connection, ip)
        return LoginOutcome(status="ok")


def validate_label(label: str) -> str:
    """Validate an object label and return it unchanged."""
    if not label:
        raise ServiceError(400, "invalid_name", "Name must not be empty.")
    if label != label.strip():
        raise ServiceError(400, "invalid_name", "Name must not start or end with a space.")
    if not LABEL_PATTERN.fullmatch(label):
        raise ServiceError(
            400,
            "invalid_name",
            f"Name must be 1-{LABEL_MAX_LENGTH} characters: Latin or Cyrillic letters, "
            "digits, spaces, '-', '_' and '.'.",
        )
    return label


class ProviderService:
    """Accounts, client tokens, OAuth sign-in and the browser unit."""

    def __init__(
        self,
        settings: Settings,
        database: Database,
        relay_factory: Callable[[str], RelayClient],
        browser: BrowserManager,
    ) -> None:
        self._settings = settings
        self._database = database
        self._relay_factory = relay_factory
        self._browser = browser
        self._oauth_start_lock = threading.Lock()

    # -- Reads ---------------------------------------------------------

    def provider_view(self, provider: str) -> dict[str, object]:
        """Account (refreshed from the relay) and the token list."""
        account, usage = self._refresh_account(provider)
        with self._database.session() as connection:
            tokens = store.list_tokens(connection, provider)
        return {
            "account": None if account is None else _account_payload(account),
            "tokens": [_token_payload(token) for token in tokens],
            "usage": asdict(usage),
        }

    def browser_state(self) -> dict[str, object]:
        return self._browser_payload()

    # -- OAuth ---------------------------------------------------------

    def oauth_start(self, provider: str) -> dict[str, object]:
        self._ensure_provider(provider)
        with self._oauth_start_lock:
            if self._browser.signing_in:
                raise ServiceError(409, "oauth_busy", "Another sign-in is in progress.")
            with self._database.session() as connection:
                account = store.get_account(connection, provider)
            relay_name = None if account is None else account.relay_name
            try:
                start = self._relay(provider).oauth_start(provider, name=relay_name)
            except RelayError as exc:
                raise _relay_unavailable(exc) from exc
            try:
                generation = self._browser.start_oauth(start.url, provider, start.state, OAUTH_LIFETIME.total_seconds())
            except BrowserError as exc:
                raise ServiceError(409, "browser_unavailable", "The sign-in window could not be opened.") from exc
            now = auth.utc_now()
            try:
                with self._database.session() as connection:
                    store.begin_login(connection, provider, state=start.state, ends_at=now + OAUTH_LIFETIME, now=now)
            except sqlite3.Error:
                self._browser.stop_oauth(provider, start.state)
                raise
            return {"state": start.state, "generation": generation}

    def oauth_cancel(self, provider: str, state: str) -> None:
        self._ensure_provider(provider)
        with self._database.session() as connection:
            store.clear_login(connection, provider, state)
        try:
            self._browser.stop_oauth(provider, state)
        except BrowserError as exc:
            raise _browser_unavailable(exc) from exc

    def oauth_status(self, provider: str, state: str) -> dict[str, object]:
        self._ensure_provider(provider)
        if not state:
            raise ServiceError(400, "invalid_request", "Missing state.")
        with self._database.session() as connection:
            account = store.get_account(connection, provider)
        if account is None or account.oauth_state != state:
            raise ServiceError(400, "invalid_request", "Sign-in was not started.")
        if account.login_ends_at is None or account.login_ends_at <= auth.format_timestamp(auth.utc_now()):
            return self._finish_oauth(provider, state, status="error", message=LINK_EXPIRED)
        try:
            status = self._relay(provider).oauth_status(state)
        except RelayError as exc:
            raise _relay_unavailable(exc) from exc
        if status.status == "pending":
            self._browser.touch()
            return {"status": "pending"}
        LOGGER.info("oauth status provider=%s relay_status=%s", provider, status.status)
        if status.status == "done":
            self._refresh_account(provider)
            return self._finish_oauth(provider, state, status="done")
        message = LINK_EXPIRED if "expired" in (status.message or "").lower() else "Sign-in failed."
        return self._finish_oauth(provider, state, status="error", message=message)

    def disconnect(self, provider: str) -> None:
        self._ensure_provider(provider)
        with self._database.session() as connection:
            account = store.get_account(connection, provider)
            tokens = store.list_tokens(connection, provider)
        token_hashes = {token.token_hash for token in tokens}
        try:
            relay = self._relay(provider)
            if token_hashes:
                relay.remove_api_keys_by_hashes(token_hashes)
            credential_name = None if account is None else account.relay_name
            if credential_name:
                relay.delete_credential(credential_name)
            else:
                matching = [item for item in relay.list_credentials() if item.provider == relay_provider(provider)]
                for item in matching:
                    relay.delete_credential(item.name)
        except RelayError as exc:
            raise _relay_unavailable(exc) from exc
        with self._database.session() as connection:
            store.delete_tokens_for_provider(connection, provider)
            store.delete_account(connection, provider)

    # -- Tokens --------------------------------------------------------

    def create_token(self, provider: str, label: str) -> dict[str, object]:
        self._ensure_provider(provider)
        label = validate_label(label)
        raw_token = auth.generate_client_token()
        with self._database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if store.count_tokens(connection, provider) >= store.TOKEN_LIMIT:
                raise ServiceError(409, "limit_reached", LIMIT_REACHED)
            if store.label_taken(connection, provider, label):
                raise ServiceError(409, "duplicate_name", "Name already exists")
            account = store.get_account(connection, provider)
            try:
                token = store.insert_token(
                    connection,
                    provider=provider,
                    account_id=None if account is None else account.id,
                    label=label,
                    prefix=auth.token_prefix(raw_token),
                    token_hash=auth.hash_token(raw_token),
                    now=auth.utc_now(),
                )
            except sqlite3.IntegrityError as exc:
                raise ServiceError(409, "duplicate_name", "Name already exists") from exc
        try:
            self._relay(provider).add_api_key(raw_token)
        except RelayError as exc:
            with self._database.session() as connection:
                store.delete_token_row(connection, token.id)
            try:
                self._relay(provider).remove_api_keys_by_hashes({auth.hash_token(raw_token)})
            except RelayError:
                LOGGER.error("could not roll back a relay client key after token creation failed")
            raise _relay_unavailable(exc) from exc
        return {
            "id": token.id,
            "prefix": token.prefix,
            "token": raw_token,
            "endpoint": self._settings.endpoint(provider),
        }

    def rotate_token(self, provider: str, token_id: int, new_label: str | None) -> dict[str, object]:
        self._ensure_provider(provider)
        with self._database.session() as connection:
            token = store.get_token(connection, provider, token_id)
            if token is None:
                raise ServiceError(404, "not_found", "Not found")
            label = token.label if new_label is None else validate_label(new_label)
            if store.label_taken(connection, provider, label, exclude_id=token.id):
                raise ServiceError(409, "duplicate_name", "Name already exists")
        raw_token = auth.generate_client_token()
        new_hash = auth.hash_token(raw_token)
        try:
            old_raw = self._relay(provider).replace_api_key(token.token_hash, raw_token)
        except RelayError as exc:
            raise _relay_unavailable(exc) from exc
        with self._database.session() as connection:
            try:
                rotated = store.update_token(
                    connection,
                    token.id,
                    label=label,
                    prefix=auth.token_prefix(raw_token),
                    token_hash=new_hash,
                    rotated=True,
                    now=auth.utc_now(),
                )
            except sqlite3.Error as exc:
                self._restore_rotated_token(provider, new_hash, old_raw)
                if isinstance(exc, sqlite3.IntegrityError):
                    raise ServiceError(409, "duplicate_name", "Name already exists") from exc
                raise ServiceError(409, "token_changed", "Token changed, try again") from exc
        return {
            "id": rotated.id,
            "prefix": rotated.prefix,
            "token": raw_token,
            "endpoint": self._settings.endpoint(provider),
        }

    def delete_token(self, provider: str, token_id: int) -> None:
        self._ensure_provider(provider)
        with self._database.session() as connection:
            token = store.get_token(connection, provider, token_id)
        if token is None:
            raise ServiceError(404, "not_found", "Not found")
        try:
            self._relay(provider).remove_api_keys_by_hashes({token.token_hash})
        except RelayError as exc:
            raise _relay_unavailable(exc) from exc
        with self._database.session() as connection:
            store.delete_token_row(connection, token.id)

    # -- Browser -------------------------------------------------------

    def browser_acquire(self, document_id: str) -> dict[str, object]:
        try:
            state, generation = self._browser.acquire(document_id)
        except BrowserError as exc:
            raise ServiceError(503, "browser_failed", "The browser could not be started.") from exc
        return {"state": state, "stream_url": self._settings.stream_url, "generation": generation}

    def browser_release(self, document_id: str) -> None:
        try:
            self._browser.release(document_id)
        except BrowserError as exc:
            raise ServiceError(503, "browser_failed", "The browser could not be stopped.") from exc

    def browser_start(self) -> dict[str, object]:
        # A fresh start on every call gives the page a new generation, so a
        # delayed stop beacon from a previous page cannot own this browser.
        try:
            self._browser.start(BROWSER_START_URL)
        except BrowserError as exc:
            raise ServiceError(503, "browser_failed", "The browser could not be started.") from exc
        return self._browser_payload()

    def browser_stop(self, generation: int | None = None) -> dict[str, object]:
        try:
            self._browser.stop(generation)
        except BrowserError as exc:
            raise ServiceError(503, "browser_failed", "The browser could not be stopped.") from exc
        return self._browser_payload()

    def browser_heartbeat(self) -> dict[str, object]:
        try:
            state = self._browser.status()
        except BrowserError as exc:
            raise ServiceError(503, "browser_failed", "The browser state is unavailable.") from exc
        if state in ("starting", "running"):
            self._browser.touch()
        return self._browser_payload()

    def browser_tabs(self) -> dict[str, object]:
        try:
            if self._browser.status() != "running":
                return _tabs_payload(TabsView(active=None, tabs=()))
            view = self._browser.tabs()
        except BrowserError as exc:
            raise _browser_unavailable(exc) from exc
        return _tabs_payload(view)

    def browser_tab_create(self, url: str | None) -> dict[str, object]:
        target = BROWSER_START_URL if url is None or not url.strip() else url
        return self._tab_operation(lambda: self._browser.create_tab(validate_url(target)))

    def browser_tab_activate(self, tab_id: str) -> dict[str, object]:
        return self._tab_operation(lambda: self._browser.activate_tab(validate_tab_id(tab_id)))

    def browser_tab_close(self, tab_id: str) -> dict[str, object]:
        return self._tab_operation(lambda: self._browser.close_tab(validate_tab_id(tab_id)))

    def browser_navigate(self, url: str) -> dict[str, object]:
        return self._tab_operation(lambda: self._browser.navigate(validate_url(url)))

    def browser_update_page(self, action: PageAction) -> dict[str, object]:
        return self._tab_operation(lambda: self._browser.update_active_page(action))

    # -- Internals -----------------------------------------------------

    def _refresh_account(self, provider: str) -> tuple[store.AccountRow | None, Usage]:
        self._ensure_provider(provider)
        try:
            credentials = self._relay(provider).list_credentials()
        except RelayError as exc:
            LOGGER.warning("could not refresh account state from the relay: %s", type(exc).__name__)
            with self._database.session() as connection:
                account = store.get_account(connection, provider)
                if account is None:
                    return None, Usage()
                store.upsert_account(
                    connection,
                    provider,
                    status="Error",
                    email=account.email,
                    plan=account.plan,
                    status_message="Service unavailable.",
                    relay_name=account.relay_name,
                    now=auth.utc_now(),
                )
                return store.get_account(connection, provider), Usage()
        matching = [item for item in credentials if item.provider == relay_provider(provider)]
        with self._database.session() as connection:
            account = store.get_account(connection, provider)
            if not matching:
                if account is None:
                    return None, Usage()
                store.upsert_account(
                    connection,
                    provider,
                    status="Needs sign-in",
                    email=account.email,
                    plan=account.plan,
                    status_message=None,
                    relay_name=account.relay_name,
                    now=auth.utc_now(),
                )
                return store.get_account(connection, provider), Usage()
            credential = _pick_credential(matching, None if account is None else account.relay_name)
            status, message = _account_status(credential)
            store.upsert_account(
                connection,
                provider,
                status=status,
                email=credential.email or (None if account is None else account.email),
                plan=(account.plan if account and account.relay_name == credential.name else None) or credential.plan,
                status_message=message,
                relay_name=credential.name,
                now=auth.utc_now(),
            )
            return store.get_account(connection, provider), credential.usage

    def _browser_payload(self) -> dict[str, object]:
        try:
            state = self._browser.status()
        except BrowserError as exc:
            raise ServiceError(503, "browser_failed", "The browser state is unavailable.") from exc
        return {"state": state, "stream_url": self._settings.stream_url, "generation": self._browser.generation}

    def _tab_operation(self, operation: Callable[[], TabsView]) -> dict[str, object]:
        try:
            if self._browser.status() != "running":
                raise ServiceError(409, "browser_not_running", BROWSER_NOT_RUNNING)
            view = operation()
        except InvalidUrl as exc:
            raise ServiceError(400, "invalid_url", "Invalid URL.") from exc
        except InvalidTab as exc:
            raise ServiceError(400, "invalid_tab", "Invalid tab.") from exc
        except BrowserError as exc:
            raise _browser_unavailable(exc) from exc
        return _tabs_payload(view)

    def _finish_oauth(self, provider: str, state: str, *, status: str, message: str | None = None) -> dict[str, object]:
        self.oauth_cancel(provider, state)
        payload: dict[str, object] = {"status": status}
        if message is not None:
            payload["message"] = message
        return payload

    def _relay(self, provider: str) -> RelayClient:
        return self._relay_factory(provider)

    def _ensure_provider(self, provider: str) -> None:
        if provider not in PROVIDERS:
            raise ServiceError(404, "not_found", "Not found")

    def _restore_rotated_token(self, provider: str, new_hash: str, old_raw: str | None) -> None:
        """Best effort revert of a relay key rotation whose database write failed."""
        try:
            relay = self._relay(provider)
            if old_raw is None:
                relay.remove_api_keys_by_hashes({new_hash})
            else:
                relay.replace_api_key(new_hash, old_raw)
        except RelayError:
            LOGGER.error("could not restore a relay client key after token rotation failed")


def _account_status(credential: Credential) -> tuple[str, str | None]:
    """Map a relay credential to the panel account status.

    Verified against CLIProxyAPI 8.1.8: a healthy credential is
    ``status: active`` with ``unavailable: false``; a signed-out one is
    ``unavailable: true`` with ``requires_sign_in: true`` or a token/expiry
    message.
    """
    relay_status = credential.status.strip().lower()
    message = credential.status_message
    if relay_status == "active" and not credential.unavailable:
        return "Connected", None
    lowered = (message or "").lower()
    sign_in_markers = ("sign in", "sign-in", "unauthorized", "token expired", "expired", "invalid grant")
    if credential.requires_sign_in or any(marker in lowered for marker in sign_in_markers):
        return "Needs sign-in", message
    return "Error", message or "The account is unavailable."


def _pick_credential(credentials: list[Credential], relay_name: str | None) -> Credential:
    if relay_name is not None:
        for credential in credentials:
            if credential.name == relay_name:
                return credential
    return credentials[0]


def _account_payload(account: store.AccountRow) -> dict[str, object]:
    return {
        "email": account.email,
        "plan": account.plan,
        "status": account.status,
        "status_message": account.status_message,
    }


def _token_payload(token: store.TokenRow) -> dict[str, object]:
    return {
        "id": token.id,
        "label": token.label,
        "prefix": token.prefix,
        "created_at": token.created_at,
        "rotated_at": token.rotated_at,
    }


def _tabs_payload(view: TabsView) -> dict[str, object]:
    return {
        "active": view.active,
        "tabs": [{"id": tab.id, "title": tab.title, "url": tab.url} for tab in view.tabs],
    }


def _browser_unavailable(exc: BrowserError) -> ServiceError:
    LOGGER.warning("browser control failed: %s", type(exc).__name__)
    return ServiceError(503, "browser_failed", BROWSER_FAILED)


def _relay_unavailable(exc: RelayError) -> ServiceError:
    LOGGER.warning("relay request failed: %s", type(exc).__name__)
    return ServiceError(502, "relay_unavailable", "Service unavailable")
