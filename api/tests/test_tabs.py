"""The browser tab contract: listing, creating, activating, closing, navigating."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ai_proxy_api.browser import BROWSER_START_URL

from .conftest import FakeBrowser

EMPTY_TABS = {"active": None, "tabs": []}
TAB_ID = "A" * 32


def start_browser(client: TestClient) -> None:
    assert client.post("/api/browser/start").status_code == 200


def open_tab(client: TestClient, url: str) -> list[str]:
    response = client.post("/api/browser/tabs", json={"url": url})
    assert response.status_code == 200
    return [tab["id"] for tab in response.json()["tabs"]]


def test_tabs_are_empty_when_the_browser_is_stopped(password_client: TestClient) -> None:
    response = password_client.get("/api/browser/tabs")
    assert response.status_code == 200
    assert response.json() == EMPTY_TABS


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("post", "/api/browser/tabs", None),
        ("post", "/api/browser/back", None),
        ("post", "/api/browser/reload", None),
        ("post", f"/api/browser/tabs/{TAB_ID}/activate", None),
        ("delete", f"/api/browser/tabs/{TAB_ID}", None),
        ("post", "/api/browser/navigate", {"url": "https://example.com/"}),
    ],
)
def test_tab_mutations_require_a_running_browser(
    password_client: TestClient,
    method: str,
    path: str,
    payload: dict[str, str] | None,
) -> None:
    request = getattr(password_client, method)
    response = request(path) if payload is None else request(path, json=payload)
    assert response.status_code == 409
    assert response.json() == {"error": "browser_not_running", "message": "Start the browser first."}


def test_create_tab_defaults_to_the_search_engine(password_client: TestClient, browser: FakeBrowser) -> None:
    start_browser(password_client)
    response = password_client.post("/api/browser/tabs")

    assert response.status_code == 200
    assert browser.created == [BROWSER_START_URL]
    payload = response.json()
    assert payload["active"] == payload["tabs"][0]["id"]
    assert payload["tabs"][0]["url"] == BROWSER_START_URL
    assert payload["tabs"][0]["title"] == BROWSER_START_URL


def test_create_tab_opens_the_requested_url(password_client: TestClient, browser: FakeBrowser) -> None:
    start_browser(password_client)
    response = password_client.post("/api/browser/tabs", json={"url": "https://example.com/page"})

    assert response.status_code == 200
    assert browser.created == ["https://example.com/page"]
    assert response.json()["tabs"][0]["url"] == "https://example.com/page"


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/",
        "http://127.0.0.1/",
        "https://user@example.com/",
        "https://exa mple.com/",
    ],
)
def test_create_tab_rejects_an_invalid_url(
    password_client: TestClient,
    browser: FakeBrowser,
    url: str,
) -> None:
    start_browser(password_client)
    response = password_client.post("/api/browser/tabs", json={"url": url})

    assert response.status_code == 400
    assert response.json() == {"error": "invalid_url", "message": "Invalid URL."}
    assert browser.created == []


def test_oversized_urls_are_rejected_by_the_body_schema(
    password_client: TestClient,
    browser: FakeBrowser,
) -> None:
    start_browser(password_client)
    url = "https://" + "a" * 2048
    for path in ("/api/browser/tabs", "/api/browser/navigate"):
        response = password_client.post(path, json={"url": url})
        assert response.status_code == 400
        assert response.json() == {"error": "invalid_body", "message": "Invalid request body"}
    assert browser.created == []
    assert browser.navigated == []


def test_activate_tab(password_client: TestClient, browser: FakeBrowser) -> None:
    start_browser(password_client)
    first = open_tab(password_client, "https://example.com/first")[0]
    second = open_tab(password_client, "https://example.com/second")[1]

    response = password_client.post(f"/api/browser/tabs/{first}/activate")

    assert response.status_code == 200
    assert browser.activated == [first]
    assert response.json()["active"] == first
    assert [tab["id"] for tab in response.json()["tabs"]] == [first, second]


def test_activate_tab_rejects_an_unknown_id(password_client: TestClient) -> None:
    start_browser(password_client)
    password_client.post("/api/browser/tabs")
    response = password_client.post(f"/api/browser/tabs/{TAB_ID}/activate")
    assert response.status_code == 400
    assert response.json() == {"error": "invalid_tab", "message": "Invalid tab."}


def test_activate_tab_rejects_a_malformed_id(password_client: TestClient) -> None:
    start_browser(password_client)
    response = password_client.post("/api/browser/tabs/not-a-tab/activate")
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_tab"


def test_close_tab_removes_one_of_two(password_client: TestClient, browser: FakeBrowser) -> None:
    start_browser(password_client)
    first = open_tab(password_client, "https://example.com/first")[0]
    second = open_tab(password_client, "https://example.com/second")[1]

    response = password_client.delete(f"/api/browser/tabs/{first}")

    assert response.status_code == 200
    assert [tab["id"] for tab in response.json()["tabs"]] == [second]
    assert browser.items[0].id == second


def test_close_the_last_tab_returns_a_new_active_start_page(password_client: TestClient) -> None:
    start_browser(password_client)
    only = open_tab(password_client, "https://example.com/only")[0]

    response = password_client.delete(f"/api/browser/tabs/{only}")

    assert response.status_code == 200
    view = response.json()
    (replacement,) = view["tabs"]
    assert replacement["url"] == BROWSER_START_URL
    assert view["active"] == replacement["id"] != only
    assert password_client.get("/api/browser/tabs").json() == view


def test_close_an_unknown_tab_is_refused(password_client: TestClient) -> None:
    start_browser(password_client)
    password_client.post("/api/browser/tabs")
    response = password_client.delete(f"/api/browser/tabs/{TAB_ID}")
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_tab"


@pytest.mark.parametrize("action", ["back", "reload"])
def test_active_page_actions_require_same_origin_and_return_tabs(
    password_client: TestClient, browser: FakeBrowser, action: str
) -> None:
    start_browser(password_client)
    open_tab(password_client, "https://example.com/")
    path = f"/api/browser/{action}"
    assert password_client.post(path, headers={"Origin": "https://other.example"}).status_code == 403
    assert browser.page_actions == []
    response = password_client.post(path)
    assert response.status_code == 200
    assert response.json() == password_client.get("/api/browser/tabs").json()
    assert browser.page_actions == [action]


def test_navigate_opens_a_new_window(password_client: TestClient, browser: FakeBrowser) -> None:
    start_browser(password_client)
    open_tab(password_client, "https://example.com/first")

    response = password_client.post("/api/browser/navigate", json={"url": "https://example.com/next"})

    assert response.status_code == 200
    assert browser.navigated == ["https://example.com/next"]
    payload = response.json()
    assert payload["active"] == payload["tabs"][0]["id"]
    assert [tab["url"] for tab in payload["tabs"]] == ["https://example.com/next"]


@pytest.mark.parametrize("payload", [{}, {"url": ""}, {"url": "http://10.0.0.1/"}])
def test_navigate_rejects_an_invalid_url(
    password_client: TestClient,
    browser: FakeBrowser,
    payload: dict[str, str],
) -> None:
    start_browser(password_client)
    response = password_client.post("/api/browser/navigate", json=payload)
    assert response.status_code == 400
    assert response.json() == {"error": "invalid_url", "message": "Invalid URL."}
    assert browser.navigated == []


def test_devtools_failures_are_reported_as_browser_failures(password_client: TestClient, browser: FakeBrowser) -> None:
    start_browser(password_client)
    browser.fail = True

    response = password_client.get("/api/browser/tabs")

    assert response.status_code == 503
    assert response.json() == {"error": "browser_failed", "message": "The browser could not be updated."}


def test_tab_mutations_report_devtools_failures(password_client: TestClient, browser: FakeBrowser) -> None:
    start_browser(password_client)
    browser.fail = True

    response = password_client.post("/api/browser/tabs", json={"url": "https://example.com/"})

    assert response.status_code == 503
    assert response.json()["error"] == "browser_failed"
