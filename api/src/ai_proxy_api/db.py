"""SQLite access and schema migrations.

The database is the single source of truth for the panel password hash,
sessions, accounts and client tokens. Migrations are plain SQL files that live
inside this package (so a copy of ``src`` is self-contained), are applied in
file order and are journaled with their SHA-256 in ``schema_migrations``.

The application refuses to run when the journal does not match the files:
the installer applies migrations, everything else only verifies history.
"""

from __future__ import annotations

import contextlib
import hashlib
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
JOURNAL_TABLE = "schema_migrations"
MIGRATION_FILENAME_DIGITS = 4


class SchemaError(RuntimeError):
    """The database schema journal does not match the migration files."""


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    path: Path
    sha256: str


@dataclass(frozen=True)
class AppliedMigration:
    version: int
    name: str
    sha256: str


def discover_migrations(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    """Return migrations from ``directory`` ordered by version."""
    if not directory.is_dir():
        raise SchemaError(f"migrations directory is missing: {directory}")
    migrations: list[Migration] = []
    for path in sorted(directory.glob("*.sql")):
        version, name = _parse_migration_filename(path)
        migrations.append(Migration(version=version, name=name, path=path, sha256=_sha256_file(path)))
    if not migrations:
        raise SchemaError(f"no migrations found in {directory}")
    versions = [migration.version for migration in migrations]
    if versions != list(range(1, len(migrations) + 1)):
        raise SchemaError(f"migration versions are not contiguous from 1: {versions}")
    return migrations


def _parse_migration_filename(path: Path) -> tuple[int, str]:
    prefix, separator, name = path.stem.partition("_")
    if not separator or not prefix.isdigit() or len(prefix) != MIGRATION_FILENAME_DIGITS or not name:
        raise SchemaError(f"invalid migration file name: {path.name}")
    return int(prefix), name


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def connect(path: Path, *, create: bool = True) -> sqlite3.Connection:
    """Open a connection with the pragmas the panel relies on."""
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA synchronous=NORMAL")
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA busy_timeout=10000")
    _restrict_database_files(path)
    return connection


def _restrict_database_files(path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        candidate = path.with_name(path.name + suffix)
        with contextlib.suppress(FileNotFoundError):
            candidate.chmod(0o600)


class Database:
    """A migration-checked SQLite database."""

    def __init__(self, path: Path, migrations_dir: Path = MIGRATIONS_DIR) -> None:
        self.path = path
        self.migrations_dir = migrations_dir

    @contextmanager
    def session(self, *, create: bool = True) -> Iterator[sqlite3.Connection]:
        """Yield a connection that commits on success, rolls back on error and always closes."""
        connection = connect(self.path, create=create)
        try:
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            _restrict_database_files(self.path)
            connection.close()

    def migrate(self) -> list[int]:
        """Apply pending migrations and return the applied versions."""
        migrations = discover_migrations(self.migrations_dir)
        with self.session() as connection:
            _ensure_journal(connection)
            applied = _applied_rows(connection)
            _ensure_prefix(applied, migrations)
            applied_versions = [row.version for row in applied]
            for migration in migrations[len(applied) :]:
                _apply(connection, migration)
                applied_versions.append(migration.version)
        return applied_versions

    def check(self) -> None:
        """Raise :class:`SchemaError` unless the journal matches the files."""
        migrations = discover_migrations(self.migrations_dir)
        if not self.path.is_file():
            raise SchemaError(f"database does not exist: {self.path}")
        with self.session(create=False) as connection:
            applied = _applied_rows(connection)
        expected = [(m.version, m.name, m.sha256) for m in migrations]
        actual = [(row.version, row.name, row.sha256) for row in applied]
        if actual != expected:
            raise SchemaError(_describe_mismatch(expected, actual))


def _ensure_journal(connection: sqlite3.Connection) -> None:
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {JOURNAL_TABLE} (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )
        """
    )


def _applied_rows(connection: sqlite3.Connection) -> list[AppliedMigration]:
    if not _has_journal(connection):
        return []
    rows = connection.execute(f"SELECT version, name, sha256 FROM {JOURNAL_TABLE} ORDER BY version").fetchall()
    return [
        AppliedMigration(version=int(row["version"]), name=str(row["name"]), sha256=str(row["sha256"])) for row in rows
    ]


def _has_journal(connection: sqlite3.Connection) -> bool:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (JOURNAL_TABLE,),
    ).fetchone()
    return row is not None


def _ensure_prefix(applied: list[AppliedMigration], migrations: list[Migration]) -> None:
    expected = [(m.version, m.name, m.sha256) for m in migrations]
    actual = [(row.version, row.name, row.sha256) for row in applied]
    if actual != expected[: len(actual)]:
        raise SchemaError(_describe_mismatch(expected, actual))


def _describe_mismatch(expected: list[tuple[int, str, str]], actual: list[tuple[int, str, str]]) -> str:
    for expected_entry, actual_entry in zip(expected, actual, strict=False):
        if expected_entry != actual_entry:
            return (
                "database schema and migration files disagree: "
                f"version {actual_entry[0]} is recorded as {actual_entry[2][:12]} "
                f"but the file hashes to {expected_entry[2][:12]}"
            )
    if len(actual) < len(expected):
        pending = ", ".join(str(entry[0]) for entry in expected[len(actual) :])
        return f"database schema is behind the migration files; pending versions: {pending}"
    extra = ", ".join(str(entry[0]) for entry in actual[len(expected) :])
    return f"database schema has migrations unknown to this build: versions {extra}"


def _apply(connection: sqlite3.Connection, migration: Migration) -> None:
    sql = migration.path.read_text(encoding="utf-8")
    version = migration.version
    name = migration.name.replace("'", "''")
    sha256 = migration.sha256
    insert = (
        f"INSERT INTO {JOURNAL_TABLE} (version, name, sha256, applied_at) "
        f"VALUES ({version}, '{name}', '{sha256}', strftime('%Y-%m-%dT%H:%M:%SZ', 'now'));"
    )
    # One script per migration: BEGIN ... DDL ... journal row ... COMMIT is
    # atomic, so an interrupted migration cannot be recorded as applied.
    script = f"BEGIN;\n{sql}\n{insert}\nCOMMIT;\n"
    try:
        connection.executescript(script)
    except sqlite3.Error as exc:
        if connection.in_transaction:
            connection.rollback()
        raise SchemaError(f"migration {migration.path.name} failed: {exc}") from exc
