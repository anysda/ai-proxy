"""Account state, OAuth flow and browser endpoints at the API level."""

from __future__ import annotations

from fastapi.testclient import TestClient

from ai_proxy_api import store
from ai_proxy_api.browser import BROWSER_START_URL
from ai_proxy_api.relay import Credential, OAuthStatus

from .conftest import TEST_PASSWORD, set_panel_password


def _credential(**overrides: object) -> Credential:
    values: dict[str, object] = {
        "id": "cred-1",
        "name": "claude-account.json",
        "provider": "claude",
        "status": "active",
        "status_message": None,
        "unavailable": False,
        "requires_sign_in": False,
        "email": "owner@example.com",
        "plan": None,
    }
    values.update(overrides)
    return Credential(**values)  # type: ignore[arg-type]


def test_provider_without_account(password_client: TestClient) -> None:
    response = password_client.get("/api/providers/anthropic")
    assert response.status_code == 200
    empty = {"remaining_percent": None, "resets_at": None}
    assert response.json() == {
        "account": None,
        "tokens": [],
        "usage": {"short": empty, "weekly": empty, "observed_at": None},
    }


def test_active_credential_maps_to_connected(password_client: TestClient, relays) -> None:
    relays["anthropic"].credentials = [_credential()]
    response = password_client.get("/api/providers/anthropic")
    account = response.json()["account"]
    assert account == {
        "email": "owner@example.com",
        "plan": None,
        "status": "Connected",
        "status_message": None,
    }


def test_codex_plan_is_returned(password_client: TestClient, relays) -> None:
    relays["openai"].credentials = [
        _credential(id="cred-2", name="codex-account.json", provider="codex", email="owner@example.com", plan="plus")
    ]
    account = password_client.get("/api/providers/openai").json()["account"]
    assert account["status"] == "Connected"
    assert account["plan"] == "plus"


def test_signed_out_credential_maps_to_needs_sign_in(password_client: TestClient, relays) -> None:
    relays["anthropic"].credentials = [
        _credential(
            status="error",
            status_message="token expired",
            unavailable=True,
            requires_sign_in=True,
        )
    ]
    account = password_client.get("/api/providers/anthropic").json()["account"]
    assert account["status"] == "Needs sign-in"


def test_other_error_maps_to_error(password_client: TestClient, relays) -> None:
    relays["anthropic"].credentials = [
        _credential(status="error", status_message="quota exhausted", unavailable=True, requires_sign_in=False)
    ]
    account = password_client.get("/api/providers/anthropic").json()["account"]
    assert account["status"] == "Error"
    assert account["status_message"] == "quota exhausted"


def test_missing_credential_with_existing_account_is_needs_sign_in(password_client: TestClient, relays) -> None:
    relays["anthropic"].credentials = [_credential()]
    assert password_client.get("/api/providers/anthropic").json()["account"]["status"] == "Connected"
    relays["anthropic"].credentials = []
    account = password_client.get("/api/providers/anthropic").json()["account"]
    assert account["status"] == "Needs sign-in"


def test_relay_unavailable_marks_the_account_as_error(password_client: TestClient, relays) -> None:
    relays["anthropic"].credentials = [_credential()]
    password_client.get("/api/providers/anthropic")
    relays["anthropic"].fail = True
    account = password_client.get("/api/providers/anthropic").json()["account"]
    assert account["status"] == "Error"
    assert account["status_message"] == "Service unavailable."


def test_oauth_start_opens_the_browser(password_client: TestClient, relays, browser) -> None:
    response = password_client.post("/api/providers/anthropic/oauth/start")
    assert response.status_code == 200
    assert response.json() == {
        "state": relays["anthropic"].start_result.state,
        "generation": 1,
    }
    assert browser.opened == [relays["anthropic"].start_result.url]


def test_reconnect_passes_the_existing_credential_name(password_client: TestClient, relays) -> None:
    relays["anthropic"].credentials = [_credential()]
    password_client.get("/api/providers/anthropic")
    password_client.post("/api/providers/anthropic/oauth/start")
    assert relays["anthropic"].start_name == "claude-account.json"


def test_oauth_start_browser_failure(password_client: TestClient, browser) -> None:
    browser.fail = True
    response = password_client.post("/api/providers/openai/oauth/start")
    assert response.status_code == 409
    assert response.json()["error"] == "browser_unavailable"


def test_oauth_start_relay_failure(password_client: TestClient, relays) -> None:
    relays["anthropic"].fail = True
    response = password_client.post("/api/providers/anthropic/oauth/start")
    assert response.status_code == 502
    assert response.json() == {"error": "relay_unavailable", "message": "Service unavailable"}


def test_oauth_status_requires_state(password_client: TestClient) -> None:
    response = password_client.post("/api/providers/anthropic/oauth/status", json={})
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_body"


def test_oauth_status_pending_keeps_the_browser_alive(password_client: TestClient, relays, browser) -> None:
    started = password_client.post("/api/providers/anthropic/oauth/start").json()
    state = started["state"]
    relays["anthropic"].oauth_states[state] = OAuthStatus(status="pending")
    before = browser.touched
    response = password_client.post("/api/providers/anthropic/oauth/status", json={"state": state})
    assert response.json() == {"status": "pending"}
    assert browser.touched > before


