"""``init`` and ``reset-password`` behaviour, including re-render preservation."""

from __future__ import annotations

import json
import stat
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from ai_proxy_api import auth, provision, render, store
from ai_proxy_api.browser import BROWSER_START_URL
from ai_proxy_api.db import Database
from ai_proxy_api.settings import InstallPaths

from .conftest import FakeSystemctl

TOKEN_KEY = "sk-live-client-key-1"


def make_paths(tmp_path: Path) -> InstallPaths:
    data = tmp_path / "data"
    return InstallPaths(
        ip="203.0.113.7",
        etc=tmp_path / "etc",
        data=data,
        opt=tmp_path / "opt",
        db=data / "panel.db",
    )


def set_password(database: Database, password: str) -> None:
    with database.session() as connection:
        auth.set_password_hash(connection, auth.hash_password(password), auth.utc_now())


SERVER = {
    "private_key": "private",
    "public_key": "public",
    "short_id": "0123456789abcdef",
    "server_name": "www.nvidia.com",
    "dest": "www.nvidia.com:443",
    "port": 443,
}


def install_server_parameters(paths: InstallPaths) -> Path:
    reality = paths.etc / "reality"
    reality.mkdir(parents=True, exist_ok=True)
    (reality / "server.json").write_text(json.dumps(SERVER), encoding="utf-8")
    return reality


def test_init_renders_the_xray_config_from_the_server_parameters(tmp_path: Path) -> None:
    paths = replace(make_paths(tmp_path), reality_dir=None)
    reality = install_server_parameters(paths)
    paths = replace(paths, reality_dir=reality)

    provision.init(paths)

    document = json.loads(paths.reality_config_file.read_text(encoding="utf-8"))
    inbound = document["inbounds"][0]
    assert inbound["settings"]["clients"] == []
    assert inbound["streamSettings"]["realitySettings"]["privateKey"] == "private"
    assert stat.S_IMODE(paths.reality_config_file.stat().st_mode) == 0o640


def test_init_re_renders_the_xray_config_with_the_current_keys(tmp_path: Path) -> None:
    reality = install_server_parameters(make_paths(tmp_path))
    paths = replace(make_paths(tmp_path), reality_dir=reality)

    provision.init(paths)
    with Database(paths.db).session() as connection:
        connection.execute(
            "INSERT INTO vpn_key (label, uuid, created_at) "
            "VALUES ('Laptop', '0b2f4d0e-0000-4000-8000-000000000001', 'x')"
        )
    provision.init(paths)

    document = json.loads(paths.reality_config_file.read_text(encoding="utf-8"))
    assert document["inbounds"][0]["settings"]["clients"] == [{"id": "0b2f4d0e-0000-4000-8000-000000000001"}]


