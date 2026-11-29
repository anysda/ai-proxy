"""Client tokens: creation, label rules, the limit of 10, rotation and deletion."""

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from ai_proxy_api import auth, store
from ai_proxy_api.db import Database

from .conftest import TEST_PASSWORD, set_panel_password


def _create(client: TestClient, label: str, provider: str = "anthropic") -> dict[str, object]:
    response = client.post(f"/api/providers/{provider}/tokens", json={"label": label})
    assert response.status_code == 200, response.text
    return response.json()


def _tokens(database: Database, provider: str = "anthropic") -> list[store.TokenRow]:
    with database.session() as connection:
        return store.list_tokens(connection, provider)


@pytest.mark.parametrize(
    "label",
    ["", " leading", "trailing ", "bad/name", "bad*name", "tabs\tinside"],
)
def test_invalid_labels_are_rejected(password_client: TestClient, database: Database, label: str) -> None:
    response = password_client.post("/api/providers/anthropic/tokens", json={"label": label})
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_name"
    assert _tokens(database) == []


def test_oversized_labels_are_rejected_by_the_body_schema(password_client: TestClient) -> None:
    created = _create(password_client, "Short")
    create = password_client.post("/api/providers/anthropic/tokens", json={"label": "x" * 41})
    rotate = password_client.post(f"/api/providers/anthropic/tokens/{created['id']}/rotate", json={"label": "x" * 41})
    for response in (create, rotate):
        assert response.status_code == 400
        assert response.json() == {"error": "invalid_body", "message": "Invalid request body"}


def test_label_allows_spaces_dots_dashes_and_underscores(password_client: TestClient) -> None:
    created = _create(password_client, "My Token.v2_beta-1")
    assert created["id"] == 1


def test_create_returns_the_token_only_once(password_client: TestClient, relays, database: Database, settings) -> None:
    created = _create(password_client, "Laptop")
    raw_token = str(created["token"])
    assert set(created) == {"id", "prefix", "token", "endpoint"}
    assert created["endpoint"] == f"{settings.panel_origin}/anthropic"
    assert raw_token.startswith(str(created["prefix"]))
    assert relays["anthropic"].api_keys == [raw_token]
    rows = _tokens(database)
    assert len(rows) == 1
    assert rows[0].token_hash == auth.hash_token(raw_token)

    listed = password_client.get("/api/providers/anthropic").json()
    assert len(listed["tokens"]) == 1
    token_entry = listed["tokens"][0]
    assert "token" not in token_entry
    assert token_entry["label"] == "Laptop"
    assert token_entry["prefix"] == created["prefix"]
    assert token_entry["created_at"].endswith("Z")


def test_openai_create_returns_the_versioned_endpoint(password_client: TestClient, settings) -> None:
    created = _create(password_client, "Codex", "openai")

    assert created["endpoint"] == f"{settings.panel_origin}/openai/v1"


@pytest.mark.parametrize("label", ["Alpha", "Сімейний  Токен.Ёж-1"])
def test_labels_are_unique_case_insensitively(password_client: TestClient, label: str) -> None:
    _create(password_client, label)
    assert password_client.get("/api/providers/anthropic").json()["tokens"][0]["label"] == label

    response = password_client.post("/api/providers/anthropic/tokens", json={"label": label.lower()})
    assert response.status_code == 409
    assert response.json() == {"error": "duplicate_name", "message": "Name already exists"}


def test_labels_are_unique_per_provider(password_client: TestClient) -> None:
    _create(password_client, "Shared", "anthropic")
    _create(password_client, "Shared", "openai")


def test_limit_of_ten(password_client: TestClient, database: Database) -> None:
    for index in range(10):
        _create(password_client, f"Token {index}")
    response = password_client.post("/api/providers/anthropic/tokens", json={"label": "Eleventh"})
    assert response.status_code == 409
    assert response.json() == {"error": "limit_reached", "message": "Limit reached (10)"}
    assert len(_tokens(database)) == 10


