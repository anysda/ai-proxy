"""Command line entry point: ``python -m ai_proxy_api <command>``."""

from __future__ import annotations

import argparse
import logging
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path

from . import __version__, provision, snapshot, status
from .browser import SystemctlRunner
from .db import Database, SchemaError
from .settings import InstallPaths, Settings, SettingsError

LOG_LEVELS = ("critical", "error", "warning", "info", "debug", "trace")
EXIT_FAILURE = 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m ai_proxy_api", description="ai-proxy panel API and installer CLI")
    parser.add_argument("--version", action="version", version=f"ai-proxy-api {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="<command>")

    migrate = commands.add_parser("migrate", help="apply pending database migrations")
    migrate.add_argument("--check", action="store_true", help="only verify that the schema history matches")

    commands.add_parser("init", help="prepare the database, secrets and rendered configuration")
    commands.add_parser("reset-password", help="generate a new panel password and end every session")

    commands.add_parser("snapshot", help="snapshot the database and configuration files")
    restore = commands.add_parser("restore", help="restore the database and configuration files from a snapshot")
    restore.add_argument("path", help="snapshot directory printed by `snapshot`")

    commands.add_parser("status", help="print the installation status")
    commands.add_parser("doctor", help="run diagnostics (exit non-zero when a check fails)")

    verify_session = commands.add_parser("verify-session", help="create or revoke an installer verification session")
    verify_session.add_argument("--revoke", action="store_true", help="delete installer verification sessions")

    commands.add_parser("serve", help="run the HTTP API on 127.0.0.1:8090")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    arguments = parser.parse_args(argv)
    if arguments.command is None:
        parser.print_help()
        return EXIT_FAILURE
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    try:
        return _dispatch(arguments)
    except (
        SchemaError,
        SettingsError,
        provision.ProvisionError,
        snapshot.SnapshotError,
        sqlite3.Error,
        OSError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILURE


def _dispatch(arguments: argparse.Namespace) -> int:
    command = str(arguments.command)
    if command == "migrate":
        return _migrate(check=bool(arguments.check))
    if command == "init":
        return _init()
    if command == "reset-password":
        return _reset_password()
    if command == "snapshot":
        return _snapshot()
    if command == "restore":
        return _restore(str(arguments.path))
    if command == "status":
        return _status()
    if command == "doctor":
        return _doctor()
    if command == "verify-session":
        return _verify_session(revoke=bool(arguments.revoke))
    return _serve()


def _paths() -> InstallPaths:
    return InstallPaths.from_env()


def _migrate(*, check: bool) -> int:
    paths = _paths()
    if check:
        Database(paths.db).check()
        return 0
    Database(paths.db).migrate()
    return 0


def _init() -> int:
    paths = InstallPaths.from_env(require_ip=True)
    result = provision.init(paths)
    if result.password is not None:
        print(f"PASSWORD={result.password}")
    return 0


def _reset_password() -> int:
    print(f"PASSWORD={provision.reset_password(_paths())}")
    return 0


def _snapshot() -> int:
    print(str(snapshot.take_snapshot(_paths())))
    return 0


def _restore(path: str) -> int:
    snapshot.restore_snapshot(_paths(), Path(path))
    return 0


def _status() -> int:
    for line in status.status_lines(_paths(), unit_active=SystemctlRunner().is_active):
        print(line)
    return 0


def _doctor() -> int:
    checks = status.doctor_lines(_paths(), unit_active=SystemctlRunner().is_active)
    failed = 0
    for check in checks:
        print(("OK   " if check.ok else "FAIL ") + check.text)
        if not check.ok:
            failed += 1
    return EXIT_FAILURE if failed else 0


def _verify_session(*, revoke: bool) -> int:
    paths = _paths()
    if revoke:
        provision.revoke_installer_sessions(paths)
        return 0
    print(f"SESSION={provision.create_installer_session(paths)}")
    return 0


def _serve() -> int:
    from uvicorn import run

    from .app import create_app

    settings = Settings.from_env()
    if settings.log_level not in LOG_LEVELS:
        raise SettingsError(f"AI_PROXY_LOG_LEVEL must be one of {', '.join(LOG_LEVELS)}")
    if not settings.db_path.is_file():
        raise SettingsError(f"database does not exist: {settings.db_path}; run `init` or `migrate` first")
    Database(settings.db_path).check()
    run(create_app(settings), host=settings.host, port=settings.port, log_level=settings.log_level, access_log=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
