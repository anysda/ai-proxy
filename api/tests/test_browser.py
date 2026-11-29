"""Browser unit lifecycle, tab ordering and app-window control."""

from __future__ import annotations

import asyncio
import errno
import os
import socket
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from ai_proxy_api.browser import (
    BROWSER_START_URL,
    BrowserError,
    BrowserManager,
    InvalidTab,
    InvalidUrl,
    SystemctlRunner,
    TcpProbe,
    validate_tab_id,
    validate_url,
)
from ai_proxy_api.cdp import CdpError, PageAction, Target
from ai_proxy_api.settings import Settings

from .conftest import FakeClock, FakeProbe, FakeSystemctl, make_settings


def target(number: int, url: str = "https://example.com/") -> Target:
    return Target(id=f"{number:032X}", title=f"Page {number}", url=url)


class FakePopupMonitor:
    def __init__(self, cdp: FakeCdp) -> None:
        self._cdp = cdp
        self._family: set[str] = set()

    def family(self) -> set[str]:
        return self._family.copy()

    def track_family(self, root: str | None) -> None:
        self._family = {root} if root else set()

    def close(self) -> None:
        self._cdp.popup_open = None


class FakeCdp:
    """In-memory DevTools endpoint; Chrome's first target is the active one."""

    def __init__(self, targets: list[Target] | None = None) -> None:
        self.targets = list(targets or [])
        self.activated: list[str] = []
        self.page_actions: list[tuple[str, PageAction]] = []
        self.closed: list[str] = []
        self.fail = False
        self.popup_open: Callable[[str, str], None] | None = None

    def monitor_popups(self, on_open: Callable[[str, str], None]) -> FakePopupMonitor:
        self.popup_open = on_open
        return FakePopupMonitor(self)

    def open_popup(self, url: str) -> None:
        assert self.popup_open is not None
        self.popup_open(self.targets[0].id, url)

    def list_page_targets(self) -> list[Target]:
        if self.fail:
            raise CdpError("the DevTools endpoint is unreachable")
        return list(self.targets)

    def create_oauth_target(self) -> str:
        blank = target(99, "about:blank")
        self.targets.insert(0, blank)
        return blank.id

    def navigate_target(self, target_id: str, url: str) -> None:
        self.targets = [replace(tab, url=url) if tab.id == target_id else tab for tab in self.targets]

    def update_page(self, target_id: str, action: PageAction) -> None:
        self.page_actions.append((target_id, action))

    def activate_target(self, target_id: str) -> None:
        if self.fail:
            raise CdpError("the DevTools endpoint is unreachable")
        self.activated.append(target_id)
        self.targets.sort(key=lambda item: item.id != target_id)

    def close_target(self, target_id: str) -> None:
        if self.fail:
            raise CdpError("the DevTools endpoint is unreachable")
        self.closed.append(target_id)
        self.targets = [item for item in self.targets if item.id != target_id]


def make_manager(
    settings: Settings,
    *,
    systemctl: FakeSystemctl | None = None,
    probe: FakeProbe | None = None,
    cdp: FakeCdp | None = None,
    clock: FakeClock | None = None,
) -> BrowserManager:
    return BrowserManager(
        settings,
        systemctl or FakeSystemctl(),
        probe or FakeProbe(),
        cdp or FakeCdp(),  # type: ignore[arg-type]
        clock or FakeClock(),
    )


@pytest.mark.parametrize("action", ["back", "reload"])
def test_page_action_targets_the_active_tab_not_the_first_panel_tab(tmp_path: Path, action: PageAction) -> None:
    first, second = target(1), target(2)
    cdp = FakeCdp([first, second])
    manager = make_manager(make_settings(tmp_path), cdp=cdp)
    activated = manager.activate_tab(second.id)
    assert activated.tabs == (first, second)
    assert manager.update_active_page(action) == activated
    assert cdp.page_actions == [(second.id, action)]


def test_page_action_without_a_tab_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(InvalidTab):
        make_manager(make_settings(tmp_path)).update_active_page("reload")


