"""Authenticated documents share one browser without owning OAuth windows."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from ai_proxy_api.browser import BrowserError, BrowserManager
from ai_proxy_api.cdp import CdpError
from ai_proxy_api.relay import OAuthStatus
from ai_proxy_api.settings import Settings

from .conftest import FakeClock
from .test_browser import FakeCdp, make_manager, target


@pytest.fixture
def browser(settings: Settings) -> BrowserManager:
    return make_manager(settings)


@pytest.mark.parametrize("action", ["acquire", "release"])
def test_lease_requires_session_and_origin(client: TestClient, action: str) -> None:
    body = {"document_id": str(uuid4())}
    path = f"/api/browser/{action}"
    assert client.post(path, json=body).status_code == 401
    assert client.post(path, json=body, headers={"Origin": "https://wrong.example"}).status_code == 403


def test_only_final_document_releases_the_browser(password_client: TestClient) -> None:
    first, second = ({"document_id": str(uuid4())} for _ in range(2))
    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(password_client.post, "/api/browser/acquire", json=doc) for doc in (first, second)]
        acquired = [request.result().json() for request in requests]
    assert acquired[0] == acquired[1]
    assert acquired[0]["state"] == "running"
    assert password_client.post("/api/browser/release", json=first).json() == {"ok": True}
    assert password_client.get("/api/browser").json() == acquired[1]
    assert password_client.post("/api/browser/release", json=second).json() == {"ok": True}
    assert password_client.get("/api/browser").json()["state"] == "stopped"
    assert password_client.post("/api/browser/acquire", json=first).json()["state"] == "stopped"


def test_beacon_can_precede_acquire_without_starting_or_stopping_browser(browser: BrowserManager) -> None:
    browser.release("departed")
    assert browser.acquire("departed")[0] == "stopped"
    replacement = browser.acquire("new page")
    assert replacement[0] == "running"
    browser.release("departed")
    assert browser.status() == "running"


@pytest.mark.parametrize("outcome", ["cancel", "error", "done", "expiry"])
def test_sign_in_preserves_user_tabs_and_focus(
    password_client: TestClient, settings: Settings, relays, outcome: str
) -> None:
    clock = FakeClock()
    cdp = FakeCdp([target(1), target(2)])
    browser = make_manager(settings, cdp=cdp, clock=clock)
    password_client.app.state.service._browser = browser
    browser.acquire("panel")
    before = browser.activate_tab(target(2).id)
    generation = browser.generation
    path = "/api/providers/anthropic/oauth"
    result = password_client.post(path + "/start").json()
    state = {"state": result["state"]}
    assert result == {**state, "generation": generation}
    assert cdp.targets[0].id == target(99).id and browser.tabs() == before
    cdp.open_popup("https://provider.example/secret-callback")
    assert cdp.targets[0].url.endswith("secret-callback") and browser.tabs() == before
    assert password_client.post(path + "/start").status_code == 409
    assert password_client.post(path + "/cancel", json={"state": "stale"}).is_success
    assert len(cdp.targets) == 3
    with pytest.raises(BrowserError):
        browser.navigate("https://example.org/")
    browser.acquire("other-panel")
    browser.release("other-panel")
    if outcome == "expiry":
        clock.advance(301)
        browser.acquire("panel")
        browser.stop_if_idle()
    elif outcome == "cancel":
        assert password_client.post(path + "/cancel", json=state).is_success
    else:
        relays["anthropic"].oauth_states[state["state"]] = OAuthStatus(status=outcome)
        assert password_client.post(path + "/status", json=state).json()["status"] == outcome
    assert cdp.closed == [target(99).id]
    assert browser.tabs() == before and browser.generation == generation
    assert browser.status() == "running"


def test_navigation_failure_closes_only_the_new_target(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    cdp = FakeCdp([target(1)])
    browser = make_manager(settings, cdp=cdp)
    browser.acquire("panel")
    before = browser.tabs()

    def fail(target_id: str, url: str) -> None:
        raise CdpError("failed")

    monkeypatch.setattr(cdp, "navigate_target", fail)
    with pytest.raises(BrowserError):
        browser.start_oauth("https://login.example", "anthropic", "state", 300)
    assert browser.tabs() == before and cdp.closed == [target(99).id]
