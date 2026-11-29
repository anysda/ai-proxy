"""The loopback Chrome DevTools client."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from typing import ClassVar
from unittest.mock import Mock

import httpx
import pytest

from ai_proxy_api.cdp import CdpClient, CdpError, PageAction

BASE_URL = "http://127.0.0.1:9222"


def make_client(handler: httpx.MockTransport) -> CdpClient:
    return CdpClient(BASE_URL, transport=handler)


def test_list_page_targets_keeps_pages_in_chrome_order() -> None:
    payload = [
        {"id": "A" * 32, "type": "page", "title": "Search", "url": "https://duckduckgo.com/"},
        {"id": "B" * 32, "type": "service_worker", "title": "", "url": "https://example.com/sw.js"},
        {"id": "C" * 32, "type": "page", "title": "Mail", "url": "https://mail.example.com/"},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/json/list"
        return httpx.Response(200, json=payload)

    targets = make_client(httpx.MockTransport(handler)).list_page_targets()

    assert [(target.id, target.title, target.url) for target in targets] == [
        ("A" * 32, "Search", "https://duckduckgo.com/"),
        ("C" * 32, "Mail", "https://mail.example.com/"),
    ]


def test_missing_target_fields_become_empty_text() -> None:
    payload = [{"id": "A" * 32, "type": "page"}]
    client = make_client(httpx.MockTransport(lambda request: httpx.Response(200, json=payload)))
    target = client.list_page_targets()[0]
    assert target.title == ""
    assert target.url == ""


def test_activate_and_close_use_the_target_paths() -> None:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, text="Target updated")

    client = make_client(httpx.MockTransport(handler))
    client.activate_target("A" * 32)
    client.close_target("A" * 32)

    assert paths == [f"/json/activate/{'A' * 32}", f"/json/close/{'A' * 32}"]


@pytest.mark.parametrize(
    ("action", "index", "expected"),
    [
        ("reload", 0, [("Page.reload", {})]),
        ("back", 0, [("Page.getNavigationHistory", {})]),
        ("back", 1, [("Page.getNavigationHistory", {}), ("Page.navigateToHistoryEntry", {"entryId": 57})]),
    ],
)
def test_update_page_uses_target_history_or_reload(
    monkeypatch: pytest.MonkeyPatch, action: PageAction, index: int, expected: list[tuple[str, dict[str, int]]]
) -> None:
    ws = Mock()
    connect = Mock(return_value=ws)
    monkeypatch.setattr("ai_proxy_api.cdp.websocket.create_connection", connect)
    ws.recv.side_effect = [
        json.dumps({"method": "Page.frameNavigated"}),
        json.dumps({"id": 1, "result": {"currentIndex": index, "entries": [{"id": 57}, {"id": 12}, {"id": 81}]}}),
        json.dumps({"id": 2, "result": {}}),
    ]
    CdpClient(BASE_URL).update_page("A" * 32, action)
    assert connect.call_args.args == (f"ws://127.0.0.1:9222/devtools/page/{'A' * 32}",)
    sent = [json.loads(call.args[0]) for call in ws.send.call_args_list]
    assert [(item["method"], item["params"]) for item in sent] == expected
    ws.close.assert_called_once()


@pytest.mark.parametrize("reply", [{"error": {"message": "failed"}}, {"result": {"currentIndex": 1}}])
def test_invalid_history_fails_without_navigating(monkeypatch: pytest.MonkeyPatch, reply: dict[str, object]) -> None:
    ws = Mock()
    monkeypatch.setattr("ai_proxy_api.cdp.websocket.create_connection", Mock(return_value=ws))
    ws.recv.return_value = json.dumps({"id": 1, **reply})
    with pytest.raises(CdpError):
        CdpClient(BASE_URL).update_page("A" * 32, "back")
    ws.send.assert_called_once()
    ws.close.assert_called_once()


def test_a_non_list_payload_is_an_error() -> None:
    client = make_client(httpx.MockTransport(lambda request: httpx.Response(200, json={"targets": []})))
    with pytest.raises(CdpError):
        client.list_page_targets()


def test_a_target_without_an_id_is_an_error() -> None:
    payload = [{"type": "page", "title": "No id", "url": "https://example.com/"}]
    client = make_client(httpx.MockTransport(lambda request: httpx.Response(200, json=payload)))
    with pytest.raises(CdpError):
        client.list_page_targets()


@pytest.mark.parametrize("payload", ["not json", json.dumps([{"id": "A" * 32}])[:3]])
def test_malformed_json_is_an_error(payload: str) -> None:
    client = make_client(httpx.MockTransport(lambda request: httpx.Response(200, text=payload)))
    with pytest.raises(CdpError):
        client.list_page_targets()


def test_an_http_error_is_a_cdp_error() -> None:
    client = make_client(httpx.MockTransport(lambda request: httpx.Response(503)))
    with pytest.raises(CdpError):
        client.activate_target("A" * 32)


def test_a_transport_error_is_a_cdp_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = make_client(httpx.MockTransport(handler))
    with pytest.raises(CdpError):
        client.list_page_targets()


class FakeWebSocketApp:
    instances: ClassVar[list[FakeWebSocketApp]] = []

    def __init__(
        self,
        _url: str,
        *,
        on_open: Callable[[FakeWebSocketApp], None],
        on_message: Callable[[FakeWebSocketApp, str], None],
        **_options: object,
    ) -> None:
        self.on_open = on_open
        self.on_message = on_message
        self.commands: list[dict[str, object]] = []
        self.closed = threading.Event()
        self.instances.append(self)

    def run_forever(self, **_options: object) -> bool:
        self.on_open(self)
        self.closed.wait(5)
        return True

    def send(self, payload: str) -> None:
        command: dict[str, object] = json.loads(payload)
        self.commands.append(command)
        if command.get("method") == "Target.setAutoAttach":
            self.emit({"id": command["id"], "result": {}})

    def emit(self, payload: dict[str, object]) -> None:
        self.on_message(self, json.dumps(payload))

    def close(self) -> None:
        self.closed.set()


@pytest.mark.parametrize("response", [{"result": {"identifier": "page-script"}}, {"error": {"message": "failed"}}])
def test_popup_monitor_waits_for_the_init_script_before_resuming(
    monkeypatch: pytest.MonkeyPatch,
    response: dict[str, object],
) -> None:
    FakeWebSocketApp.instances.clear()
    monkeypatch.setattr("ai_proxy_api.cdp.websocket.WebSocketApp", FakeWebSocketApp)
    client = make_client(
        httpx.MockTransport(
            lambda request: httpx.Response(200, json={"webSocketDebuggerUrl": "ws://127.0.0.1/devtools/browser"})
        )
    )
    opened: list[tuple[str, str]] = []
    monitor = client.monitor_popups(lambda source, url: opened.append((source, url)))
    try:
        app = FakeWebSocketApp.instances[0]
        app.emit(
            {
                "method": "Target.attachedToTarget",
                "params": {"sessionId": "page-session", "targetInfo": {"type": "page", "targetId": "A"}},
            }
        )
        assert [command["method"] for command in app.commands] == [
            "Target.setAutoAttach",
            "Runtime.enable",
            "Page.enable",
            "Runtime.addBinding",
            "Page.addScriptToEvaluateOnNewDocument",
            "Runtime.evaluate",
        ]

        script = app.commands[-2]
        app.emit({"id": script["id"], **response})
        assert app.commands[-1]["method"] == "Runtime.runIfWaitingForDebugger"
        app.emit(
            {
                "method": "Runtime.bindingCalled",
                "sessionId": "page-session",
                "params": {"name": "__aiProxyOpenTab", "payload": "https://claude.ai/login"},
            }
        )
        assert opened == [("A", "https://claude.ai/login")]
        monitor.track_family("A")
        for child, parent in [("B", "A"), ("C", "B"), ("Other", "unrelated")]:
            app.emit(
                {
                    "method": "Target.attachedToTarget",
                    "params": {
                        "sessionId": child,
                        "targetInfo": {"targetId": child, "openerId": parent, "type": "page"},
                    },
                }
            )
        assert monitor.family() == {"A", "B", "C"}

    finally:
        monitor.close()
