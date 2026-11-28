"""Snapshots: creation, retention and restore."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest

from ai_proxy_api import auth, provision, snapshot
from ai_proxy_api.db import Database
from ai_proxy_api.settings import InstallPaths


def make_install(tmp_path: Path) -> InstallPaths:
    data = tmp_path / "data"
    paths = InstallPaths(
        ip="203.0.113.7",
        etc=tmp_path / "etc",
        data=data,
        opt=tmp_path / "opt",
        db=data / "panel.db",
        oidc_config=tmp_path / "etc" / "oidc.yaml",
    )
    provision.init(paths)
    return paths


def test_snapshot_contains_database_and_configs(tmp_path: Path) -> None:
    paths = make_install(tmp_path)
    target = snapshot.take_snapshot(paths)
    assert target.parent == paths.snapshots_dir
    assert (target / "panel.db").is_file()
    assert (target / "etc" / "Caddyfile").is_file()
    with Database(target / "panel.db").session() as connection:
        row = connection.execute("SELECT COUNT(*) AS total FROM auth").fetchone()
    assert row is not None and int(row["total"]) == 1


def test_only_three_snapshots_are_kept(tmp_path: Path) -> None:
    paths = make_install(tmp_path)
    created = [snapshot.take_snapshot(paths) for _ in range(4)]
    remaining = sorted(entry.name for entry in paths.snapshots_dir.iterdir() if entry.is_dir())
    assert len(remaining) == 3
    assert len(set(remaining)) == 3
    assert created[0].name not in remaining


def test_restore_brings_back_database_and_configs(tmp_path: Path) -> None:
    paths = make_install(tmp_path)
    caddyfile_before = paths.caddyfile.read_text()
    target = snapshot.take_snapshot(paths)

    with Database(paths.db).session() as connection:
        connection.execute("DELETE FROM auth")
        connection.execute("DELETE FROM schema_migrations")
    paths.caddyfile.write_text("changed\n")

    snapshot.restore_snapshot(paths, target)

    assert paths.caddyfile.read_text() == caddyfile_before
    with Database(paths.db).session() as connection:
        assert auth.get_password_hash(connection) is not None
    Database(paths.db).check()


def test_restore_repairs_owners_and_modes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = make_install(tmp_path)
    (paths.etc / "browser-timezone").write_text("UTC\n", encoding="utf-8")
    target = snapshot.take_snapshot(paths)
    restored_owners: list[tuple[Path, str, str]] = []
    monkeypatch.setattr(snapshot, "_chown", lambda path, user, group: restored_owners.append((path, user, group)))
    for path in (
        paths.caddyfile,
        paths.api_env,
        paths.browser_env,
        paths.relay_config("anthropic"),
        paths.relay_config("openai"),
        paths.etc / "browser-timezone",
    ):
        path.chmod(0o600)
    paths.relay_dir.chmod(0o700)

    snapshot.restore_snapshot(paths, target)

    assert stat.S_IMODE(paths.caddyfile.stat().st_mode) == 0o644
    assert stat.S_IMODE(paths.api_env.stat().st_mode) == 0o600
    assert stat.S_IMODE(paths.browser_env.stat().st_mode) == 0o600
    assert stat.S_IMODE((paths.etc / "browser-timezone").stat().st_mode) == 0o644
    assert stat.S_IMODE(paths.browser_url_file.stat().st_mode) == 0o640
    assert stat.S_IMODE(paths.relay_dir.stat().st_mode) == 0o770
    for provider in ("anthropic", "openai"):
        assert stat.S_IMODE(paths.relay_config(provider).stat().st_mode) == 0o660
        assert stat.S_IMODE(paths.relay_secret_file(provider).stat().st_mode) == 0o600
    assert (paths.caddyfile, "root", "caddy") in restored_owners
    assert (paths.relay_dir, "root", "relay") in restored_owners
    assert (paths.relay_config("anthropic"), "root", "relay") in restored_owners
    assert (paths.api_env, "root", "root") in restored_owners
    assert (paths.browser_url_file, "root", "browser") in restored_owners
    assert (paths.relay_secret_file("openai"), "root", "root") in restored_owners


def test_snapshot_requires_a_database(tmp_path: Path) -> None:
    paths = InstallPaths(
        ip="203.0.113.7",
        etc=tmp_path / "etc",
        data=tmp_path / "data",
        opt=tmp_path / "opt",
        db=tmp_path / "data" / "panel.db",
    )
    with pytest.raises(snapshot.SnapshotError, match="does not exist"):
        snapshot.take_snapshot(paths)


def test_corrupt_snapshot_does_not_replace_the_live_database(tmp_path: Path) -> None:
    paths = make_install(tmp_path)
    original = paths.db.read_bytes()
    invalid = tmp_path / "invalid"
    invalid.mkdir()
    (invalid / "panel.db").write_bytes(b"not sqlite")
    with pytest.raises(snapshot.SnapshotError, match="integrity check"):
        snapshot.restore_snapshot(paths, invalid)
    assert paths.db.read_bytes() == original


def test_restore_rejects_an_invalid_snapshot(tmp_path: Path) -> None:
    paths = make_install(tmp_path)
    with pytest.raises(snapshot.SnapshotError, match="no database"):
        snapshot.restore_snapshot(paths, tmp_path / "missing")


def test_restore_removes_oidc_config_added_after_snapshot(tmp_path: Path) -> None:
    paths = make_install(tmp_path)
    target = snapshot.take_snapshot(paths)
    paths.oidc_config.write_text("issuer: https://id.example\n")
    paths.oidc_config.chmod(0o600)

    snapshot.restore_snapshot(paths, target)

    assert not paths.oidc_config.exists()


def test_restore_brings_back_snapshot_oidc_config_with_secret_mode(tmp_path: Path) -> None:
    paths = make_install(tmp_path)
    paths.oidc_config.write_text("issuer: https://id.example\n")
    paths.oidc_config.chmod(0o644)
    target = snapshot.take_snapshot(paths)
    paths.oidc_config.unlink()

    snapshot.restore_snapshot(paths, target)

    assert paths.oidc_config.read_text() == "issuer: https://id.example\n"
    assert stat.S_IMODE(paths.oidc_config.stat().st_mode) == 0o600
