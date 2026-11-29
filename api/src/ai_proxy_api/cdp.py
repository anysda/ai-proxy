"""Loopback Chrome DevTools Protocol client and page-popup interception.

The HTTP endpoints enumerate and control page targets. A browser-level WebSocket
installs the page hook before scripts run, so links become app-mode windows
instead of exposing Chrome's native window UI.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from typing import Literal
from urllib.parse import quote

import httpx
import websocket

CDP_TIMEOUT_SECONDS = 2.0
POPUP_BINDING = "__aiProxyOpenTab"
# This runs in each page's main world before its own scripts. Returning null
# from window.open matches the browser's ordinary popup-blocked contract.
POPUP_SCRIPT = f"""
(() => {{
  const openTab = (rawUrl) => {{
    const url = new URL(String(rawUrl), document.baseURI);
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return;
    {POPUP_BINDING}(url.href);
  }};
  window.open = (url) => {{
    if (url !== undefined && url !== null) openTab(url);
    return null;
  }};
  const intercept = (event) => {{
    if (event.defaultPrevented) return;
    const anchor = event.composedPath().find((node) => node instanceof HTMLAnchorElement);
    if (!anchor || anchor.target.toLowerCase() !== '_blank' || anchor.hasAttribute('download')) return;
    if (!anchor.href) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    openTab(anchor.href);
  }};
  document.addEventListener('click', intercept, true);
  document.addEventListener('auxclick', intercept, true);
}})();
"""
LOGGER = logging.getLogger("ai_proxy_api.cdp")


class CdpError(RuntimeError):
    """The Chrome DevTools endpoint is unreachable or answered garbage."""


@dataclass(frozen=True)
class Target:
    """One page target as ``GET /json/list`` reports it."""

    id: str
    title: str
    url: str


class PopupMonitor:
    """Keep one browser CDP session and route page open requests to a callback."""

    def __init__(self, socket_url: str, on_open: Callable[[str, str], None]) -> None:
        self._on_open = on_open
        self._ready = threading.Event()
        self._send_lock = threading.Lock()
        self._closing = False
        self._startup_error = False
        self._next_id = 0
        self._family_lock = threading.Lock()
        self._family: set[str] = set()
        self._target_by_session: dict[str, str] = {}
        self._resume_by_command: dict[int, str] = {}
        self._app = websocket.WebSocketApp(
            socket_url,
            on_open=self._connected,
            on_message=self._message,
            on_error=self._failed,
            on_close=self._closed,
        )
        self._thread = threading.Thread(target=self._run, name="cdp-popup-monitor", daemon=True)
        self._thread.start()
        if not self._ready.wait(CDP_TIMEOUT_SECONDS):
            self.close()
            raise CdpError("the DevTools popup listener did not start")
        if self._startup_error:
            self.close()
            raise CdpError("the DevTools popup listener was rejected")

    def track_family(self, root: str | None) -> None:
        with self._family_lock:
            self._family = {root} if root is not None else set()

    def family(self) -> set[str]:
        with self._family_lock:
            return self._family.copy()

    def close(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._app.close()
        if threading.current_thread() is not self._thread:
            self._thread.join(CDP_TIMEOUT_SECONDS)

    def _run(self) -> None:
        try:
            self._app.run_forever(
                suppress_origin=True,
                http_no_proxy=["127.0.0.1", "::1", "localhost"],
            )
        except Exception:  # The background thread is the CDP process boundary.
            if not self._closing:
                LOGGER.exception("the DevTools popup listener stopped")
            self._fail_startup()

    def _connected(self, _app: websocket.WebSocketApp) -> None:
        self._send(
            "Target.setAutoAttach",
            {
                "autoAttach": True,
                "waitForDebuggerOnStart": True,
                "flatten": True,
                "filter": [{"type": "page"}, {"exclude": True}],
            },
        )

    def _message(self, _app: websocket.WebSocketApp, message: str | bytes) -> None:
        try:
            payload: object = json.loads(message)
        except (TypeError, ValueError):
            self._fail_startup()
            return
        if not isinstance(payload, dict):
            self._fail_startup()
            return
        if payload.get("id") == 1:
            if "error" in payload:
                self._fail_startup()
            else:
                self._ready.set()
            return
        response_id = payload.get("id")
        session_id = self._resume_by_command.pop(response_id, None) if isinstance(response_id, int) else None
        if session_id is not None:
            self._send("Runtime.runIfWaitingForDebugger", {}, session_id)
        if "error" in payload:
            LOGGER.warning("a DevTools popup-listener command was rejected")
            return
        if response_id is not None:
            return
        method = payload.get("method")
        params = payload.get("params")
        if not isinstance(params, dict):
            return
        if method == "Target.attachedToTarget":
            self._attach(params)
        elif method == "Target.detachedFromTarget":
            self._target_by_session.pop(str(params.get("sessionId")), None)
        elif method == "Runtime.bindingCalled" and params.get("name") == POPUP_BINDING:
            url = params.get("payload")
            source = self._target_by_session.get(str(payload.get("sessionId")))
            if isinstance(url, str) and source is not None:
                self._on_open(source, url)

    def _attach(self, params: dict[str, object]) -> None:
        session_id = params.get("sessionId")
        target = params.get("targetInfo")
        if not isinstance(session_id, str) or not isinstance(target, dict) or target.get("type") != "page":
            return
        target_id = str(target.get("targetId"))
        self._target_by_session[session_id] = target_id
        # Native popups (e.g. forms targeting a new window) bypass the page
        # hook. Keep their lineage even if the opener closes before its child.
        with self._family_lock:
            if target.get("openerId") in self._family:
                self._family.add(target_id)
        self._send("Runtime.enable", {}, session_id)
        # Without the Page domain Chrome acknowledges but does not run future-document scripts.
        self._send("Page.enable", {}, session_id)
        self._send("Runtime.addBinding", {"name": POPUP_BINDING}, session_id)
        script_command = self._send("Page.addScriptToEvaluateOnNewDocument", {"source": POPUP_SCRIPT}, session_id)
        self._send("Runtime.evaluate", {"expression": POPUP_SCRIPT}, session_id)
        # The renderer stays paused until the init-script command has completed.
        self._resume_by_command[script_command] = session_id

    def _send(self, method: str, params: dict[str, object], session_id: str | None = None) -> int:
        with self._send_lock:
            self._next_id += 1
            command: dict[str, object] = {"id": self._next_id, "method": method, "params": params}
            if session_id is not None:
                command["sessionId"] = session_id
            self._app.send(json.dumps(command))
            return self._next_id

    def _failed(self, _app: websocket.WebSocketApp, error: object) -> None:
        self._fail_startup()
        if not self._closing:
            LOGGER.warning("the DevTools popup listener failed: %s", error)

    def _closed(self, _app: websocket.WebSocketApp, _status: object, _message: object) -> None:
        self._fail_startup()

    def _fail_startup(self) -> None:
        if not self._ready.is_set():
            self._startup_error = True
            self._ready.set()


PageAction = Literal["back", "reload"]


def _page_command(
    ws: websocket.WebSocket, command_id: int, method: str, params: dict[str, object] | None = None
) -> dict[str, object]:
    ws.send(json.dumps({"id": command_id, "method": method, "params": params or {}}))
    while True:
        payload: object = json.loads(ws.recv())
        if not isinstance(payload, dict):
            raise CdpError("invalid DevTools response")
        if payload.get("id") != command_id:
            continue
        result = payload.get("result")
        if "error" in payload or not isinstance(result, dict):
            raise CdpError("DevTools rejected the page command")
        return result


class CdpClient:
    """Talk to Chrome's loopback DevTools HTTP and WebSocket interfaces."""

    def __init__(
        self,
        base_url: str,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = CDP_TIMEOUT_SECONDS,
    ) -> None:
        self._client = httpx.Client(base_url=base_url, transport=transport, timeout=timeout)
        self._timeout = timeout

    def list_page_targets(self) -> list[Target]:
        """Page targets in Chrome's own order; the first one is active."""
        payload = self._json("/json/list")
        if not isinstance(payload, list):
            raise CdpError("the target list is not an array")
        targets = []
        for item in payload:
            if not isinstance(item, dict) or item.get("type") != "page":
                continue
            target_id = item.get("id")
            if not isinstance(target_id, str) or not target_id:
                raise CdpError("a target has no id")
            targets.append(
                Target(
                    id=target_id,
                    title=_text(item.get("title")),
                    url=_text(item.get("url")),
                )
            )
        return targets

    def activate_target(self, target_id: str) -> None:
        # Chrome answers these two endpoints with plain text, not JSON.
        self._request(f"/json/activate/{target_id}")

    def close_target(self, target_id: str) -> None:
        self._request(f"/json/close/{target_id}")

    def create_oauth_target(self) -> str:
        # A blank fullscreen window keeps the relay URL out of argv, HTTP access
        # logs and the browser start file. Chrome returns its exact target ID.
        try:
            with closing(
                websocket.create_connection(self._browser_socket(), timeout=self._timeout, suppress_origin=True)
            ) as ws:
                result = _page_command(
                    ws,
                    1,
                    "Target.createTarget",
                    {
                        "url": "about:blank",
                        "newWindow": True,
                        "windowState": "fullscreen",
                    },
                )
        except (OSError, ValueError, websocket.WebSocketException) as exc:
            raise CdpError("the DevTools window request failed") from exc
        target_id = result.get("targetId")
        if not isinstance(target_id, str) or not target_id:
            raise CdpError("the new DevTools window has no target id")
        return target_id

    def navigate_target(self, target_id: str, url: str) -> None:
        path = f"/devtools/page/{quote(target_id, safe='')}"
        endpoint = self._client.base_url.copy_with(scheme="ws", path=path)
        try:
            with closing(websocket.create_connection(str(endpoint), timeout=self._timeout, suppress_origin=True)) as ws:
                if "errorText" in _page_command(ws, 1, "Page.navigate", {"url": url}):
                    raise CdpError("the sign-in page could not be opened")
        except (OSError, ValueError, websocket.WebSocketException) as exc:
            raise CdpError("the DevTools page request failed") from exc

    def update_page(self, target_id: str, action: PageAction) -> None:
        path = f"/devtools/page/{quote(target_id, safe='')}"
        url = self._client.base_url.copy_with(scheme="ws", path=path)
        try:
            with closing(websocket.create_connection(str(url), timeout=self._timeout, suppress_origin=True)) as ws:
                if action == "reload":
                    _page_command(ws, 1, "Page.reload")
                    return
                history = _page_command(ws, 1, "Page.getNavigationHistory")
                index, entries = history.get("currentIndex"), history.get("entries")
                if type(index) is not int or not isinstance(entries, list):
                    raise CdpError("invalid DevTools navigation history")
                if not entries or index == 0:
                    return
                if not 0 < index < len(entries) or not isinstance(entries[index - 1], dict):
                    raise CdpError("invalid DevTools navigation history")
                entry_id = entries[index - 1].get("id")
                if type(entry_id) is not int:
                    raise CdpError("invalid DevTools navigation entry")
                _page_command(ws, 2, "Page.navigateToHistoryEntry", {"entryId": entry_id})
        except (OSError, ValueError, websocket.WebSocketException) as exc:
            raise CdpError("the DevTools page request failed") from exc

    def monitor_popups(self, on_open: Callable[[str, str], None]) -> PopupMonitor:
        """Intercept target=_blank and window.open in every existing and new page."""
        return PopupMonitor(self._browser_socket(), on_open)

    def _browser_socket(self) -> str:
        payload = self._json("/json/version")
        if not isinstance(payload, dict):
            raise CdpError("the DevTools version is not an object")
        socket_url = payload.get("webSocketDebuggerUrl")
        if not isinstance(socket_url, str) or not socket_url:
            raise CdpError("the DevTools version has no browser WebSocket")
        return socket_url

    def close(self) -> None:
        self._client.close()

    def _request(self, path: str) -> httpx.Response:
        try:
            response = self._client.get(path)
            response.raise_for_status()
            return response
        except httpx.HTTPError as exc:
            raise CdpError("the DevTools endpoint request failed") from exc

    def _json(self, path: str) -> object:
        try:
            return self._request(path).json()
        except ValueError as exc:
            raise CdpError("the DevTools endpoint answered no JSON") from exc


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""
