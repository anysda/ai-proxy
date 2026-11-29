"""Authenticated documents share one browser without owning OAuth windows."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from ai_proxy_api.browser import BrowserManager
from ai_proxy_api.settings import Settings

from .conftest import FakeClock
from .test_browser import make_manager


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


def test_panel_cannot_replace_or_release_an_oauth_generation(password_client: TestClient) -> None:
    panel, other = ({"document_id": str(uuid4())} for _ in range(2))
    old = password_client.post("/api/browser/acquire", json=panel).json()
    oauth = password_client.post("/api/providers/anthropic/oauth/start").json()
    assert old["generation"] != oauth["generation"]
    for doc in (panel, other):
        assert password_client.post("/api/browser/acquire", json=doc).json()["generation"] == oauth["generation"]
        assert password_client.post("/api/browser/release", json=doc).status_code == 200
    assert password_client.get("/api/browser").json()["state"] == "running"


def test_panel_does_not_keep_an_abandoned_oauth_generation_alive(settings: Settings) -> None:
    clock = FakeClock()
    browser = make_manager(settings, clock=clock)
    browser.start("https://provider.example/login", oauth_owner=("openai", "state"))
    clock.advance(settings.browser_idle_seconds + 1)
    assert browser.acquire("panel")[0] == "running"
    assert browser.stop_if_idle()
    assert browser.acquire("panel")[0] == "running"
    browser.release("panel")
    assert browser.status() == "stopped"


def test_delayed_oauth_result_cannot_stop_newer_browser(password_client: TestClient) -> None:
    first = password_client.post("/api/providers/anthropic/oauth/start").json()
    second = password_client.post("/api/providers/openai/oauth/start").json()
    response = password_client.get("/api/providers/anthropic/oauth/status", params={"state": first["state"]})
    assert response.json()["status"] == "error"
    active = password_client.get("/api/browser").json()
    assert active["state"] == "running" and active["generation"] == second["generation"]
