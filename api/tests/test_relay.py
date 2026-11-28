"""CLIProxyAPI management client against an httpx mock transport."""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest

from ai_proxy_api.relay import RelayClient, RelayError, relay_provider

SECRET = "management-secret"


def make_client(handler: Callable[[httpx.Request], httpx.Response]) -> RelayClient:
    return RelayClient("http://127.0.0.1:8317", SECRET, transport=httpx.MockTransport(handler))


def test_provider_mapping() -> None:
    assert relay_provider("anthropic") == "claude"
    assert relay_provider("openai") == "codex"
    with pytest.raises(RelayError):
        relay_provider("gemini")


def test_oauth_start_sends_the_webui_flow() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["path"] = request.url.path
        captured["query"] = dict(request.url.params)
        captured["body"] = json.loads(request.content)
        captured["authorization"] = request.headers.get("authorization")
        return httpx.Response(200, json={"status": "ok", "url": "https://claude.ai/login", "state": "state-42"})

    with make_client(handler) as client:
        start = client.oauth_start("anthropic", name="claude-account.json")

    assert captured["method"] == "POST"
    assert captured["path"] == "/v8/management/oauth/auth-url"
    assert captured["query"] == {"is_webui": "1"}
    assert captured["body"] == {"provider": "claude", "name": "claude-account.json"}
    assert captured["authorization"] == f"Bearer {SECRET}"
    assert start.url == "https://claude.ai/login"
    assert start.state == "state-42"


def test_oauth_start_rejects_error_responses() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        _ = request
        return httpx.Response(400, json={"status": "error", "error": "invalid provider"})

    with make_client(handler) as client, pytest.raises(RelayError):
        client.oauth_start("openai")