def test_start_writes_the_url_and_waits_for_readiness(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    systemctl = FakeSystemctl()
    probe = FakeProbe()
    manager = make_manager(settings, systemctl=systemctl, probe=probe)

    manager.start(BROWSER_START_URL)

    assert settings.browser_url_file.read_text() == f"{BROWSER_START_URL}\n"
    assert BROWSER_START_URL == "https://duckduckgo.com/"
    assert ("restart", "ai-proxy-browser") in systemctl.actions
    assert probe.calls == [("127.0.0.1", 8444, 30.0)]
    assert manager.status() == "running"


def test_start_keeps_the_installed_url_file_mode(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    path = settings.browser_url_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("https://old.example/\n", encoding="utf-8")
    path.chmod(0o640)
    manager = make_manager(settings)

    manager.start(BROWSER_START_URL)

    assert path.read_text() == f"{BROWSER_START_URL}\n"
    assert path.stat().st_mode & 0o777 == 0o640


def test_start_reports_a_readiness_timeout_and_stops_the_unit(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    systemctl = FakeSystemctl()
    manager = make_manager(settings, systemctl=systemctl, probe=FakeProbe(ready=False))
    with pytest.raises(BrowserError, match="did not become ready within 30 seconds"):
        manager.start("https://claude.ai/login")
    assert settings.browser_url_file.read_text() == "https://claude.ai/login\n"
    assert ("stop", "ai-proxy-browser") in systemctl.actions
    assert manager.status() == "error"


def test_systemctl_failures_are_browser_errors(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    systemctl = FakeSystemctl()
    systemctl.fail = True
    manager = make_manager(settings, systemctl=systemctl)
    with pytest.raises(BrowserError):
        manager.start(BROWSER_START_URL)


def test_missing_systemctl_binary_is_a_browser_error() -> None:
    runner = SystemctlRunner("ai-proxy-no-such-systemctl")
    with pytest.raises(BrowserError):
        runner.stop("ai-proxy-browser")
    with pytest.raises(BrowserError):
        runner.is_active("ai-proxy-browser")
    with pytest.raises(BrowserError):
        runner.result("ai-proxy-browser")


def test_idle_and_manual_stop_both_end_in_a_stopped_state(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    clock = FakeClock()
    systemctl = FakeSystemctl()
    manager = make_manager(settings, systemctl=systemctl, clock=clock)
    manager.start(BROWSER_START_URL)
    assert not manager.idle_expired()

    clock.advance(settings.browser_idle_seconds + 1)
    systemctl.unit_result = "exit-code"
    assert manager.stop_if_idle() is True
    assert manager.status() == "stopped"
    assert manager.stop_if_idle() is False

    manager.start(BROWSER_START_URL)
    manager.stop()
    systemctl.unit_result = "exit-code"
    assert manager.status() == "stopped"


def test_a_crash_after_a_clean_stop_is_still_an_error(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    systemctl = FakeSystemctl()
    manager = make_manager(settings, systemctl=systemctl)
    manager.start(BROWSER_START_URL)
    manager.stop()
    assert manager.status() == "stopped"

    manager.start(BROWSER_START_URL)
    systemctl.active[settings.browser_unit] = False
    systemctl.unit_result = "exit-code"
    assert manager.status() == "error"


def test_oom_stop_is_distinguished_from_an_error(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    systemctl = FakeSystemctl()
    manager = make_manager(settings, systemctl=systemctl)
    manager.start(BROWSER_START_URL)
    systemctl.active[settings.browser_unit] = False
    systemctl.unit_result = "oom-kill"
    assert manager.status() == "stopped"

    systemctl.unit_result = "exit-code"
    assert manager.status() == "error"


def test_heartbeat_keeps_the_browser_alive(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    clock = FakeClock()
    manager = make_manager(settings, clock=clock)
    manager.start(BROWSER_START_URL)
    clock.advance(settings.browser_idle_seconds - 10)
    manager.touch()
    clock.advance(settings.browser_idle_seconds - 10)
    assert not manager.idle_expired()


def test_idle_watcher_stops_the_browser(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    clock = FakeClock()
    manager = make_manager(settings, clock=clock)
    manager.start(BROWSER_START_URL)
    clock.advance(settings.browser_idle_seconds + 1)

    async def scenario() -> None:
        task = asyncio.create_task(manager.idle_watcher(interval=0.005))
        for _ in range(100):
            if manager.status() != "running":
                break
            await asyncio.sleep(0.005)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert manager.status() == "stopped"


def test_tabs_keep_a_stable_order_and_active_is_chromes_first(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    first, second, third = target(1), target(2), target(3)
    cdp = FakeCdp([first, second])
    manager = make_manager(settings, cdp=cdp)

    view = manager.tabs()
    assert [tab.id for tab in view.tabs] == [first.id, second.id]
    assert view.active == first.id

    cdp.activate_target(second.id)
    view = manager.tabs()
    assert [tab.id for tab in view.tabs] == [first.id, second.id]
    assert view.active == second.id

    cdp.targets = [second, first, third]
    view = manager.tabs()
    assert [tab.id for tab in view.tabs] == [first.id, second.id, third.id]

    cdp.targets = [second, third]
    view = manager.tabs()
    assert [tab.id for tab in view.tabs] == [second.id, third.id]
    assert view.active == second.id


def test_tabs_are_empty_without_targets(tmp_path: Path) -> None:
    manager = make_manager(make_settings(tmp_path))
    view = manager.tabs()
    assert view.active is None
    assert view.tabs == ()


def test_create_tab_writes_the_action_and_waits_for_the_new_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = target(1)
    cdp = FakeCdp([first])
    manager = make_manager(make_settings(tmp_path), cdp=cdp)
    actions: list[str] = []

    def send(action: str) -> None:
        actions.append(action)
        cdp.targets.insert(0, target(2))

    monkeypatch.setattr(manager, "_send_action", send)
    view = manager.create_tab("https://example.com/new")

    assert actions == ["new-tab\thttps://example.com/new"]
    assert [tab.id for tab in view.tabs] == [first.id, target(2).id]
    assert view.active == target(2).id


def test_gmail_popup_opens_and_activates_an_app_tab(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gmail = target(1, "https://mail.google.com/mail/u/0/#inbox/message-id")
    anthropic = target(2, "https://claude.ai/login?returnTo=%2Fsettings")
    cdp = FakeCdp([gmail])
    manager = make_manager(make_settings(tmp_path), cdp=cdp)
    monkeypatch.setattr(manager, "_send_action", lambda action: cdp.targets.insert(0, anthropic))
    manager.start(gmail.url)

    cdp.open_popup(anthropic.url)

    view = manager.tabs()
    assert [tab.url for tab in view.tabs] == [gmail.url, anthropic.url]
    assert view.active == anthropic.id
    assert cdp.activated == [anthropic.id]
    manager.stop()
    assert cdp.popup_open is None


def test_create_tab_times_out_without_a_new_target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manager = make_manager(make_settings(tmp_path), cdp=FakeCdp([target(1)]))
    monkeypatch.setattr(manager, "_send_action", lambda action: None)
    with pytest.raises(BrowserError, match="did not open a tab within 10 seconds"):
        manager.create_tab("https://example.com/new")


@pytest.mark.parametrize("error_number", [errno.ENOENT, errno.ENXIO, errno.EAGAIN])
def test_create_tab_reports_fifo_open_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error_number: int,
) -> None:
    manager = make_manager(make_settings(tmp_path))

    def fail_open(*args: object, **kwargs: object) -> int:
        raise OSError(error_number, "no reader")

    monkeypatch.setattr("ai_proxy_api.browser.os.open", fail_open)
    with pytest.raises(BrowserError, match="could not write"):
        manager.create_tab("https://example.com/")


def test_create_tab_writes_the_fifo_payload(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    manager = make_manager(settings, cdp=FakeCdp([target(1)]))
    os.mkfifo(settings.browser_action_file, 0o660)
    descriptor = os.open(settings.browser_action_file, os.O_RDWR | os.O_NONBLOCK)
    try:
        with pytest.raises(BrowserError, match="did not open a tab"):
            manager.create_tab("https://example.com/new")
        assert os.read(descriptor, 64) == b"new-tab\thttps://example.com/new\n"
    finally:
        os.close(descriptor)


def test_create_tab_rejects_a_non_fifo(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    manager = make_manager(settings)
    settings.browser_action_file.write_text("not a fifo")
    with pytest.raises(BrowserError, match="not a FIFO"):
        manager.create_tab("https://example.com/")


def test_activate_tab_uses_the_devtools_endpoint(tmp_path: Path) -> None:
    first, second = target(1), target(2)
    cdp = FakeCdp([first, second])
    manager = make_manager(make_settings(tmp_path), cdp=cdp)

    view = manager.activate_tab(second.id)

    assert cdp.activated == [second.id]
    assert view.active == second.id
    assert [tab.id for tab in view.tabs] == [first.id, second.id]
    with pytest.raises(InvalidTab):
        manager.activate_tab(target(9).id)


def test_close_tab_removes_one_of_several(tmp_path: Path) -> None:
    first, second = target(1), target(2)
    cdp = FakeCdp([first, second])
    manager = make_manager(make_settings(tmp_path), cdp=cdp)

    view = manager.close_tab(first.id)

    assert cdp.closed == [first.id]
    assert [tab.id for tab in view.tabs] == [second.id]
    assert view.active == second.id


def test_last_tab_is_replaced_before_the_old_target_closes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    first, replacement = target(1), target(2, BROWSER_START_URL)
    cdp = FakeCdp([first])
    manager = make_manager(make_settings(tmp_path), cdp=cdp)

    def open_window(action: str) -> None:
        assert cdp.targets == [first]
        assert action == f"new-tab\t{BROWSER_START_URL}"
        cdp.targets.append(replacement)

    monkeypatch.setattr(manager, "_send_action", open_window)
    view = manager.close_tab(first.id)
    assert cdp.closed == [first.id]
    assert cdp.activated == [replacement.id]
    assert cdp.targets == [replacement]
    assert view.active == replacement.id
    assert view == manager.tabs()


@pytest.mark.parametrize("failure", ["open", "activate", "close", "still_open"])
def test_failed_replacement_keeps_the_old_tab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str) -> None:
    first, replacement = target(1), target(2, BROWSER_START_URL)
    cdp = FakeCdp([first])
    manager = make_manager(make_settings(tmp_path), cdp=cdp)

    def fail(target_id: str) -> None:
        raise CdpError("unavailable")

    def open_window(action: str) -> None:
        if failure != "open":
            cdp.targets.append(replacement)

    monkeypatch.setattr(manager, "_send_action", open_window)
    if failure == "still_open":
        monkeypatch.setattr(cdp, "close_target", lambda target_id: None)
    elif failure != "open":
        monkeypatch.setattr(cdp, failure + "_target", fail)
    with pytest.raises(BrowserError):
        manager.close_tab(first.id)
    assert first in manager.tabs().tabs


def test_close_tab_refuses_unknown_ids(tmp_path: Path) -> None:
    manager = make_manager(make_settings(tmp_path), cdp=FakeCdp([target(1)]))
    with pytest.raises(InvalidTab):
        manager.close_tab(target(9).id)


def test_navigate_opens_a_new_app_window_and_closes_the_old_one(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = target(1)
    cdp = FakeCdp([first])
    manager = make_manager(make_settings(tmp_path), cdp=cdp)
    monkeypatch.setattr(manager, "_send_action", lambda action: cdp.targets.insert(0, target(2)))

    view = manager.navigate("https://example.com/next")

    assert cdp.closed == [first.id]
    assert [tab.id for tab in view.tabs] == [target(2).id]
    assert view.active == target(2).id


def test_navigate_from_an_empty_list_does_not_close_anything(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cdp = FakeCdp()
    manager = make_manager(make_settings(tmp_path), cdp=cdp)
    monkeypatch.setattr(manager, "_send_action", lambda action: cdp.targets.insert(0, target(1)))

    view = manager.navigate("https://example.com/")

    assert cdp.closed == []
    assert view.active == target(1).id


def test_devtools_failures_are_browser_errors(tmp_path: Path) -> None:
    cdp = FakeCdp([target(1)])
    cdp.fail = True
    manager = make_manager(make_settings(tmp_path), cdp=cdp)
    with pytest.raises(BrowserError, match="did not answer"):
        manager.tabs()
    with pytest.raises(BrowserError, match="did not answer"):
        manager.create_tab("https://example.com/")


def test_url_write_failure_is_a_browser_error(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    blocked = tmp_path / "blocked"
    blocked.write_text("x")
    manager = make_manager(replace(settings, browser_url_file=blocked / "url"))
    with pytest.raises(BrowserError):
        manager.start(BROWSER_START_URL)


@pytest.mark.parametrize(
    "url",
    [
        "https://duckduckgo.com/",
        "http://example.com/path?q=1#fragment",
        "https://sub.example.com:8443/a",
        "https://example.com",
    ],
)
def test_validate_url_accepts_public_pages(url: str) -> None:
    assert validate_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "ftp://example.com/",
        "https://",
        " https://duckduckgo.com/",
        "https://duckduckgo.com/ ",
        "https://exa mple.com/",
        "https://example.com/\n",
        "https://user:secret@example.com/",
        "https://user@example.com/",
        "https://localhost/",
        "https://LOCALHOST:8443/",
        "https://app.localhost/",
        "https://printer.local/",
        "https://service.internal/",
        "https://router.lan/",
        "https://home.home.arpa/",
        "http://127.0.0.1/",
        "http://127.0.0.1./",
        "http://127.1:2019/config/",
        "http://2130706433:2019/config/",
        "http://0x7f000001:2019/config/",
        "http://017700000001:2019/config/",
        "http://0x7f.0.0.1:2019/config/",
        "http://[fe80::1%25eth0]/",
        "http://127.0.0.1%00.example.com/",
        "http://localtest.me:2019/config/",
        "http://LOCALTEST.ME.:2019/config/",
        "http://lvh.me/",
        "http://127.0.0.1.nip.io:2019/config/",
        "http://foo.xip.io/",
        "http://sslip.io/",
        "http://traefik.me/",
        "http://10.0.0.1/",
        "http://192.168.1.1/",
        "http://169.254.169.254/",
        "http://0.0.0.0/",
        "http://224.0.0.1/",
        "http://[::1]/",
        "https://" + "a" * 2050,
    ],
)
def test_validate_url_rejects_local_and_malformed_pages(url: str) -> None:
    with pytest.raises(InvalidUrl):
        validate_url(url)


@pytest.mark.parametrize("tab_id", ["A" * 32, "0f1e2d3c4b5a69788796a5b4c3d2e1f0"])
def test_validate_tab_id_accepts_chrome_targets(tab_id: str) -> None:
    assert validate_tab_id(tab_id) == tab_id


@pytest.mark.parametrize("tab_id", ["", "A" * 31, "A" * 33, "g" * 32, "A" * 31 + "-", "../tabs"])
def test_validate_tab_id_rejects_other_ids(tab_id: str) -> None:
    with pytest.raises(InvalidTab):
        validate_tab_id(tab_id)


def test_tcp_probe_accepts_a_listening_socket_and_rejects_a_closed_port() -> None:
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    host, port = server.getsockname()[:2]
    try:
        assert TcpProbe().wait_ready(host, int(port), timeout=0.5)
    finally:
        server.close()

    closed = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    closed.bind(("127.0.0.1", 0))
    closed_host, closed_port = closed.getsockname()[:2]
    closed.close()
    assert TcpProbe().wait_ready(closed_host, int(closed_port), timeout=0.2) is False
