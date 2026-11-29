"""Shared fixtures: a migrated temporary database, fake relay/browser/systemd."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ai_proxy_api import auth
from ai_proxy_api.app import create_app
from ai_proxy_api.browser import BROWSER_START_URL, BrowserError, BrowserState, InvalidTab, TabsView
from ai_proxy_api.cdp import PageAction, Target
from ai_proxy_api.db import Database
from ai_proxy_api.relay import Credential, OAuthStart, OAuthStatus, RelayError
from ai_proxy_api.service import ProviderService
from ai_proxy_api.settings import Settings

TEST_PASSWORD = "Abcdefghijklmnopqrstuvwx1"
ORIGIN = "http://127.0.0.1:4901"
API_BASE_URL = "http://127.0.0.1"


class FakeClock:
    """A monotonic clock tests move by hand."""

    def __init__(self, start: float = 1000.0) -> None:
        self.value = start

    def now(self) -> float:
        return self.value

    def sleep(self, seconds: float) -> None:
        self.value += seconds

    def advance(self, seconds: float) -> None:
        self.value += seconds


class FakeSystemctl:
    def __init__(self) -> None:
        self.active: dict[str, bool] = {}
        self.actions: list[tuple[str, str]] = []
        self.fail: bool = False
        self.unit_result = "success"

    def start(self, unit: str) -> None:
        self._record("start", unit)
        self.active[unit] = True

    def stop(self, unit: str) -> None:
        self._record("stop", unit)
        self.active[unit] = False

    def restart(self, unit: str) -> None:
        self._record("restart", unit)
        self.active[unit] = True

    def is_active(self, unit: str) -> bool:
        if self.fail:
            raise BrowserError("systemctl unavailable")
        return self.active.get(unit, False)

    def result(self, unit: str) -> str:
        if self.fail:
            raise BrowserError("systemctl unavailable")
        return self.unit_result

    def _record(self, action: str, unit: str) -> None:
        if self.fail:
            raise BrowserError(f"could not {action} unit {unit}")
        self.actions.append((action, unit))


class FakeProbe:
    def __init__(self, ready: bool = True) -> None:
        self.ready = ready
        self.calls: list[tuple[str, int, float]] = []

    def wait_ready(self, host: str, port: int, timeout: float) -> bool:
        self.calls.append((host, port, timeout))
        return self.ready


class FakeBrowser:
    """Duck-typed stand-in for BrowserManager with an in-memory tab list."""

    def __init__(self) -> None:
        self.running = False
        self.opened: list[str] = []
        self.stopped = 0
        self.touched = 0
        self.fail = False
        self.items: list[Target] = []
        self.active: str | None = None
        self.created: list[str] = []
        self.activated: list[str] = []
        self.navigated: list[str] = []
        self.page_actions: list[PageAction] = []
        self._next_tab = 0
        self.generation = 0
        self.stop_generations: list[int | None] = []

    signing_in = False

    def start_oauth(self, url: str, provider: str, state: str, lifetime: float) -> int:
        self.oauth_owner = (provider, state)
        generation = self.start(url)
        self.signing_in = True
        return generation

    def start(self, url: str) -> int:
        if self.fail:
            raise BrowserError("browser failed")
        self.generation += 1
        self.opened.append(url)
        self.running = True
        return self.generation

    def stop_oauth(self, provider: str, state: str) -> None:
        if self.signing_in and self.oauth_owner == (provider, state):
            self.signing_in = False
            self.stop(self.generation)

    def stop(self, generation: int | None = None) -> None:
        self.stop_generations.append(generation)
        if generation is not None and generation != self.generation:
            return
        if self.fail:
            raise BrowserError("browser failed")
        self.stopped += 1
        self.running = False
        self.items = []
        self.active = None

    def status(self) -> BrowserState:
        if self.fail:
            raise BrowserError("browser failed")
        return "running" if self.running else "stopped"

    def tabs(self) -> TabsView:
        self._check_running()
        return TabsView(active=self.active, tabs=tuple(self.items))

    def create_tab(self, url: str) -> TabsView:
        self._check_running()
        self.created.append(url)
        return self._add_tab(url)

    def activate_tab(self, tab_id: str) -> TabsView:
        self._check_running()
        if not any(item.id == tab_id for item in self.items):
            raise InvalidTab("the tab is not open")
        self.activated.append(tab_id)
        self.active = tab_id
        return self.tabs()

    def close_tab(self, tab_id: str) -> TabsView:
        self._check_running()
        if not any(item.id == tab_id for item in self.items):
            raise InvalidTab("the tab is not open")
        if len(self.items) == 1:
            self._add_tab(BROWSER_START_URL)
        self.items = [item for item in self.items if item.id != tab_id]
        if self.active == tab_id:
            self.active = self.items[0].id
        return TabsView(active=self.active, tabs=tuple(self.items))

    def update_active_page(self, action: PageAction) -> TabsView:
        self.page_actions.append(action)
        return self.tabs()

    def navigate(self, url: str) -> TabsView:
        self._check_running()
        self.navigated.append(url)
        self.items = []
        return self._add_tab(url)

    def touch(self) -> None:
        self.touched += 1

    def idle_watcher(self, interval: float = 5.0) -> None:
        _ = interval

    def _check_running(self) -> None:
        if self.fail or not self.running:
            raise BrowserError("browser failed")

    def _add_tab(self, url: str) -> TabsView:
        self._next_tab += 1
        tab = Target(id=f"{self._next_tab:032X}", title=url, url=url)
        self.items.append(tab)
        self.active = tab.id
        return TabsView(active=self.active, tabs=tuple(self.items))


class FakeRelay:
    """Duck-typed stand-in for RelayClient with a mutable management state."""

    def __init__(self) -> None:
        self.credentials: list[Credential] = []
        self.api_keys: list[str] = []
        self.etag: str | None = '"1"'
        self.oauth_states: dict[str, OAuthStatus] = {}
        self.start_result = OAuthStart(url="https://provider.example/sign-in", state="state-1")
        self.start_name: str | None = None
        self.fail = False
        self.deleted_credentials: list[str] = []
        self.api_key_writes: list[list[str]] = []

    def _check(self) -> None:
        if self.fail:
            raise RelayError("relay unavailable")

    def oauth_start(self, provider: str, *, name: str | None = None) -> OAuthStart:
        self._check()
        self.start_name = name
        return self.start_result

    def oauth_status(self, state: str) -> OAuthStatus:
        self._check()
        return self.oauth_states.get(state, OAuthStatus(status="error", message="unknown or expired state"))

    def list_credentials(self) -> list[Credential]:
        self._check()
        return list(self.credentials)

    def delete_credential(self, name: str) -> None:
        self._check()
        self.deleted_credentials.append(name)
        self.credentials = [item for item in self.credentials if item.name != name]

    def add_api_key(self, key: str) -> None:
        self._check()
        if key not in self.api_keys:
            self.api_keys.append(key)
            self.api_key_writes.append(list(self.api_keys))

    def remove_api_keys_by_hashes(self, token_hashes: set[str]) -> int:
        self._check()
        keep = [key for key in self.api_keys if auth.hash_token(key) not in token_hashes]
        removed = len(self.api_keys) - len(keep)
        self.api_keys = keep
        self.api_key_writes.append(list(self.api_keys))
        return removed

    def replace_api_key(self, old_hash: str, new_key: str) -> str | None:
        self._check()
        old_key = next((key for key in self.api_keys if auth.hash_token(key) == old_hash), None)
        updated = [new_key if auth.hash_token(key) == old_hash else key for key in self.api_keys]
        if new_key not in updated:
            updated.append(new_key)
        self.api_keys = updated
        self.api_key_writes.append(list(self.api_keys))
        return old_key

    def get_api_keys(self) -> tuple[list[str], str | None]:
        self._check()
        return list(self.api_keys), self.etag


def make_settings(tmp_path: Path, *, cookie_secure: bool = False) -> Settings:
    return Settings(
        ip="127.0.0.1",
        panel_origin=ORIGIN,
        allowed_hosts=("127.0.0.1", "127.0.0.1:443", "127.0.0.1:8443"),
        db_path=tmp_path / "panel.db",
        cookie_secure=cookie_secure,
        stream_url="https://127.0.0.1:8443/websockify",
        claude_relay_url="http://127.0.0.1:18317",
        claude_secret_file=tmp_path / "secrets" / "relay-claude.key",
        openai_relay_url="http://127.0.0.1:18318",
        openai_secret_file=tmp_path / "secrets" / "relay-openai.key",
        browser_unit="ai-proxy-browser",
        browser_port=8444,
        browser_url_file=tmp_path / "browser-url",
        browser_idle_seconds=300,
        log_level="info",
    )


def set_panel_password(database: Database, password: str = TEST_PASSWORD) -> None:
    with database.session() as connection:
        auth.set_password_hash(connection, auth.hash_password(password), auth.utc_now())


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def database(settings: Settings) -> Database:
    database = Database(settings.db_path)
    database.migrate()
    return database


@pytest.fixture
def relays() -> dict[str, FakeRelay]:
    return {"anthropic": FakeRelay(), "openai": FakeRelay()}


@pytest.fixture
def browser() -> FakeBrowser:
    return FakeBrowser()


@pytest.fixture
def service(
    settings: Settings,
    database: Database,
    relays: dict[str, FakeRelay],
    browser: FakeBrowser,
) -> ProviderService:
    return ProviderService(settings, database, lambda provider: relays[provider], browser)  # type: ignore[arg-type]


@pytest.fixture
def app(settings: Settings, database: Database, relays: dict[str, FakeRelay], browser: FakeBrowser):
    return create_app(
        settings,
        relay_factory=lambda provider: relays[provider],  # type: ignore[return-value]
        browser=browser,  # type: ignore[arg-type]
        start_watcher=False,
    )


@pytest.fixture
def client(app) -> Iterator[TestClient]:
    with TestClient(app, base_url=API_BASE_URL) as test_client:
        test_client.headers["Origin"] = ORIGIN
        yield test_client


@pytest.fixture
def password_client(client: TestClient, database: Database) -> TestClient:
    set_panel_password(database)
    response = client.post("/api/login", json={"password": TEST_PASSWORD})
    assert response.status_code == 200
    return client


def insert_token(database: Database, provider: str, label: str, raw_token: str) -> int:
    from ai_proxy_api import store

    with database.session() as connection:
        token = store.insert_token(
            connection,
            provider=provider,
            account_id=None,
            label=label,
            prefix=auth.token_prefix(raw_token),
            token_hash=auth.hash_token(raw_token),
            now=auth.utc_now(),
        )
    return token.id


def read_sql(database: Database, query: str, parameters: tuple[object, ...] = ()) -> list[sqlite3.Row]:
    with database.session() as connection:
        return connection.execute(query, parameters).fetchall()