def test_init_creates_every_file_and_one_password(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    result = provision.init(paths)

    assert result.password is not None
    assert auth.password_problems(result.password) == []
    with Database(paths.db).session() as connection:
        stored = auth.get_password_hash(connection)
    assert stored is not None
    assert auth.verify_password(stored, result.password)

    expected = [
        paths.caddyfile,
        paths.api_env,
        paths.browser_env,
        paths.relay_config("anthropic"),
        paths.relay_config("openai"),
        paths.relay_secret_file("anthropic"),
        paths.relay_secret_file("openai"),
        paths.browser_url_file,
    ]
    for path in expected:
        assert path.is_file(), path
    assert stat.S_IMODE(paths.api_env.stat().st_mode) == 0o600
    assert stat.S_IMODE(paths.browser_env.stat().st_mode) == 0o600
    assert stat.S_IMODE(paths.browser_url_file.stat().st_mode) == 0o640
    assert paths.browser_url_file.read_text() == f"{BROWSER_START_URL}\n"
    assert paths.data in paths.browser_url_file.parents
    assert paths.browser_dir not in paths.browser_url_file.parents
    assert stat.S_ISFIFO(paths.browser_action_file.stat().st_mode)
    assert stat.S_IMODE(paths.browser_action_file.stat().st_mode) == 0o660
    assert stat.S_IMODE(paths.browser_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(paths.relay_config("anthropic").stat().st_mode) == 0o660
    assert stat.S_IMODE(paths.relay_secret_file("anthropic").stat().st_mode) == 0o600
    assert paths.relay_secret_file("anthropic").read_text().strip()
    assert "\n" not in paths.relay_secret_file("anthropic").read_text()
    assert yaml.safe_load(paths.relay_config("anthropic").read_text())["management"]["secret-key"] == (
        paths.relay_secret_file("anthropic").read_text().strip()
    )


def test_init_is_idempotent_and_keeps_secrets(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    first = provision.init(paths)
    assert first.password is not None
    secrets = {provider: paths.relay_secret_file(provider).read_text() for provider in ("anthropic", "openai")}
    browser_env = paths.browser_env.read_text()
    with Database(paths.db).session() as connection:
        password_hash = auth.get_password_hash(connection)

    second = provision.init(paths)

    assert second.password is None
    for provider, secret in secrets.items():
        assert paths.relay_secret_file(provider).read_text() == secret
    assert paths.browser_env.read_text() == browser_env
    with Database(paths.db).session() as connection:
        assert auth.get_password_hash(connection) == password_hash


def test_init_does_not_replace_an_existing_browser_url(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    provision.init(paths)
    paths.browser_url_file.write_text("https://claude.ai/login\n")
    provision.init(paths)
    assert paths.browser_url_file.read_text() == "https://claude.ai/login\n"


@pytest.mark.parametrize(
    "legacy_url",
    [
        "https://mail.google.com/",
        "https://claude.ai/",
        "https://chatgpt.com/",
        "about:blank",
        "file:///opt/ai-proxy/browser/start.html",
    ],
)
def test_init_replaces_legacy_start_pages(tmp_path: Path, legacy_url: str) -> None:
    paths = make_paths(tmp_path)
    provision.init(paths)
    paths.browser_url_file.write_text(f"{legacy_url}\n")
    provision.init(paths)
    assert paths.browser_url_file.read_text() == f"{BROWSER_START_URL}\n"


@pytest.mark.parametrize("unissued", [[], [TOKEN_KEY, "other-key"]], ids=["empty", "orphaned"])
def test_rerender_keeps_existing_client_keys(tmp_path: Path, unissued: list[str]) -> None:
    paths = make_paths(tmp_path)
    provision.init(paths)
    initial_keys = [
        yaml.safe_load(paths.relay_config(p).read_text())["access"]["api-keys"] for p in ("anthropic", "openai")
    ]
    [claude_guard], [openai_guard] = initial_keys
    assert claude_guard and openai_guard and claude_guard != openai_guard
    assert openai_guard != paths.relay_secret_file("openai").read_text().strip()
    database = Database(paths.db)
    with database.session() as connection:
        assert not store.list_all_tokens(connection)
        token = store.insert_token(
            connection,
            provider="anthropic",
            account_id=None,
            label="Laptop",
            prefix=auth.token_prefix(TOKEN_KEY),
            token_hash=auth.hash_token(TOKEN_KEY),
            now=auth.utc_now(),
        )
    # The relay config is where the plaintext key lives; simulate a previous render.
    paths.relay_config("anthropic").write_text(render.render_relay_yaml(paths, "anthropic", "unused", [TOKEN_KEY]))
    paths.relay_config("openai").write_text(render.render_relay_yaml(paths, "openai", "unused", unissued))

    provision.init(paths)

    claude = yaml.safe_load(paths.relay_config("anthropic").read_text())
    assert claude["access"]["api-keys"] == [TOKEN_KEY]
    openai = yaml.safe_load(paths.relay_config("openai").read_text())
    assert openai["access"]["api-keys"] == [openai_guard]
    assert claude["management"]["secret-key"] == paths.relay_secret_file("anthropic").read_text().strip()
    with database.session() as connection:
        rows = store.list_tokens(connection, "anthropic")
    assert [row.id for row in rows] == [token.id]


def test_init_fails_on_unreadable_relay_config(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    provision.init(paths)
    paths.relay_config("anthropic").write_text("not: [valid: yaml")
    with pytest.raises(provision.ProvisionError):
        provision.init(paths)


def test_init_requires_a_valid_ip(tmp_path: Path) -> None:
    paths = InstallPaths(
        ip="not-an-ip",
        etc=tmp_path / "etc",
        data=tmp_path / "data",
        opt=tmp_path / "opt",
        db=tmp_path / "data" / "panel.db",
    )
    with pytest.raises(provision.ProvisionError):
        provision.init(paths)


def test_reset_password_replaces_the_hash_and_sessions(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    first = provision.init(paths)
    assert first.password is not None
    with Database(paths.db).session() as connection:
        raw = auth.create_session(connection, now=auth.utc_now(), ip="10.0.0.1", user_agent="tests")
    with Database(paths.db).session() as connection:
        old_hash = auth.get_password_hash(connection)

    systemctl = FakeSystemctl()
    new_password = provision.reset_password(paths, systemctl=systemctl)

    assert ("stop", "ai-proxy-browser") in systemctl.actions
    assert new_password != first.password
    assert auth.password_problems(new_password) == []
    with Database(paths.db).session() as connection:
        new_hash = auth.get_password_hash(connection)
        assert new_hash != old_hash
        assert new_hash is not None
        assert auth.verify_password(new_hash, new_password)
        assert not auth.session_valid(connection, raw, auth.utc_now())


def test_reset_password_refuses_to_change_auth_when_browser_stop_fails(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    first = provision.init(paths)
    assert first.password is not None
    systemctl = FakeSystemctl()
    systemctl.fail = True
    with pytest.raises(provision.ProvisionError, match="password was not changed"):
        provision.reset_password(paths, systemctl=systemctl)
    with Database(paths.db).session() as connection:
        password_hash = auth.get_password_hash(connection)
    assert password_hash is not None and auth.verify_password(password_hash, first.password)


def test_init_rejects_a_non_fifo_browser_action_path(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    provision.init(paths)
    paths.browser_action_file.unlink()
    paths.browser_action_file.write_text("unsafe")
    with pytest.raises(provision.ProvisionError, match="not a FIFO"):
        provision.init(paths)


def test_installer_verification_session(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)
    provision.init(paths)
    raw = provision.create_installer_session(paths)
    with Database(paths.db).session() as connection:
        row = connection.execute("SELECT user_agent, expires_at FROM session").fetchone()
    assert row is not None
    assert str(row["user_agent"]) == auth.INSTALLER_USER_AGENT
    assert provision.revoke_installer_sessions(paths) == 1
    with Database(paths.db).session() as connection:
        assert not auth.session_valid(connection, raw, auth.utc_now())
