"""Panel authentication: password policy and hashing, sessions, login limits.

Pure SQLite helpers used by both the CLI and the HTTP API. The plaintext panel
password never leaves the process that generated it; the database stores an
Argon2id hash. Session and client tokens are stored as SHA-256 only.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import string
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

PASSWORD_LENGTH = 25
PASSWORD_MIN_LENGTH = 12
SESSION_COOKIE = "ai_proxy_session"
SESSION_LIFETIME = timedelta(hours=24)
VERIFY_SESSION_LIFETIME = timedelta(minutes=10)
LOGIN_WINDOW = timedelta(minutes=15)
LOGIN_MAX_FAILURES = 5
INSTALLER_USER_AGENT = "ai-proxy-installer-verify"
CLIENT_TOKEN_PREFIX_LENGTH = 12

# Argon2id: 64 MiB memory, 3 iterations, 4 threads.
_hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4, hash_len=32, salt_len=16)

_PASSWORD_LOWER = string.ascii_lowercase
_PASSWORD_UPPER = string.ascii_uppercase
_PASSWORD_DIGITS = string.digits
_PASSWORD_ALPHABET = _PASSWORD_LOWER + _PASSWORD_UPPER + _PASSWORD_DIGITS


@dataclass(frozen=True)
class SessionRow:
    token_hash: str
    created_at: str
    expires_at: str


def utc_now() -> datetime:
    return datetime.now(UTC)


def format_timestamp(moment: datetime) -> str:
    """Render a timestamp in the fixed-width UTC format stored in SQLite."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def password_problems(password: str) -> list[str]:
    """Return every policy violation of ``password`` (empty when valid)."""
    problems: list[str] = []
    if len(password) < PASSWORD_MIN_LENGTH:
        problems.append(f"Password must be at least {PASSWORD_MIN_LENGTH} characters.")
    if not any(character.isupper() for character in password):
        problems.append("Password must contain an uppercase letter.")
    if not any(character.islower() for character in password):
        problems.append("Password must contain a lowercase letter.")
    if not any(character.isdigit() for character in password):
        problems.append("Password must contain a digit.")
    return problems


def generate_password() -> str:
    """Generate a policy-compliant 25-character password."""
    characters = [
        secrets.choice(_PASSWORD_UPPER),
        secrets.choice(_PASSWORD_LOWER),
        secrets.choice(_PASSWORD_DIGITS),
        *(secrets.choice(_PASSWORD_ALPHABET) for _ in range(PASSWORD_LENGTH - 3)),
    ]
    secrets.SystemRandom().shuffle(characters)
    return "".join(characters)


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def get_password_hash(connection: sqlite3.Connection) -> str | None:
    row = connection.execute("SELECT password_hash FROM auth ORDER BY id LIMIT 1").fetchone()
    return None if row is None else str(row["password_hash"])


def set_password_hash(connection: sqlite3.Connection, password_hash: str, now: datetime) -> None:
    stamp = format_timestamp(now)
    row = connection.execute("SELECT id FROM auth ORDER BY id LIMIT 1").fetchone()
    if row is None:
        connection.execute(
            "INSERT INTO auth (password_hash, created_at, updated_at) VALUES (?, ?, ?)",
            (password_hash, stamp, stamp),
        )
    else:
        connection.execute(
            "UPDATE auth SET password_hash = ?, updated_at = ? WHERE id = ?",
            (password_hash, stamp, int(row["id"])),
        )


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_session_token() -> str:
    return secrets.token_urlsafe(32)


def create_session(
    connection: sqlite3.Connection,
    *,
    now: datetime,
    ip: str,
    user_agent: str,
    lifetime: timedelta = SESSION_LIFETIME,
) -> str:
    raw_token = generate_session_token()
    connection.execute(
        "INSERT INTO session (token_hash, created_at, expires_at, ip, user_agent) VALUES (?, ?, ?, ?, ?)",
        (
            hash_token(raw_token),
            format_timestamp(now),
            format_timestamp(now + lifetime),
            ip,
            user_agent,
        ),
    )
    return raw_token


def session_valid(connection: sqlite3.Connection, raw_token: str, now: datetime) -> bool:
    """Return whether ``raw_token`` names a live session; expired ones are removed."""
    token_hash = hash_token(raw_token)
    row = connection.execute("SELECT id, expires_at FROM session WHERE token_hash = ?", (token_hash,)).fetchone()
    if row is None:
        return False
    if str(row["expires_at"]) <= format_timestamp(now):
        connection.execute("DELETE FROM session WHERE id = ?", (int(row["id"]),))
        return False
    return True


def session_expires_at(connection: sqlite3.Connection, raw_token: str) -> str | None:
    row = connection.execute("SELECT expires_at FROM session WHERE token_hash = ?", (hash_token(raw_token),)).fetchone()
    return None if row is None else str(row["expires_at"])


def delete_session(connection: sqlite3.Connection, raw_token: str) -> None:
    connection.execute("DELETE FROM session WHERE token_hash = ?", (hash_token(raw_token),))


def delete_all_sessions(connection: sqlite3.Connection) -> int:
    cursor = connection.execute("DELETE FROM session")
    return cursor.rowcount


def delete_other_sessions(connection: sqlite3.Connection, current_token: str) -> int:
    cursor = connection.execute("DELETE FROM session WHERE token_hash != ?", (hash_token(current_token),))
    return cursor.rowcount


def delete_sessions_by_user_agent(connection: sqlite3.Connection, user_agent: str) -> int:
    cursor = connection.execute("DELETE FROM session WHERE user_agent = ?", (user_agent,))
    return cursor.rowcount


def purge_expired_sessions(connection: sqlite3.Connection, now: datetime) -> int:
    cursor = connection.execute("DELETE FROM session WHERE expires_at <= ?", (format_timestamp(now),))
    return cursor.rowcount


def login_blocked(connection: sqlite3.Connection, ip: str, now: datetime) -> bool:
    cutoff = format_timestamp(now - LOGIN_WINDOW)
    row = connection.execute(
        """
        SELECT COUNT(*) AS failures, MAX(at) AS last_failure
        FROM login_attempt WHERE ip = ?
        """,
        (ip,),
    ).fetchone()
    return bool(row is not None and int(row["failures"]) >= LOGIN_MAX_FAILURES and str(row["last_failure"]) > cutoff)


def record_login_failure(connection: sqlite3.Connection, ip: str, now: datetime) -> None:
    cutoff = format_timestamp(now - LOGIN_WINDOW)
    connection.execute("DELETE FROM login_attempt WHERE at < ?", (cutoff,))
    connection.execute("INSERT INTO login_attempt (ip, at) VALUES (?, ?)", (ip, format_timestamp(now)))


def clear_login_failures(connection: sqlite3.Connection, ip: str) -> None:
    connection.execute("DELETE FROM login_attempt WHERE ip = ?", (ip,))


def generate_client_token() -> str:
    return secrets.token_urlsafe(32)


def token_prefix(raw_token: str) -> str:
    return raw_token[:CLIENT_TOKEN_PREFIX_LENGTH]