def test_rotate_replaces_the_relay_key(password_client: TestClient, relays, database: Database) -> None:
    created = _create(password_client, "Rotate me")
    old_raw = str(created["token"])
    old_hash = auth.hash_token(old_raw)
    rotated = password_client.post(f"/api/providers/anthropic/tokens/{created['id']}/rotate", json={})
    assert rotated.status_code == 200, rotated.text
    payload = rotated.json()
    new_raw = str(payload["token"])
    assert new_raw != old_raw
    assert payload["id"] == created["id"]
    assert payload["prefix"] == auth.token_prefix(new_raw)
    assert relays["anthropic"].api_keys == [new_raw]
    rows = _tokens(database)
    assert rows[0].token_hash == auth.hash_token(new_raw)
    assert rows[0].token_hash != old_hash
    assert rows[0].rotated_at is not None
    assert rows[0].label == "Rotate me"


def test_rotate_can_rename_with_uniqueness(password_client: TestClient, relays) -> None:
    first = _create(password_client, "First")
    _create(password_client, "Ёлка")
    path = f"/api/providers/anthropic/tokens/{first['id']}/rotate"
    rename = password_client.post(path, json={"label": "Новое Имя"})
    assert rename.status_code == 200
    assert password_client.get("/api/providers/anthropic").json()["tokens"][0]["label"] == "Новое Имя"
    duplicate = password_client.post(path, json={"label": "ёлка"})
    assert duplicate.status_code == 409
    assert duplicate.json()["error"] == "duplicate_name"
    assert len(relays["anthropic"].api_keys) == 2


def test_rotate_unknown_token_is_404(password_client: TestClient) -> None:
    response = password_client.post("/api/providers/anthropic/tokens/999/rotate", json={})
    assert response.status_code == 404


def test_delete_removes_the_relay_key(password_client: TestClient, relays, database: Database) -> None:
    created = _create(password_client, "Delete me")
    response = password_client.delete(f"/api/providers/anthropic/tokens/{created['id']}")
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert relays["anthropic"].api_keys == []
    assert _tokens(database) == []
    assert password_client.delete(f"/api/providers/anthropic/tokens/{created['id']}").status_code == 404


def test_relay_failure_keeps_the_database_consistent(password_client: TestClient, relays, database: Database) -> None:
    created = _create(password_client, "Existing")
    relays["anthropic"].fail = True

    create_response = password_client.post("/api/providers/anthropic/tokens", json={"label": "New"})
    assert create_response.status_code == 502
    assert create_response.json() == {"error": "relay_unavailable", "message": "Service unavailable"}
    assert len(_tokens(database)) == 1

    rotate_response = password_client.post(f"/api/providers/anthropic/tokens/{created['id']}/rotate", json={})
    assert rotate_response.status_code == 502
    assert _tokens(database)[0].token_hash == auth.hash_token(str(created["token"]))

    delete_response = password_client.delete(f"/api/providers/anthropic/tokens/{created['id']}")
    assert delete_response.status_code == 502
    assert len(_tokens(database)) == 1


def test_rotation_restores_the_old_relay_key_when_the_database_write_fails(
    password_client: TestClient,
    relays,
    database: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = _create(password_client, "Atomic rotation")
    old_raw = str(created["token"])

    def fail_update(*args: object, **kwargs: object) -> None:
        raise sqlite3.IntegrityError("duplicate label")

    monkeypatch.setattr("ai_proxy_api.service.store.update_token", fail_update)
    response = password_client.post(f"/api/providers/anthropic/tokens/{created['id']}/rotate", json={})
    assert response.status_code == 409
    assert relays["anthropic"].api_keys == [old_raw]
    assert _tokens(database)[0].token_hash == auth.hash_token(old_raw)


def test_tokens_survive_other_operations(password_client: TestClient, database: Database) -> None:
    set_panel_password(database, TEST_PASSWORD)
    created = _create(password_client, "Keep")
    assert password_client.get("/api/session").json() == {"authenticated": True}
    assert _tokens(database)[0].id == created["id"]
