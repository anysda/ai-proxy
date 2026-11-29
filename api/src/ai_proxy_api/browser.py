"""Browser unit lifecycle and Chrome app-window control.

The API starts the unit through systemd, writes the first page URL to a
root-owned file and reads the resulting tabs over the loopback Chrome DevTools
Protocol. New app windows are requested through a FIFO consumed inside the
unit, whose private X11 namespace stays inaccessible to the API.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import re
import socket
import stat
import subprocess
import threading
import time
import urllib.parse
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from .cdp import CdpClient, CdpError, PageAction, PopupMonitor, Target
from .settings import Settings

LOGGER = logging.getLogger("ai_proxy_api.browser")
READINESS_TIMEOUT_SECONDS = 30.0
READINESS_POLL_SECONDS = 0.05
TAB_TIMEOUT_SECONDS = 10.0
TAB_POLL_SECONDS = 0.1
IDLE_WATCH_INTERVAL_SECONDS = 5.0
LOOPBACK = "127.0.0.1"
BROWSER_START_URL = "https://duckduckgo.com/"
MAX_URL_LENGTH = 2048
TAB_ID_PATTERN = re.compile(r"^[0-9A-Fa-f]{32}$")
# Hosts whose DNS records point at loopback without looking like an IP address.
LOOPBACK_DNS_DOMAINS = ("localtest.me", "lvh.me", "nip.io", "xip.io", "sslip.io", "traefik.me")
INTERNAL_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa")
# Chrome accepts octal, decimal and hexadecimal IPv4 spellings; only the
# canonical dotted-decimal form may reach the private-address check.
NUMERIC_HOST_LABEL = re.compile(r"^(?:0[xX][0-9a-fA-F]+|[0-9]+)$")

BrowserState = Literal["starting", "running", "stopped", "error"]


class BrowserError(RuntimeError):
    """The browser unit or its control channel failed."""


class InvalidUrl(ValueError):
    """The requested page URL is not allowed."""


class InvalidTab(ValueError):
    """The tab id does not name a Chrome page target."""


@dataclass(frozen=True)
class TabsView:
    """The active target id and the tabs in their stable panel order."""

    active: str | None
    tabs: tuple[Target, ...]


@dataclass
class OAuthWindow:
    owner: tuple[str, str]
    expires_at: float
    panel_tabs: TabsView | None = None


class Systemctl(Protocol):
    """The subset of systemd control the API needs."""

    def stop(self, unit: str) -> None: ...

    def restart(self, unit: str) -> None: ...

    def is_active(self, unit: str) -> bool: ...

    def result(self, unit: str) -> str: ...


class Clock(Protocol):
    def now(self) -> float: ...

    def sleep(self, seconds: float) -> None: ...


class Probe(Protocol):
    def wait_ready(self, host: str, port: int, timeout: float) -> bool: ...


class SystemClock:
    def now(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


class SystemctlRunner:
    """Run systemctl without a shell or echoing unit output."""

    def __init__(self, systemctl: str = "systemctl") -> None:
        self._systemctl = systemctl

    def stop(self, unit: str) -> None:
        self._run("stop", unit)

    def restart(self, unit: str) -> None:
        self._run("restart", unit)

    def is_active(self, unit: str) -> bool:
        try:
            result = subprocess.run(
                [self._systemctl, "is-active", "--quiet", unit],
                check=False,
                capture_output=True,
                text=True,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise BrowserError(f"could not query unit {unit}") from exc
        return result.returncode == 0

    def result(self, unit: str) -> str:
        try:
            result = subprocess.run(
                [self._systemctl, "show", "--property=Result", "--value", unit],
                check=False,
                capture_output=True,
                text=True,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise BrowserError(f"could not query unit {unit}") from exc
        if result.returncode != 0:
            raise BrowserError(f"could not query unit {unit}")
        return result.stdout.strip()

    def _run(self, action: str, unit: str) -> None:
        try:
            result = subprocess.run(
                [self._systemctl, action, unit],
                check=False,
                capture_output=True,
                text=True,
                timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise BrowserError(f"could not {action} unit {unit}") from exc
        if result.returncode != 0:
            raise BrowserError(f"could not {action} unit {unit}")


class TcpProbe:
    """TCP readiness probe for the loopback websockify listener."""

    def wait_ready(self, host: str, port: int, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while True:
            try:
                with socket.create_connection((host, port), timeout=1.0):
                    return True
            except OSError:
                pass
            if time.monotonic() >= deadline:
                return False
            time.sleep(READINESS_POLL_SECONDS)


class BrowserManager:
    """Track the unit state and control its Chrome app windows."""

    def __init__(
        self,
        settings: Settings,
        systemctl: Systemctl,
        probe: Probe,
        cdp: CdpClient,
        clock: Clock | None = None,
    ) -> None:
        self._settings = settings
        self._systemctl = systemctl
        self._probe = probe
        self._cdp = cdp
        self._clock = clock or SystemClock()
        self._last_seen = self._clock.now()
        self._state: BrowserState = "stopped"
        # systemd reports Result=exit-code after the SIGTERM of a normal stop;
        # this flag keeps that shutdown from being reported as a crash.
        self._clean_stop = False
        # Every start gets a new number. A delayed stop beacon from the page
        # that has just been left must not kill the browser a new page started.
        self._generation = 0
        self._documents: dict[str, float] = {}
        self._released: dict[str, float] = {}
        self._panel_generation: int | None = None
        self._oauth: OAuthWindow | None = None
        self._order: list[str] = []
        self._popup_monitor: PopupMonitor | None = None
        self._lock = threading.RLock()
        # Starting and stopping the unit must not interleave: a stop that runs
        # inside a start would leave a half-started unit.
        self._op_lock = threading.RLock()

    @property
    def generation(self) -> int:
        return self._generation

    # -- Unit ----------------------------------------------------------

    def status(self) -> BrowserState:
        if self._state == "starting":
            return "starting"
        with self._op_lock:
            if self._systemctl.is_active(self._settings.browser_unit):
                self._clean_stop = False
                self._state = "running"
                return "running"
            if self._state == "error":
                return "error"
            if self._clean_stop:
                self._state = "stopped"
                return "stopped"
            result = self._systemctl.result(self._settings.browser_unit)
            self._state = "stopped" if result in ("", "success", "oom-kill") else "error"
            return self._state

    def acquire(self, document_id: str) -> tuple[BrowserState, int]:
        with self._op_lock:
            self._expire_documents()
            state = self.status()
            if document_id not in self._released:
                if state not in ("starting", "running"):
                    self._panel_generation = self.start(BROWSER_START_URL)
                    state = "running"
                self.touch()
                self._documents[document_id] = self._last_seen
            return state, self._generation

    def release(self, document_id: str) -> None:
        with self._op_lock:
            self._expire_documents()
            # pagehide can beat the original acquire through the HTTP worker pool.
            self._released[document_id] = self._clock.now()
            owned = self._documents.pop(document_id, None)
            if (
                owned is not None
                and not self._documents
                and self._oauth is None
                and self._panel_generation == self._generation
            ):
                self.stop(self._generation)

    def _expire_documents(self) -> None:
        cutoff = self._clock.now() - self._settings.browser_idle_seconds
        self._documents = {key: seen for key, seen in self._documents.items() if seen >= cutoff}
        self._released = {key: seen for key, seen in self._released.items() if seen >= cutoff}

    @property
    def signing_in(self) -> bool:
        return self._oauth is not None

    def start_oauth(self, url: str, provider: str, state: str, lifetime: float) -> int:
        with self._op_lock, self._lock:
            if self._oauth is not None:
                raise BrowserError("another sign-in is in progress")
            if self.status() != "running":
                self._panel_generation = self.start(BROWSER_START_URL)
            flow = OAuthWindow((provider, state), self._clock.now() + lifetime)
            self._oauth = flow
            try:
                if self._popup_monitor is None:
                    self._popup_monitor = self._cdp.monitor_popups(self._open_linked_tab)
                flow.panel_tabs = self._current()
                target = self._cdp.create_oauth_target()
                self._popup_monitor.track_family(target)
                self._cdp.navigate_target(target, url)
                self._cdp.activate_target(target)
            except (CdpError, BrowserError) as exc:
                self.stop_oauth(provider, state)
                raise BrowserError("could not open the sign-in window") from exc
            self.touch()
            return self._generation

    def stop_oauth(self, provider: str, state: str) -> None:
        with self._op_lock, self._lock:
            flow = self._oauth
            if flow is None or flow.owner != (provider, state):
                return
            # Keep ownership on failure so the watcher retries the exact target.
            flow.expires_at = self._clock.now()
            deadline = self._clock.now() + TAB_TIMEOUT_SECONDS
            closing: set[str] = set()
            while True:
                targets = {tab.id for tab in self._targets()}
                owned = targets & self._oauth_targets()
                if not owned:
                    break
                for target_id in owned - closing:
                    self._call(self._cdp.close_target, target_id)
                    closing.add(target_id)
                if self._clock.now() >= deadline:
                    raise BrowserError("the sign-in window did not close")
                self._clock.sleep(TAB_POLL_SECONDS)
            previous = flow.panel_tabs.active if flow.panel_tabs else None
            if previous is not None and previous in targets:
                self._call(self._cdp.activate_target, previous)
            if self._popup_monitor:
                self._popup_monitor.track_family(None)
            self._oauth = None
            if not self._documents and self._panel_generation == self._generation:
                self.stop(self._generation)

    def start(self, url: str) -> int:
        with self._op_lock:
            self._close_popup_monitor()
            self._generation += 1
            self._documents.clear()
            self._oauth = None
            LOGGER.info(
                "browser start unit=%s generation=%d host=%s",
                self._settings.browser_unit,
                self._generation,
                urllib.parse.urlsplit(url).netloc or "-",
            )
            self._state = "starting"
            self._clean_stop = False
            self._order.clear()
            self.touch()
            try:
                self._write_url(url)
                self._systemctl.restart(self._settings.browser_unit)
                ready = self._probe.wait_ready(LOOPBACK, self._settings.browser_port, READINESS_TIMEOUT_SECONDS)
                if not ready:
                    raise BrowserError("the browser did not become ready within 30 seconds")
                try:
                    self._popup_monitor = self._cdp.monitor_popups(self._open_linked_tab)
                except CdpError as exc:
                    raise BrowserError("the browser did not accept the DevTools popup listener") from exc
            except BrowserError:
                self._state = "error"
                with suppress(BrowserError):
                    self._systemctl.stop(self._settings.browser_unit)
                raise
            self._state = "running"
            return self._generation

    def stop(self, generation: int | None = None) -> None:
        with self._op_lock:
            if generation is not None and generation != self._generation:
                LOGGER.info("browser stop ignored: stale generation=%s current=%d", generation, self._generation)
                return
            LOGGER.info("browser stop unit=%s generation=%d", self._settings.browser_unit, self._generation)
            self._close_popup_monitor()
            try:
                self._systemctl.stop(self._settings.browser_unit)
            except BrowserError:
                self._clean_stop = False
                self._state = "error"
                raise
            self._clean_stop = True
            self._oauth = None
            self._documents.clear()
            self._panel_generation = None
            self._state = "stopped"
            self._order.clear()
            self.touch()

    # -- Tabs ----------------------------------------------------------

    def tabs(self) -> TabsView:
        with self._lock:
            return self._current()

    def create_tab(self, url: str) -> TabsView:
        with self._lock:
            self._require_panel_control()
            existing = {tab.id for tab in self._current().tabs}
            tab_id = self._open_window(url, existing)
            self._call(self._cdp.activate_target, tab_id)
            return self._current()

    def activate_tab(self, tab_id: str) -> TabsView:
        with self._lock:
            self._require_panel_control()
            if not any(tab.id == tab_id for tab in self._current().tabs):
                raise InvalidTab("the tab is not open")
            self._call(self._cdp.activate_target, tab_id)
            return self._current()

    def close_tab(self, tab_id: str) -> TabsView:
        with self._lock:
            self._require_panel_control()
            view = self._current()
            if not any(tab.id == tab_id for tab in view.tabs):
                raise InvalidTab("the tab is not open")
            if len(view.tabs) == 1:
                replacement = self._open_window(BROWSER_START_URL, {tab_id})
                self._call(self._cdp.activate_target, replacement)
            self._call(self._cdp.close_target, tab_id)
            # Chrome acknowledges the close before removing the target from its list.
            deadline = self._clock.now() + TAB_TIMEOUT_SECONDS
            while True:
                view = self._current()
                if not any(tab.id == tab_id for tab in view.tabs):
                    return view
                if self._clock.now() >= deadline:
                    raise BrowserError("the browser did not close the tab within 10 seconds")
                self._clock.sleep(TAB_POLL_SECONDS)

    def navigate(self, url: str) -> TabsView:
        """Open a new app window at ``url`` and close the previously active one."""
        with self._lock:
            self._require_panel_control()
            view = self._current()
            previous = view.active
            self._open_window(url, {tab.id for tab in view.tabs})
            if previous is not None:
                self._call(self._cdp.close_target, previous)
                self._order = [item for item in self._order if item != previous]
            return self._current(frozenset() if previous is None else frozenset({previous}))

    def update_active_page(self, action: PageAction) -> TabsView:
        with self._lock:
            self._require_panel_control()
            view = self._current()
            if view.active is None:
                raise InvalidTab("no tab is open")
            self._call(lambda tab_id: self._cdp.update_page(tab_id, action), view.active)
            return self._current()

    # -- Heartbeat -----------------------------------------------------

    def touch(self) -> None:
        self._last_seen = self._clock.now()

    def idle_expired(self) -> bool:
        return self._clock.now() - self._last_seen > self._settings.browser_idle_seconds

    def stop_if_idle(self) -> bool:
        with self._op_lock:
            if self._oauth is not None:
                if self._clock.now() < self._oauth.expires_at:
                    return False
                self.stop_oauth(*self._oauth.owner)
            if not self.idle_expired() or self.status() not in ("starting", "running"):
                return False
            LOGGER.info("stopping idle browser unit %s", self._settings.browser_unit)
            self.stop()
            return True

    async def idle_watcher(self, interval: float = IDLE_WATCH_INTERVAL_SECONDS) -> None:
        while True:
            await asyncio.sleep(interval)
            try:
                await asyncio.to_thread(self.stop_if_idle)
            except BrowserError:
                LOGGER.warning("could not stop the idle browser unit")

    # -- Internals -----------------------------------------------------

    def _current(self, exclude: frozenset[str] = frozenset()) -> TabsView:
        # New native popups may already appear in /json/list before the opener
        # event arrives. Never expose their URL/title in a heartbeat response.
        if self._oauth and self._oauth.panel_tabs is not None:
            return self._oauth.panel_tabs
        visible = [tab for tab in self._targets() if tab.id not in exclude]
        ids = [tab.id for tab in visible]
        self._order = [item for item in self._order if item in ids]
        self._order.extend(item for item in ids if item not in self._order)
        by_id = {tab.id: tab for tab in visible}
        tabs = tuple(by_id[item] for item in self._order)
        return TabsView(active=visible[0].id if visible else None, tabs=tabs)

    def _require_panel_control(self) -> None:
        if self._oauth is not None:
            raise BrowserError("the sign-in window has the browser focus")

    def _oauth_targets(self) -> set[str]:
        if self._oauth is None or self._popup_monitor is None:
            return set()
        return self._popup_monitor.family()

    def _targets(self) -> list[Target]:
        try:
            return self._cdp.list_page_targets()
        except CdpError as exc:
            raise BrowserError("the browser did not answer the DevTools request") from exc

    def _call(self, action: Callable[[str], None], tab_id: str) -> None:
        try:
            action(tab_id)
        except CdpError as exc:
            raise BrowserError("the browser did not answer the DevTools request") from exc

    def _open_window(self, url: str, existing: set[str]) -> str:
        self._send_action(f"new-tab\t{url}")
        deadline = self._clock.now() + TAB_TIMEOUT_SECONDS
        while True:
            for tab in self._targets():
                if tab.id not in existing:
                    return tab.id
            if self._clock.now() >= deadline:
                raise BrowserError("the browser did not open a tab within 10 seconds")
            self._clock.sleep(TAB_POLL_SECONDS)

    def _open_linked_tab(self, source: str, url: str) -> None:
        try:
            url = validate_url(url)
            with self._lock:
                if source in self._oauth_targets():
                    self._call(lambda target: self._cdp.navigate_target(target, url), source)
                elif any(tab.id == source for tab in self._current().tabs):
                    self.create_tab(url)
        except (BrowserError, InvalidUrl) as exc:
            LOGGER.warning("linked tab was not opened: %s", type(exc).__name__)

    def _close_popup_monitor(self) -> None:
        if self._popup_monitor is None:
            return
        self._popup_monitor.close()
        self._popup_monitor = None

    def _send_action(self, action: str) -> None:
        path: Path = self._settings.browser_action_file
        descriptor: int | None = None
        try:
            flags = os.O_WRONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(path, flags)
            if not stat.S_ISFIFO(os.fstat(descriptor).st_mode):
                raise BrowserError("the browser action path is not a FIFO")
            payload = (action + "\n").encode("utf-8")
            if os.write(descriptor, payload) != len(payload):
                raise BrowserError("could not write the browser action")
        except OSError as exc:
            raise BrowserError("could not write the browser action") from exc
        finally:
            if descriptor is not None:
                with suppress(OSError):
                    os.close(descriptor)

    def _write_url(self, url: str) -> None:
        # The API unit runs with an empty capability bounding set, so it cannot
        # chown a fresh file to the browser group. The installer creates
        # ``browser-url`` as root:browser 0640 once; the API only rewrites the
        # content in place, and the unit reads the file when it starts.
        path: Path = self._settings.browser_url_file
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            existed = path.exists()
            path.write_text(url + "\n", encoding="utf-8")
            if not existed:
                # Before the first install no file exists; keep it readable so
                # the browser still starts, and let the next install tighten it.
                with suppress(PermissionError):
                    path.chmod(0o644)
        except OSError as exc:
            raise BrowserError("could not write the browser URL file") from exc


def validate_url(raw: str) -> str:
    """Return the URL when it is a public http(s) page, raise otherwise."""
    if not raw or len(raw) > MAX_URL_LENGTH:
        raise InvalidUrl("the URL length is not allowed")
    if any(char.isspace() or not char.isprintable() for char in raw):
        raise InvalidUrl("the URL contains whitespace or control characters")
    try:
        parsed = urllib.parse.urlsplit(raw)
    except ValueError as exc:
        raise InvalidUrl("the URL cannot be parsed") from exc
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise InvalidUrl("the URL must use http or https")
    if parsed.username is not None or parsed.password is not None:
        raise InvalidUrl("the URL must not carry user information")
    _reject_private_host(parsed.hostname)
    return raw


def validate_tab_id(raw: str) -> str:
    """Return the id when it looks like a Chrome target id, raise otherwise."""
    if not TAB_ID_PATTERN.fullmatch(raw):
        raise InvalidTab("the tab id is not a Chrome target id")
    return raw


def _reject_private_host(host: str) -> None:
    lowered = host.lower().rstrip(".")
    if not lowered:
        raise InvalidUrl("the URL host is empty")
    if "%" in lowered:
        # An IPv6 zone id would address a link-local interface; no canonical
        # host name carries a percent sign.
        raise InvalidUrl("the URL host is not a canonical name")
    if lowered == "localhost" or lowered.endswith(INTERNAL_HOST_SUFFIXES):
        raise InvalidUrl("localhost is not a public page")
    if any(lowered == domain or lowered.endswith(f".{domain}") for domain in LOOPBACK_DNS_DOMAINS):
        raise InvalidUrl("the URL host resolves to a loopback address")
    numeric = all(NUMERIC_HOST_LABEL.fullmatch(label) for label in lowered.split("."))
    try:
        address = ipaddress.ip_address(lowered)
    except ValueError as exc:
        if numeric:
            raise InvalidUrl("the URL host is not a canonical IP address") from exc
        return
    private_flags = (address.is_loopback, address.is_private, address.is_link_local, address.is_reserved)
    if any(private_flags) or address.is_unspecified or address.is_multicast:
        raise InvalidUrl("the URL points into a private network")
