"""Database and configuration snapshots.

Used by the installer on repair and update runs: take a snapshot before
changing anything, keep the three newest, restore on failure.
"""

from __future__ import annotations

import contextlib
import grp
import os
import pwd
import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from .db import connect
from .settings import InstallPaths

SNAPSHOTS_KEPT = 3
DATABASE_NAME = "panel.db"
CONFIG_DIR_NAME = "etc"


class SnapshotError(RuntimeError):
    """A snapshot could not be created, validated or restored."""


def take_snapshot(paths: InstallPaths, *, keep: int = SNAPSHOTS_KEPT) -> Path:
    """Copy the database and ``/etc/ai-proxy`` into a new timestamped snapshot."""
    if not paths.db.is_file():
        raise SnapshotError(f"database does not exist: {paths.db}")
    snapshots_dir = paths.snapshots_dir
    try:
        snapshots_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise SnapshotError(f"could not create {snapshots_dir}") from exc
    target = _unique_snapshot_dir(snapshots_dir)
    try:
        target.mkdir()
    except OSError as exc:
        raise SnapshotError(f"could not create snapshot directory {target}") from exc
    _copy_database(paths.db, target / DATABASE_NAME)
    if paths.etc.is_dir():
        try:
            shutil.copytree(paths.etc, target / CONFIG_DIR_NAME)
        except OSError as exc:
            raise SnapshotError(f"could not copy configuration files: {exc}") from exc
    _prune_snapshots(snapshots_dir, keep)
    return target


def restore_snapshot(paths: InstallPaths, snapshot_dir: Path) -> None:
    """Restore the database and configuration files from ``snapshot_dir``."""
    database = snapshot_dir / DATABASE_NAME
    if not database.is_file():
        raise SnapshotError(f"snapshot has no database: {snapshot_dir}")
    _restore_database(database, paths.db)
    config_backup = snapshot_dir / CONFIG_DIR_NAME
    if config_backup.is_dir():
        try:
            shutil.copytree(config_backup, paths.etc, dirs_exist_ok=True)
        except OSError as exc:
            raise SnapshotError(f"could not restore configuration files: {exc}") from exc
        _drop_oidc_added_after_snapshot(paths, config_backup)
        _restore_permissions(paths)


def _drop_oidc_added_after_snapshot(paths: InstallPaths, config_backup: Path) -> None:
    """Remove an OIDC config the failed run added; the restored API must not switch to it."""
    try:
        relative = paths.oidc_path.relative_to(paths.etc)
    except ValueError:
        return
    if (config_backup / relative).is_file():
        return
    with contextlib.suppress(FileNotFoundError):
        paths.oidc_path.unlink()


# copytree keeps modes but not owners, so a restored relay config would be
# root:root and the relay user could not read or rewrite it. Only the paths the
# services own are touched; anything else keeps the snapshot owner.
def _restore_permissions(paths: InstallPaths) -> None:
    _set_owner_mode(paths.relay_dir, 0o770, "root", "relay")
    _set_owner_mode(paths.caddyfile, 0o644, "root", "caddy")
    for path in (paths.api_env, paths.browser_env):
        _set_owner_mode(path, 0o600, "root", "root")
    _set_owner_mode(paths.etc / "browser-timezone", 0o644, "root", "root")
    _set_owner_mode(paths.oidc_path, 0o600, "root", "root")
    for provider in ("anthropic", "openai"):
        _set_owner_mode(paths.relay_config(provider), 0o660, "root", "relay")
        _set_owner_mode(paths.relay_secret_file(provider), 0o600, "root", "root")
    _set_owner_mode(paths.browser_url_file, 0o640, "root", "browser")


def _set_owner_mode(path: Path, mode: int, user: str, group: str) -> None:
    if not path.exists():
        return
    with contextlib.suppress(OSError):
        path.chmod(mode)
    _chown(path, user, group)


def _chown(path: Path, user: str, group: str) -> None:
    if os.geteuid() != 0:
        return
    try:
        uid = pwd.getpwnam(user).pw_uid
        gid = grp.getgrnam(group).gr_gid
    except KeyError:
        return
    with contextlib.suppress(OSError):
        os.chown(path, uid, gid)


def _unique_snapshot_dir(snapshots_dir: Path) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    candidate = snapshots_dir / stamp
    suffix = 1
    while candidate.exists():
        candidate = snapshots_dir / f"{stamp}-{suffix}"
        suffix += 1
    return candidate


def _copy_database(source: Path, destination: Path) -> None:
    try:
        with sqlite3.connect(source) as source_connection, sqlite3.connect(destination) as destination_connection:
            source_connection.backup(destination_connection)
    except sqlite3.Error as exc:
        raise SnapshotError(f"could not copy the database: {exc}") from exc
    with contextlib.suppress(PermissionError):
        destination.chmod(0o600)
    _validate_database(destination)


def _restore_database(source: Path, destination: Path) -> None:
    _validate_database(source)
    stale_files = (
        destination,
        destination.with_name(destination.name + "-wal"),
        destination.with_name(destination.name + "-shm"),
    )
    for stale in stale_files:
        try:
            stale.unlink()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise SnapshotError(f"could not replace the database: {exc}") from exc
    try:
        source_connection = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise SnapshotError(f"could not open the snapshot database: {exc}") from exc
    try:
        with connect(destination) as restored:
            source_connection.backup(restored)
    except sqlite3.Error as exc:
        raise SnapshotError(f"could not restore the database: {exc}") from exc
    finally:
        source_connection.close()


def _validate_database(path: Path) -> None:
    try:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            row = connection.execute("PRAGMA integrity_check").fetchone()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise SnapshotError(f"snapshot database failed its integrity check: {path}") from exc
    if row is None or str(row[0]) != "ok":
        raise SnapshotError(f"snapshot database failed its integrity check: {path}")


def _prune_snapshots(snapshots_dir: Path, keep: int) -> None:
    directories = sorted((entry for entry in snapshots_dir.iterdir() if entry.is_dir()), key=lambda entry: entry.name)
    for stale in directories[: max(len(directories) - keep, 0)]:
        try:
            shutil.rmtree(stale)
        except OSError as exc:
            raise SnapshotError(f"could not remove old snapshot {stale}") from exc
