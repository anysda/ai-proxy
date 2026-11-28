"""Password change policy, throttling and selective session revocation."""

from __future__ import annotations

from fastapi.testclient import TestClient

from ai_proxy_api import auth
from ai_proxy_api.db import Database

from .conftest import API_BASE_URL, ORIGIN, TEST_PASSWORD

NEW_PASSWORD = "NewPassword123"


def test_password_change_keeps_current_session_and_revokes_others(
    password_client: TestClient,
    app,
    database: Database,
) -> None:
    with TestClient(app, base_url=API_BASE_URL) as other:
        other.headers["Origin"] = ORIGIN
        assert other.post("/api/login", json={"password": TEST_PASSWORD}).status_code == 200
        assert other.get("/api/session").json() == {"authenticated": True}

        response = password_client.post(
            "/api/password",
            json={"current_password": TEST_PASSWORD, "new_password": NEW_PASSWORD},
        )
        assert response.status_code == 200
        assert response.json() == {"authenticated": True}
        assert password_client.get("/api/session").json() == {"authenticated": True}
        assert other.get("/api/session").json() == {"authenticated": False}

        assert other.post("/api/login", json={"password": TEST_PASSWORD}).status_code == 401
        assert other.post("/api/login", json={"password": NEW_PASSWORD}).status_code == 200

    with database.session() as connection:
        password_hash = auth.get_password_hash(connection)
    assert password_hash is not None and auth.verify_password(password_hash, NEW_PASSWORD)


def test_wrong_current_password_uses_the_shared_login_limit(password_client: TestClient) -> None:
    body = {"current_password": "wrong", "new_password": NEW_PASSWORD}
    for _ in range(4):
        response = password_client.post("/api/password", json=body)
        assert response.status_code == 401
        assert response.json()["error"] == "wrong_password"
    assert password_client.post("/api/password", json=body).status_code == 429
    blocked = password_client.post("/api/login", json={"password": TEST_PASSWORD})
    assert blocked.status_code == 429


def test_invalid_new_password_does_not_change_the_password(password_client: TestClient) -> None:
    response = password_client.post(
        "/api/password",
        json={"current_password": TEST_PASSWORD, "new_password": "short"},
    )
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_password"
    assert password_client.get("/api/session").json() == {"authenticated": True}


def test_oversized_password_fields_are_rejected_before_hashing(password_client: TestClient) -> None:
    oversized = "x" * 513
    for body in (
        {"current_password": oversized, "new_password": NEW_PASSWORD},
        {"current_password": TEST_PASSWORD, "new_password": oversized},
    ):
        response = password_client.post("/api/password", json=body)
        assert response.status_code == 400
        assert response.json() == {"error": "invalid_body", "message": "Invalid request body"}
    assert password_client.get("/api/session").json() == {"authenticated": True}


def test_minimum_twelve_character_password_is_accepted() -> None:
    assert auth.password_problems("A1" + "b" * 10) == []
