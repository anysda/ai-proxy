"""Session API, cookie attributes, login errors and the Caddy auth probe."""

from __future__ import annotations

from fastapi.testclient import TestClient

from ai_proxy_api import auth
from ai_proxy_api.db import Database

from .conftest import ORIGIN, TEST_PASSWORD, make_settings, set_panel_password


def test_session_endpoint_is_never_unauthorized(client: TestClient) -> None:
    response = client.get("/api/session")
    assert response.status_code == 200
    assert response.json() == {"authenticated": False}


def test_wrong_password_returns_401(client: TestClient, database: Database) -> None:
    set_panel_password(database)
    response = client.post("/api/login", json={"password": "wrong"})
    assert response.status_code == 401
    assert response.json() == {"error": "wrong_password", "message": "Wrong password"}


def test_invalid_body_returns_400(client: TestClient) -> None:
    response = client.post("/api/login", content="{not json", headers={"Content-Type": "application/json"})
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_body"


def test_oversized_login_password_is_rejected_before_hashing(client: TestClient) -> None:
    response = client.post("/api/login", json={"password": "x" * 513})
    assert response.status_code == 400
    assert response.json() == {"error": "invalid_body", "message": "Invalid request body"}


def test_login_sets_the_session_cookie(client: TestClient, database: Database) -> None:
    set_panel_password(database)
    response = client.post("/api/login", json={"password": TEST_PASSWORD})
    assert response.status_code == 200
    assert response.json() == {"authenticated": True}
    cookie = response.headers["set-cookie"]
    assert f"{auth.SESSION_COOKIE}=" in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=lax" in cookie
    assert "Path=/" in cookie
    assert "Secure" not in cookie
    assert "Max-Age=86400" in cookie
    assert client.get("/api/session").json() == {"authenticated": True}


def test_secure_cookie_when_enabled(tmp_path) -> None:
    from ai_proxy_api.app import create_app

    settings = make_settings(tmp_path, cookie_secure=True)
    database = Database(settings.db_path)
    database.migrate()
    set_panel_password(database)
    app = create_app(settings, relay_factory=lambda provider: None, browser=None, start_watcher=False)  # type: ignore[arg-type,return-value]
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.post("/api/login", json={"password": TEST_PASSWORD}, headers={"Origin": ORIGIN})
    assert response.status_code == 200
    assert "Secure" in response.headers["set-cookie"]


def test_logout_ends_the_session(password_client: TestClient, database: Database) -> None:
    assert password_client.get("/api/session").json() == {"authenticated": True}
    response = password_client.post("/api/logout")
    assert response.status_code == 200
    assert response.json() == {"authenticated": False}
    assert "ai_proxy_session=" in response.headers["set-cookie"]
    assert password_client.get("/api/session").json() == {"authenticated": False}
    with database.session() as connection:
        row = connection.execute("SELECT COUNT(*) AS total FROM session").fetchone()
    assert row is not None and int(row["total"]) == 0


def test_five_failed_logins_rate_limit_the_ip(client: TestClient, database: Database) -> None:
    set_panel_password(database)
    for attempt in range(4):
        response = client.post("/api/login", json={"password": "wrong"})
        assert response.status_code == 401, attempt
    response = client.post("/api/login", json={"password": "wrong"})
    assert response.status_code == 429
    assert response.json() == {"error": "too_many_attempts", "message": "Too many attempts, try again later"}
    blocked = client.post("/api/login", json={"password": TEST_PASSWORD})
    assert blocked.status_code == 429


def test_protected_endpoints_require_a_session(client: TestClient) -> None:
    for method, path in [
        ("get", "/api/providers/anthropic"),
        ("post", "/api/providers/anthropic/tokens"),
        ("get", "/api/browser"),
        ("post", "/api/browser/start"),
        ("post", "/api/browser/back"),
        ("post", "/api/browser/reload"),
        ("get", "/api/browser/tabs"),
        ("post", "/api/browser/tabs"),
        ("post", "/api/browser/tabs/" + "A" * 32 + "/activate"),
        ("delete", "/api/browser/tabs/" + "A" * 32),
        ("post", "/api/logout"),
    ]:
        response = getattr(client, method)(path)
        assert response.status_code == 401, (method, path)
        assert response.json() == {"error": "unauthorized", "message": "Unauthorized"}
    navigate = client.post("/api/browser/navigate", json={"url": "https://example.com/"})
    assert navigate.status_code == 401
    assert navigate.json() == {"error": "unauthorized", "message": "Unauthorized"}


def test_browser_auth_probe_returns_status_only(client: TestClient, database: Database) -> None:
    unauthenticated = client.get("/api/browser/auth")
    assert unauthenticated.status_code == 401
    assert unauthenticated.content == b""
    set_panel_password(database)
    client.post("/api/login", json={"password": TEST_PASSWORD})
    authenticated = client.get("/api/browser/auth")
    assert authenticated.status_code == 200
    assert authenticated.content == b""
