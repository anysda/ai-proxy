"""Host allow-list, Origin checks and JSON error shapes on the HTTP layer."""

from __future__ import annotations

from fastapi.testclient import TestClient

from ai_proxy_api.db import Database

from .conftest import ORIGIN, TEST_PASSWORD, set_panel_password


def _login(client: TestClient, database: Database) -> None:
    set_panel_password(database)
    assert client.post("/api/login", json={"password": TEST_PASSWORD}).status_code == 200


def test_foreign_host_is_forbidden(app) -> None:
    with TestClient(app, base_url="http://evil.example") as client:
        response = client.get("/api/session")
    assert response.status_code == 403
    assert response.json() == {"error": "forbidden", "message": "Forbidden"}


def test_allowed_host_forms(app) -> None:
    for base_url in ("http://127.0.0.1", "http://127.0.0.1:443", "http://127.0.0.1:8443"):
        with TestClient(app, base_url=base_url) as client:
            assert client.get("/api/session").status_code == 200, base_url


def test_login_requires_the_panel_origin(app, database: Database) -> None:
    with TestClient(app, base_url="http://127.0.0.1") as client:
        set_panel_password(database)
        assert client.post("/api/login", json={"password": TEST_PASSWORD}).status_code == 403
        response = client.post("/api/login", json={"password": TEST_PASSWORD}, headers={"Origin": ORIGIN})
        assert response.status_code == 200


def test_mutating_request_requires_the_panel_origin(password_client: TestClient, relays) -> None:
    del relays
    password_client.headers.pop("Origin", None)
    missing = password_client.post("/api/browser/stop")
    assert missing.status_code == 403
    wrong = password_client.post("/api/browser/stop", headers={"Origin": "https://evil.example"})
    assert wrong.status_code == 403
    accepted = password_client.post("/api/browser/stop", headers={"Origin": ORIGIN})
    assert accepted.status_code == 200


def test_origin_is_not_required_for_reads(client: TestClient, database: Database) -> None:
    _login(client, database)
    assert client.get("/api/providers/anthropic", headers={"Origin": ""}).status_code == 200


def test_origin_is_required_for_authenticated_mutations(password_client: TestClient) -> None:
    response = password_client.post("/api/browser/stop", headers={"Origin": "https://evil.example"})
    assert response.status_code == 403


def test_unknown_provider_is_404(password_client: TestClient) -> None:
    response = password_client.get("/api/providers/gemini")
    assert response.status_code == 404
    assert response.json() == {"error": "not_found", "message": "Not found"}


def test_unknown_route_returns_json_404(client: TestClient) -> None:
    response = client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.json() == {"error": "not_found", "message": "Not found"}


def test_security_headers_are_set_on_success_and_guard_errors(app) -> None:
    with TestClient(app, base_url="http://127.0.0.1") as client:
        responses = [client.get("/api/session"), client.post("/api/login", json={})]
    for response in responses:
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert response.headers["Referrer-Policy"] == "no-referrer"
        assert response.headers["Cache-Control"] == "no-store"
        csp = response.headers["Content-Security-Policy"]
        assert "default-src 'self'" in csp
        assert "font-src 'self' data:" in csp
        assert "frame-ancestors 'none'" in csp
        assert "object-src 'none'" in csp


def test_forwarded_ip_is_used_only_for_a_loopback_proxy(app, database: Database) -> None:
    set_panel_password(database)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as proxied:
        proxied.headers["Origin"] = ORIGIN
        proxied.headers["X-Forwarded-For"] = "203.0.113.10"
        assert proxied.post("/api/login", json={"password": "wrong"}).status_code == 401
        proxied.headers.pop("X-Forwarded-For")
        assert proxied.post("/api/login", json={"password": "wrong"}).status_code == 401
    with TestClient(app, base_url="http://127.0.0.1", client=("198.51.100.20", 50000)) as direct:
        direct.headers["Origin"] = ORIGIN
        direct.headers["X-Forwarded-For"] = "203.0.113.11"
        assert direct.post("/api/login", json={"password": "wrong"}).status_code == 401
    with database.session() as connection:
        rows = connection.execute("SELECT ip FROM login_attempt ORDER BY id").fetchall()
    assert [str(row["ip"]) for row in rows] == ["203.0.113.10", "127.0.0.1", "198.51.100.20"]
