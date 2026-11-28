"""CLI behaviour: output contracts, exit codes and the installer session."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ai_proxy_api import auth, snapshot, status
from ai_proxy_api.__main__ import main
from ai_proxy_api.app import create_app
from ai_proxy_api.db import Database
from ai_proxy_api.settings import Settings

from .conftest import FakeBrowser, FakeRelay


def configure_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, str]:
    data = tmp_path / "data"
    values = {
        "AI_PROXY_IP": "203.0.113.7",
        "AI_PROXY_ETC": str(tmp_path / "etc"),
        "AI_PROXY_DATA": str(data),
        "AI_PROXY_OPT": str(tmp_path / "opt"),
        "AI_PROXY_DB": str(data / "panel.db"),
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    return values


def test_help_exits_zero() -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--help"])
    assert exit_info.value.code == 0


def test_init_prints_the_password_exactly_once(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_env(monkeypatch, tmp_path)
    assert main(["init"]) == 0
    captured = capsys.readouterr()
    lines = captured.out.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("PASSWORD=")
    password = lines[0].split("=", 1)[1]
    assert auth.password_problems(password) == []
    assert captured.err == ""

    assert main(["init"]) == 0
    second = capsys.readouterr()
    assert second.out == ""
    assert second.err == ""


def test_migrate_check_exit_codes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_env(monkeypatch, tmp_path)
    assert main(["init"]) == 0
    capsys.readouterr()
    assert main(["migrate"]) == 0
    assert main(["migrate", "--check"]) == 0
    with Database(tmp_path / "data" / "panel.db").session() as connection:
        connection.execute("UPDATE schema_migrations SET sha256 = 'tampered'")
    assert main(["migrate", "--check"]) == 1
    assert "error:" in capsys.readouterr().err


def test_verify_session_authenticates_and_can_be_revoked(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_env(monkeypatch, tmp_path)
    assert main(["init"]) == 0
    capsys.readouterr()

    assert main(["verify-session"]) == 0
    captured = capsys.readouterr()
    assert captured.out.startswith("SESSION=")
    raw_token = captured.out.strip().split("=", 1)[1]
    assert raw_token

    settings = Settings(
        ip="127.0.0.1",
        panel_origin="https://127.0.0.1",
        allowed_hosts=("127.0.0.1",),
        db_path=tmp_path / "data" / "panel.db",
        cookie_secure=False,
        stream_url="https://127.0.0.1:8443/websockify",
        claude_relay_url="http://127.0.0.1:18317",
        claude_secret_file=tmp_path / "unused-claude.key",
        openai_relay_url="http://127.0.0.1:18318",
        openai_secret_file=tmp_path / "unused-openai.key",
        browser_unit="ai-proxy-browser",
        browser_port=8444,
        browser_url_file=tmp_path / "browser-url",
        browser_idle_seconds=300,
        log_level="info",
    )
    app = create_app(
        settings,
        relay_factory=lambda provider: FakeRelay(),  # type: ignore[return-value]
        browser=FakeBrowser(),  # type: ignore[arg-type]
        start_watcher=False,
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        client.cookies.set(auth.SESSION_COOKIE, raw_token)
        assert client.get("/api/session").json() == {"authenticated": True}
        assert main(["verify-session", "--revoke"]) == 0
        assert capsys.readouterr().out == ""
        client.cookies.set(auth.SESSION_COOKIE, raw_token)
        assert client.get("/api/session").json() == {"authenticated": False}


def test_snapshot_and_restore_commands(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_env(monkeypatch, tmp_path)
    assert main(["init"]) == 0
    capsys.readouterr()
    assert main(["snapshot"]) == 0
    output = capsys.readouterr().out.strip()
    snapshot_dir = Path(output)
    assert snapshot_dir.is_dir()
    assert (snapshot_dir / "panel.db").is_file()
    assert main(["restore", str(snapshot_dir)]) == 0


def test_status_and_doctor_output(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_env(monkeypatch, tmp_path)
    assert main(["init"]) == 0
    captured = capsys.readouterr()
    password = captured.out.strip().split("=", 1)[1]
    relay_secret = (tmp_path / "data" / "secrets" / "relay-claude.key").read_text().strip()

    assert main(["status"]) == 0
    status_output = capsys.readouterr().out
    assert "Address: https://" in status_output
    assert password not in status_output
    assert relay_secret not in status_output

    doctor_code = main(["doctor"])
    doctor_output = capsys.readouterr().out
    assert doctor_code in (0, 1)
    assert "OK" in doctor_output or "FAIL" in doctor_output
    assert password not in doctor_output
    assert relay_secret not in doctor_output


def test_no_command_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 1
    assert "usage:" in capsys.readouterr().out


def test_status_helpers_are_reachable(tmp_path: Path) -> None:
    paths = status.InstallPaths(
        ip="203.0.113.7",
        etc=tmp_path / "etc",
        data=tmp_path / "data",
        opt=tmp_path / "opt",
        db=tmp_path / "data" / "panel.db",
    )
    assert paths.snapshots_dir == tmp_path / "data" / "snapshots"
    assert paths.browser_action_file == tmp_path / "data" / "browser-action"
    assert snapshot.SNAPSHOTS_KEPT == 3
