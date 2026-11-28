"""Password policy, Argon2id hashing, sessions and login-attempt limits."""

from __future__ import annotations

from datetime import timedelta

import pytest
from argon2 import extract_parameters

from ai_proxy_api import auth, store
from ai_proxy_api.db import Database

from .conftest import TEST_PASSWORD, set_panel_password


def test_password_policy_accepts_a_valid_password() -> None:
    assert auth.password_problems(TEST_PASSWORD) == []
    assert len(TEST_PASSWORD) == auth.PASSWORD_LENGTH


@pytest.mark.parametrize(
    "password",
    [
        "Short1A",
        "abcdefghijklmnopqrstuvwx1",  # no uppercase
        "ABCDEFGHIJKLMNOPQRSTUVWX1",  # no lowercase
        "Abcdefghijklmnopqrstuvwxy",  # no digit
    ],
)
def test_password_policy_rejects_invalid_passwords(password: str) -> None:
    assert auth.password_problems(password)


def test_generated_password_matches_the_policy() -> None:
    first = auth.generate_password()
    second = auth.generate_password()
    assert first != second
    assert auth.password_problems(first) == []


def test_hash_is_argon2id_with_panel_parameters() -> None:
    password_hash = auth.hash_password(TEST_PASSWORD)
    assert password_hash.startswith("$argon2id$")
    parameters = extract_parameters(password_hash)
    assert parameters.memory_cost == 65536
    assert parameters.time_cost == 3
    assert parameters.parallelism == 4
    assert parameters.hash_len == 32


def test_verify_password() -> None:
    password_hash = auth.hash_password(TEST_PASSWORD)
    assert auth.verify_password(password_hash, TEST_PASSWORD)
    assert not auth.verify_password(password_hash, "WrongPassword1234567890a")
    assert not auth.verify_password("not-a-hash", TEST_PASSWORD)


def test_password_hash_is_upserted(database: Database) -> None:
    set_panel_password(database, TEST_PASSWORD)
    with database.session() as connection:
        first = auth.get_password_hash(connection)
        auth.set_password_hash(connection, auth.hash_password("NewPasswordabcdefghij1"), auth.utc_now())
    assert first is not None
    with database.session() as connection:
        row = connection.execute("SELECT COUNT(*) AS total FROM auth").fetchone()
        assert row is not None and int(row["total"]) == 1
        assert auth.get_password_hash(connection) != first


def session_raw_token_is_not_stored(db: Database) -> str:
    now = auth.utc_now()
    with db.session() as connection:
        raw = auth.create_session(connection, now=now, ip="10.0.0.1", user_agent="tests")
        row = connection.execute("SELECT token_hash FROM session").fetchone()
    assert row is not None
    assert str(row["token_hash"]) == auth.hash_token(raw)
    assert raw not in str(row["token_hash"])
    return raw


def test_session_lifecycle(database: Database) -> None:
    raw = session_raw_token_is_not_stored(database)
    now = auth.utc_now()
    with database.session() as connection:
        assert auth.session_valid(connection, raw, now)
        assert not auth.session_valid(connection, "unknown-token", now)
    with database.session() as connection:
        auth.delete_session(connection, raw)
        assert not auth.session_valid(connection, raw, now)


def test_expired_session_is_removed(database: Database) -> None:
    now = auth.utc_now()
    with database.session() as connection:
        raw = auth.create_session(connection, now=now, ip="10.0.0.1", user_agent="tests")
    later = now + timedelta(hours=25)
    with database.session() as connection:
        assert not auth.session_valid(connection, raw, later)
        row = connection.execute("SELECT COUNT(*) AS total FROM session").fetchone()
        assert row is not None and int(row["total"]) == 0


def test_login_limit_blocks_after_five_failures(database: Database) -> None:
    now = auth.utc_now()
    with database.session() as connection:
        for _ in range(auth.LOGIN_MAX_FAILURES - 1):
            assert not auth.login_blocked(connection, "10.0.0.1", now)
            auth.record_login_failure(connection, "10.0.0.1", now)
        assert not auth.login_blocked(connection, "10.0.0.1", now)
        auth.record_login_failure(connection, "10.0.0.1", now)
        assert auth.login_blocked(connection, "10.0.0.1", now)
        assert not auth.login_blocked(connection, "10.0.0.2", now)


def test_login_limit_expires_with_the_window(database: Database) -> None:
    now = auth.utc_now()
    with database.session() as connection:
        for _ in range(auth.LOGIN_MAX_FAILURES):
            auth.record_login_failure(connection, "10.0.0.1", now)
        assert auth.login_blocked(connection, "10.0.0.1", now)
        assert not auth.login_blocked(connection, "10.0.0.1", now + timedelta(minutes=16))


def test_login_block_lasts_fifteen_minutes_after_the_fifth_failure(database: Database) -> None:
    now = auth.utc_now()
    with database.session() as connection:
        for minute in range(auth.LOGIN_MAX_FAILURES):
            auth.record_login_failure(connection, "10.0.0.1", now + timedelta(minutes=minute * 3))
        fifth = now + timedelta(minutes=12)
        assert auth.login_blocked(connection, "10.0.0.1", fifth + timedelta(minutes=14))
        assert not auth.login_blocked(connection, "10.0.0.1", fifth + timedelta(minutes=16))


def test_successful_login_clears_failures(database: Database) -> None:
    now = auth.utc_now()
    with database.session() as connection:
        for _ in range(auth.LOGIN_MAX_FAILURES):
            auth.record_login_failure(connection, "10.0.0.1", now)
        auth.clear_login_failures(connection, "10.0.0.1")
        assert not auth.login_blocked(connection, "10.0.0.1", now)


def test_installer_session_can_be_revoked(database: Database) -> None:
    now = auth.utc_now()
    with database.session() as connection:
        raw = auth.create_session(
            connection,
            now=now,
            ip="127.0.0.1",
            user_agent=auth.INSTALLER_USER_AGENT,
            lifetime=auth.VERIFY_SESSION_LIFETIME,
        )
        row = connection.execute("SELECT expires_at FROM session").fetchone()
    assert row is not None
    assert str(row["expires_at"]) == auth.format_timestamp(now + timedelta(minutes=10))
    with database.session() as connection:
        assert auth.session_valid(connection, raw, now)
        assert auth.delete_sessions_by_user_agent(connection, auth.INSTALLER_USER_AGENT) == 1
        assert not auth.session_valid(connection, raw, now)


def test_token_hashes_are_sha256() -> None:
    raw = auth.generate_client_token()
    assert auth.hash_token(raw) != raw
    assert len(auth.hash_token(raw)) == 64
    assert auth.token_prefix(raw) == raw[: auth.CLIENT_TOKEN_PREFIX_LENGTH]


def test_token_limit_is_a_code_constant() -> None:
    assert store.TOKEN_LIMIT == 10