@pytest.mark.parametrize("url", ["http://claude.ai/login", "javascript:alert(1)", "https://claude.ai/\n--incognito"])
def test_oauth_start_rejects_an_unsafe_browser_url(url: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        _ = request
        return httpx.Response(200, json={"status": "ok", "url": url, "state": "state-42"})

    with make_client(handler) as client, pytest.raises(RelayError):
        client.oauth_start("anthropic")


@pytest.mark.parametrize(
    ("payload", "expected_status"),
    [
        ({"status": "wait"}, "pending"),
        ({"status": "ok", "auth_id": "cred-9"}, "done"),
        ({"status": "error", "error": "unknown or expired state"}, "error"),
    ],
)
def test_oauth_status_mapping(payload: dict[str, object], expected_status: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v8/management/oauth/status"
        assert dict(request.url.params) == {"state": "state-1"}
        return httpx.Response(200, json=payload)

    with make_client(handler) as client:
        status = client.oauth_status("state-1")
    assert status.status == expected_status
    if expected_status == "done":
        assert status.credential_id == "cred-9"
    if expected_status == "error":
        assert status.message == "unknown or expired state"


def test_oauth_status_http_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        _ = request
        return httpx.Response(500, json={"status": "error"})

    with make_client(handler) as client, pytest.raises(RelayError):
        client.oauth_status("state-1")


def test_credentials_are_parsed_and_filtered() -> None:
    files = [
        {
            "id": "claude-1",
            "name": "claude-account.json",
            "type": "claude",
            "provider": "claude",
            "status": "active",
            "status_message": "",
            "unavailable": False,
            "requires_sign_in": False,
            "email": "owner@example.com",
            "access_token": "secret-value",
        },
        {
            "id": "codex-1",
            "name": "codex-account.json",
            "type": "codex",
            "provider": "codex",
            "status": "error",
            "status_message": "token expired",
            "unavailable": True,
            "requires_sign_in": True,
            "email": "owner@example.com",
            "id_token": {"plan_type": "plus"},
        },
        {"no": "name"},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v8/management/credentials"
        return httpx.Response(200, json={"files": files})

    with make_client(handler) as client:
        credentials = client.list_credentials()

    assert [credential.name for credential in credentials] == ["claude-account.json", "codex-account.json"]
    claude, codex = credentials
    assert claude.provider == "claude"
    assert claude.status == "active"
    assert claude.email == "owner@example.com"
    assert claude.plan is None
    assert claude.unavailable is False
    assert not hasattr(claude, "access_token")
    assert codex.plan == "plus"
    assert codex.requires_sign_in is True


def test_credentials_unexpected_payload() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        _ = request
        return httpx.Response(200, json={"files": "nope"})

    with make_client(handler) as client, pytest.raises(RelayError):
        client.list_credentials()


def test_delete_credential_is_idempotent() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "DELETE"
        seen.append(request.url.params.get("name", ""))
        if len(seen) == 1:
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(404, json={"error": "invalid name"})

    with make_client(handler) as client:
        client.delete_credential("claude-account.json")
        client.delete_credential("mysecret.json")
    assert seen == ["claude-account.json", "mysecret.json"]


def test_get_api_keys_reads_the_child_node() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v8/management/config/access/api-keys"
        return httpx.Response(200, json=["key-a", "key-b"], headers={"ETag": '"v1"'})

    with make_client(handler) as client:
        keys, etag = client.get_api_keys()
    assert keys == ["key-a", "key-b"]
    assert etag == '"v1"'


def test_get_api_keys_falls_back_to_the_root_config() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v8/management/config/access/api-keys":
            return httpx.Response(404, json={"error": "not_found"})
        assert request.url.path == "/v8/management/config"
        return httpx.Response(200, json={"access": {"api-keys": ["key-a"]}}, headers={"ETag": '"root"'})

    with make_client(handler) as client:
        keys, etag = client.get_api_keys()
    assert keys == ["key-a"]
    assert etag == '"root"'


def test_add_api_key_is_conditional_and_uses_patch() -> None:
    requests: list[tuple[str, dict[str, object], str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        requests.append((request.method, body, request.headers.get("If-Match")))
        if request.method == "GET":
            return httpx.Response(200, json=["key-a"], headers={"ETag": '"v1"'})
        assert request.url.path == "/v8/management/config/access/api-keys"
        return httpx.Response(200, json={"status": "ok"}, headers={"ETag": '"v2"'})

    with make_client(handler) as client:
        client.add_api_key("key-b")

    assert requests[0] == ("GET", {}, None)
    assert requests[1] == ("PATCH", ["key-a", "key-b"], '"v1"')


def test_api_key_conflict_is_retried_once() -> None:
    writes: list[tuple[list[str], str | None]] = []
    reads = {"count": 0}
    etags = ['"v1"', '"v2"']

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            reads["count"] += 1
            keys = ["key-a"] if reads["count"] == 1 else ["key-a", "concurrent-key"]
            return httpx.Response(200, json=keys, headers={"ETag": etags[reads["count"] - 1]})
        payload = json.loads(request.content)
        writes.append((payload, request.headers.get("If-Match")))
        if len(writes) == 1:
            return httpx.Response(412, json={"error": "precondition_failed"}, headers={"ETag": '"v2"'})
        return httpx.Response(200, json={"status": "ok"})

    with make_client(handler) as client:
        client.add_api_key("key-b")

    assert writes == [(["key-a", "key-b"], '"v1"'), (["key-a", "concurrent-key", "key-b"], '"v2"')]


def test_api_key_conflict_twice_fails() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=["key-a"], headers={"ETag": '"v1"'})
        return httpx.Response(412, json={"error": "precondition_failed"})

    with make_client(handler) as client, pytest.raises(RelayError):
        client.add_api_key("key-b")


def test_remove_api_keys_by_hash_and_replace() -> None:
    stored = {"keys": ["key-a", "key-b"]}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=list(stored["keys"]), headers={"ETag": '"v1"'})
        stored["keys"] = json.loads(request.content)
        return httpx.Response(200, json={"status": "ok"})

    import hashlib

    old_hash = hashlib.sha256(b"key-a").hexdigest()
    with make_client(handler) as client:
        client.replace_api_key(old_hash, "key-c")
        assert stored["keys"] == ["key-c", "key-b"]
        removed = client.remove_api_keys_by_hashes({hashlib.sha256(b"key-b").hexdigest()})
        assert removed == 1
        assert stored["keys"] == ["key-c"]
        assert client.remove_api_keys_by_hashes({hashlib.sha256(b"key-c").hexdigest()}) == 1
        [guard] = stored["keys"]
        assert guard and guard not in {"key-a", "key-b", "key-c"}
        assert client.get_api_keys()[0] == []
        assert client.remove_api_keys_by_hashes({hashlib.sha256(guard.encode()).hexdigest()}) == 0
        client.add_api_key("next-client-key")
        assert stored["keys"] == ["next-client-key"]


def test_transport_errors_become_relay_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with make_client(handler) as client, pytest.raises(RelayError):
        client.list_credentials()


def test_invalid_json_becomes_relay_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        _ = request
        return httpx.Response(200, content=b"not json")

    with make_client(handler) as client, pytest.raises(RelayError):
        client.list_credentials()


def test_empty_secret_is_rejected() -> None:
    with pytest.raises(RelayError):
        RelayClient("http://127.0.0.1:8317", "   ")