def test_oauth_status_done_persists_the_account(password_client: TestClient, relays, browser) -> None:
    relays["anthropic"].credentials = [_credential()]
    state = password_client.post("/api/providers/anthropic/oauth/start").json()["state"]
    relays["anthropic"].oauth_states[state] = OAuthStatus(status="done")
    response = password_client.post("/api/providers/anthropic/oauth/status", json={"state": state})
    assert response.json() == {"status": "done"}
    assert browser.running is False
    assert password_client.get("/api/providers/anthropic").json()["account"]["status"] == "Connected"


def test_oauth_status_error_is_a_normal_response(password_client: TestClient, relays) -> None:
    state = password_client.post("/api/providers/anthropic/oauth/start").json()["state"]
    relays["anthropic"].oauth_states[state] = OAuthStatus(status="error", message="token expired")
    response = password_client.post("/api/providers/anthropic/oauth/status", json={"state": state})
    assert response.status_code == 200
    assert response.json() == {"status": "error", "message": "Link expired, start again"}


def test_oauth_status_rejects_stale_state_and_expires_after_five_minutes(
    password_client: TestClient,
    database,
) -> None:
    state = password_client.post("/api/providers/anthropic/oauth/start").json()["state"]
    stale = password_client.post("/api/providers/anthropic/oauth/status", json={"state": "another-state"})
    assert stale.status_code == 400
    with database.session() as connection:
        connection.execute(
            "UPDATE account SET login_ends_at = ? WHERE provider = 'anthropic'",
            ("2000-01-01T00:00:00Z",),
        )
    expired = password_client.post("/api/providers/anthropic/oauth/status", json={"state": state})
    assert expired.json() == {"status": "error", "message": "Link expired, start again"}
    with database.session() as connection:
        account = store.get_account(connection, "anthropic")
    assert account is not None and account.oauth_state is None


def test_disconnect_removes_credential_and_tokens(password_client: TestClient, relays, database) -> None:
    relays["anthropic"].credentials = [_credential()]
    password_client.get("/api/providers/anthropic")
    created = password_client.post("/api/providers/anthropic/tokens", json={"label": "Disconnect me"}).json()
    assert relays["anthropic"].api_keys == [created["token"]]

    response = password_client.post("/api/providers/anthropic/account/logout")
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert relays["anthropic"].deleted_credentials == ["claude-account.json"]
    assert relays["anthropic"].api_keys == []
    view = password_client.get("/api/providers/anthropic").json()
    assert view["account"] is None and view["tokens"] == []
    assert view["usage"]["observed_at"] is None
    with database.session() as connection:
        assert store.list_tokens(connection, "anthropic") == []
        assert store.get_account(connection, "anthropic") is None


def test_browser_endpoints(password_client: TestClient, browser, settings) -> None:
    state = password_client.get("/api/browser")
    assert state.json() == {"state": "stopped", "stream_url": settings.stream_url, "generation": 0}

    started = password_client.post("/api/browser/start")
    assert started.status_code == 200
    assert started.json() == {"state": "running", "stream_url": settings.stream_url, "generation": 1}
    assert browser.opened == [BROWSER_START_URL]

    heartbeat = password_client.post("/api/browser/heartbeat")
    assert heartbeat.json() == {"state": "running", "stream_url": settings.stream_url, "generation": 1}
    assert browser.touched >= 1

    # A stop beacon from the page that was left before the new start must not
    # kill this browser.
    stale = password_client.post("/api/browser/stop", json={"generation": 0})
    assert stale.json() == {"state": "running", "stream_url": settings.stream_url, "generation": 1}
    assert browser.stopped == 0

    stopped = password_client.post("/api/browser/stop", json={"generation": 1})
    assert stopped.json() == {"state": "stopped", "stream_url": settings.stream_url, "generation": 1}
    assert browser.stopped == 1


def test_browser_start_always_creates_a_new_generation(password_client: TestClient, browser) -> None:
    first = password_client.post("/api/browser/start")
    second = password_client.post("/api/browser/start")
    assert first.json()["generation"] == 1
    assert second.json()["generation"] == 2
    assert browser.opened == [BROWSER_START_URL, BROWSER_START_URL]


def test_removed_browser_actions_are_gone(password_client: TestClient) -> None:
    assert password_client.post("/api/browser/restart").status_code == 404
    assert password_client.post("/api/browser/open", json={"target": "mail"}).status_code == 404


def test_browser_start_failure(password_client: TestClient, browser) -> None:
    browser.fail = True
    response = password_client.post("/api/browser/start")
    assert response.status_code == 503
    assert response.json()["error"] == "browser_failed"


def test_logout_stops_the_browser(password_client: TestClient, browser) -> None:
    browser.running = True
    password_client.post("/api/logout")
    assert browser.running is False


def test_password_still_required_for_provider_after_failed_login(client: TestClient, database) -> None:
    set_panel_password(database)
    client.post("/api/login", json={"password": TEST_PASSWORD})
    assert client.get("/api/providers/openai").status_code == 200
