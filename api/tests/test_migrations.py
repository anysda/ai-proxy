"""Migration application, journal checks and refusal on history mismatch."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from ai_proxy_api import store
from ai_proxy_api.db import MIGRATIONS_DIR, Database, SchemaError, discover_migrations


def copy_migrations(target: Path, extra: dict[str, str] | None = None) -> Path:
    target.mkdir(parents=True, exist_ok=True)
    for source in MIGRATIONS_DIR.glob("*.sql"):
        shutil.copy(source, target / source.name)
    for name, content in (extra or {}).items():
        (target / name).write_text(content)
    return target


def test_migrate_applies_version_one_and_check_passes(tmp_path: Path) -> None:
    database = Database(tmp_path / "panel.db")
    assert database.migrate() == [1, 2, 3, 4, 5, 6]
    database.check()
    with database.session() as connection:
        row = connection.execute("SELECT version, name, sha256 FROM schema_migrations").fetchone()
    assert row is not None
    assert (int(row["version"]), str(row["name"])) == (1, "initial")
    assert len(str(row["sha256"])) == 64


def test_oauth_state_migration_preserves_existing_accounts(tmp_path: Path) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    shutil.copy(MIGRATIONS_DIR / "0001_initial.sql", migrations / "0001_initial.sql")
    database = Database(tmp_path / "panel.db", migrations)
    assert database.migrate() == [1]
    with database.session() as connection:
        connection.execute(
            "INSERT INTO account (provider, status, created_at, updated_at) VALUES ('anthropic', 'Connected', 'x', 'x')"
        )
    shutil.copy(MIGRATIONS_DIR / "0002_oauth_login_state.sql", migrations / "0002_oauth_login_state.sql")
    assert database.migrate() == [1, 2]
    with database.session() as connection:
        row = connection.execute("SELECT status, oauth_state FROM account").fetchone()
    assert row is not None and str(row["status"]) == "Connected" and row["oauth_state"] is None


def test_reality_migration_replaces_the_amnezia_keys(tmp_path: Path) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    for name in ("0001_initial.sql", "0002_oauth_login_state.sql", "0003_vpn_keys.sql"):
        shutil.copy(MIGRATIONS_DIR / name, migrations / name)
    database = Database(tmp_path / "panel.db", migrations)
    assert database.migrate() == [1, 2, 3]
    with database.session() as connection:
        connection.execute(
            "INSERT INTO vpn_key (label, address, private_key, public_key, preshared_key, created_at) "
            "VALUES ('old', '10.66.66.2', 'private', 'public', 'psk', 'x')"
        )
    for name in ("0004_oidc_login_state.sql", "0005_reality_keys.sql"):
        shutil.copy(MIGRATIONS_DIR / name, migrations / name)
    assert database.migrate() == [1, 2, 3, 4, 5]
    with database.session() as connection:
        columns = [str(row["name"]) for row in connection.execute("PRAGMA table_info(vpn_key)")]
        assert columns == ["id", "label", "uuid", "created_at", "rotated_at"]
        row = connection.execute("SELECT COUNT(*) AS total FROM vpn_key").fetchone()
        assert row is not None and int(row["total"]) == 0


def test_token_label_migration_preserves_names_and_the_duplicate_rule(tmp_path: Path) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    initial_migrations = discover_migrations()[:6]
    for migration in initial_migrations[:-1]:
        shutil.copy(migration.path, migrations)
    database = Database(tmp_path / "panel.db", migrations)
    database.migrate()
    with database.session() as connection:
        connection.execute(
            "INSERT INTO token (provider, label, prefix, token_hash, created_at) "
            "VALUES ('anthropic', 'Old Label', 'prefix', 'hash', 'x')"
        )

    shutil.copy(initial_migrations[-1].path, migrations)
    database.migrate()
    with database.session() as connection:
        assert store.list_tokens(connection, "anthropic")[0].label == "Old Label"
        assert store.label_taken(connection, "anthropic", "OLD LABEL")


def test_migrate_is_idempotent(tmp_path: Path) -> None:
    database = Database(tmp_path / "panel.db")
    database.migrate()
    assert database.migrate() == [1, 2, 3, 4, 5, 6]


def test_check_fails_without_a_database(tmp_path: Path) -> None:
    with pytest.raises(SchemaError, match="does not exist"):
        Database(tmp_path / "panel.db").check()


def test_check_detects_a_tampered_file(tmp_path: Path) -> None:
    migrations = copy_migrations(tmp_path / "migrations", {"0007_extra.sql": "CREATE TABLE extra (id INTEGER);\n"})
    database = Database(tmp_path / "panel.db", migrations)
    database.migrate()
    (migrations / "0007_extra.sql").write_text("CREATE TABLE extra (id INTEGER, note TEXT);\n")
    with pytest.raises(SchemaError, match="disagree"):
        database.check()


def test_check_detects_a_tampered_journal(tmp_path: Path) -> None:
    database = Database(tmp_path / "panel.db")
    database.migrate()
    with database.session() as connection:
        connection.execute("UPDATE schema_migrations SET sha256 = 'deadbeef' WHERE version = 1")
    with pytest.raises(SchemaError, match="disagree"):
        database.check()


def test_migrate_refuses_a_non_prefix_history(tmp_path: Path) -> None:
    migrations = copy_migrations(tmp_path / "migrations")
    database = Database(tmp_path / "panel.db", migrations)
    database.migrate()
    with database.session() as connection:
        connection.execute("DELETE FROM schema_migrations WHERE version = 1")
    with pytest.raises(SchemaError):
        database.migrate()


def test_migrate_applies_new_versions(tmp_path: Path) -> None:
    migrations = copy_migrations(tmp_path / "migrations", {"0007_extra.sql": "CREATE TABLE extra (id INTEGER);\n"})
    database = Database(tmp_path / "panel.db", migrations)
    assert database.migrate() == [1, 2, 3, 4, 5, 6, 7]
    database.check()
    with database.session() as connection:
        tables = {
            str(row["name"])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        }
    assert "extra" in tables


def test_pending_migration_makes_check_fail(tmp_path: Path) -> None:
    migrations = copy_migrations(tmp_path / "migrations")
    database = Database(tmp_path / "panel.db", migrations)
    database.migrate()
    (migrations / "0007_extra.sql").write_text("CREATE TABLE extra (id INTEGER);\n")
    with pytest.raises(SchemaError, match="behind"):
        database.check()


def test_unknown_applied_migration_is_rejected(tmp_path: Path) -> None:
    migrations = copy_migrations(tmp_path / "migrations", {"0007_extra.sql": "CREATE TABLE extra (id INTEGER);\n"})
    database = Database(tmp_path / "panel.db", migrations)
    database.migrate()
    with database.session() as connection:
        connection.execute(
            "INSERT INTO schema_migrations (version, name, sha256, applied_at) "
            "VALUES (8, 'ghost', 'abc', '2026-01-01T00:00:00Z')"
        )
    with pytest.raises(SchemaError):
        database.check()


def test_non_contiguous_versions_are_rejected(tmp_path: Path) -> None:
    migrations = copy_migrations(tmp_path / "migrations", {"0008_gap.sql": "CREATE TABLE gap (id INTEGER);\n"})
    with pytest.raises(SchemaError, match="contiguous"):
        discover_migrations(migrations)


def test_invalid_migration_filename_is_rejected(tmp_path: Path) -> None:
    migrations = copy_migrations(tmp_path / "migrations")
    (migrations / "1_bad.sql").write_text("SELECT 1;\n")
    with pytest.raises(SchemaError, match="invalid migration file name"):
        discover_migrations(migrations)


def test_failed_migration_is_not_journaled(tmp_path: Path) -> None:
    migrations = copy_migrations(
        tmp_path / "migrations",
        {"0007_broken.sql": "CREATE TABLE broken (id INTEGER);\nTHIS IS NOT SQL;\n"},
    )
    database = Database(tmp_path / "panel.db", migrations)
    with pytest.raises(SchemaError, match=r"0007_broken\.sql"):
        database.migrate()
    with database.session() as connection:
        versions = [int(row["version"]) for row in connection.execute("SELECT version FROM schema_migrations")]
    assert versions == [1, 2, 3, 4, 5, 6]


def test_app_refuses_to_start_on_history_mismatch(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from ai_proxy_api.app import create_app

    from .conftest import make_settings

    settings = make_settings(tmp_path)
    database = Database(settings.db_path)
    database.migrate()
    with database.session() as connection:
        connection.execute("UPDATE schema_migrations SET sha256 = 'tampered'")
    app = create_app(settings, relay_factory=lambda provider: None, browser=None, start_watcher=False)  # type: ignore[arg-type,return-value]
    with pytest.raises(SchemaError, match="disagree"), TestClient(app, base_url="http://127.0.0.1"):
        pass
