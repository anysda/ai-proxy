"""Account and client-token rows.

Plain SQLite data access for the ``account`` and ``token`` tables. Business
rules (limits, uniqueness messages, relay side effects) live in
:mod:`ai_proxy_api.service`; this module only maps rows and keeps queries in
one place.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from .auth import format_timestamp

TOKEN_LIMIT = 10

PROVIDER_ANTHROPIC = "anthropic"
PROVIDER_OPENAI = "openai"


@dataclass(frozen=True)
class AccountRow:
    id: int
    provider: str
    status: str
    email: str | None
    plan: str | None
    status_message: str | None
    relay_name: str | None
    login_ends_at: str | None
    oauth_state: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class TokenRow:
    id: int
    provider: str
    account_id: int | None
    label: str
    prefix: str
    token_hash: str
    created_at: str
    rotated_at: str | None


def get_account(connection: sqlite3.Connection, provider: str) -> AccountRow | None:
    row = connection.execute("SELECT * FROM account WHERE provider = ?", (provider,)).fetchone()
    return None if row is None else _account_from_row(row)


def _account_from_row(row: sqlite3.Row) -> AccountRow:
    return AccountRow(
        id=int(row["id"]),
        provider=str(row["provider"]),
        status=str(row["status"]),
        email=_optional_str(row["email"]),
        plan=_optional_str(row["plan"]),
        status_message=_optional_str(row["status_message"]),
        relay_name=_optional_str(row["relay_name"]),
        login_ends_at=_optional_str(row["login_ends_at"]),
        oauth_state=_optional_str(row["oauth_state"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def upsert_account(
    connection: sqlite3.Connection,
    provider: str,
    *,
    status: str,
    email: str | None,
    plan: str | None,
    status_message: str | None,
    relay_name: str | None,
    now: datetime,
) -> None:
    stamp = format_timestamp(now)
    connection.execute(
        """
        INSERT INTO account (provider, status, email, plan, status_message, relay_name, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (provider) DO UPDATE SET
            status = excluded.status,
            email = excluded.email,
            plan = excluded.plan,
            status_message = excluded.status_message,
            relay_name = COALESCE(excluded.relay_name, account.relay_name),
            updated_at = excluded.updated_at
        """,
        (provider, status, email, plan, status_message, relay_name, stamp, stamp),
    )


def begin_login(
    connection: sqlite3.Connection,
    provider: str,
    *,
    state: str,
    ends_at: datetime,
    now: datetime,
) -> None:
    stamp = format_timestamp(now)
    connection.execute(
        """
        INSERT INTO account (
            provider, status, status_message, login_ends_at, oauth_state, created_at, updated_at
        ) VALUES (?, 'Needs sign-in', NULL, ?, ?, ?, ?)
        ON CONFLICT (provider) DO UPDATE SET
            status = 'Needs sign-in',
            status_message = NULL,
            login_ends_at = excluded.login_ends_at,
            oauth_state = excluded.oauth_state,
            updated_at = excluded.updated_at
        """,
        (provider, format_timestamp(ends_at), state, stamp, stamp),
    )


def clear_login(connection: sqlite3.Connection, provider: str, state: str) -> None:
    connection.execute(
        "UPDATE account SET login_ends_at = NULL, oauth_state = NULL WHERE provider = ? AND oauth_state = ?",
        (provider, state),
    )


def delete_account(connection: sqlite3.Connection, provider: str) -> None:
    connection.execute("DELETE FROM account WHERE provider = ?", (provider,))


def list_tokens(connection: sqlite3.Connection, provider: str) -> list[TokenRow]:
    rows = connection.execute(
        "SELECT * FROM token WHERE provider = ? ORDER BY created_at, id",
        (provider,),
    ).fetchall()
    return [_token_from_row(row) for row in rows]


def list_all_tokens(connection: sqlite3.Connection) -> list[TokenRow]:
    rows = connection.execute("SELECT * FROM token ORDER BY provider, created_at, id").fetchall()
    return [_token_from_row(row) for row in rows]


def get_token(connection: sqlite3.Connection, provider: str, token_id: int) -> TokenRow | None:
    row = connection.execute("SELECT * FROM token WHERE id = ? AND provider = ?", (token_id, provider)).fetchone()
    return None if row is None else _token_from_row(row)


def count_tokens(connection: sqlite3.Connection, provider: str) -> int:
    row = connection.execute("SELECT COUNT(*) AS total FROM token WHERE provider = ?", (provider,)).fetchone()
    return 0 if row is None else int(row["total"])


def label_taken(connection: sqlite3.Connection, provider: str, label: str, *, exclude_id: int | None = None) -> bool:
    if exclude_id is None:
        row = connection.execute(
            "SELECT 1 FROM token WHERE provider = ? AND lower(label) = lower(?)",
            (provider, label),
        ).fetchone()
    else:
        row = connection.execute(
            "SELECT 1 FROM token WHERE provider = ? AND lower(label) = lower(?) AND id != ?",
            (provider, label, exclude_id),
        ).fetchone()
    return row is not None


def insert_token(
    connection: sqlite3.Connection,
    *,
    provider: str,
    account_id: int | None,
    label: str,
    prefix: str,
    token_hash: str,
    now: datetime,
) -> TokenRow:
    cursor = connection.execute(
        """
        INSERT INTO token (provider, account_id, label, prefix, token_hash, created_at, rotated_at)
        VALUES (?, ?, ?, ?, ?, ?, NULL)
        """,
        (provider, account_id, label, prefix, token_hash, format_timestamp(now)),
    )
    token_id = int(cursor.lastrowid or 0)
    row = connection.execute("SELECT * FROM token WHERE id = ?", (token_id,)).fetchone()
    if row is None:
        raise sqlite3.DatabaseError("inserted token row is missing")
    return _token_from_row(row)


def update_token(
    connection: sqlite3.Connection,
    token_id: int,
    *,
    label: str,
    prefix: str,
    token_hash: str,
    rotated: bool,
    now: datetime,
) -> TokenRow:
    if rotated:
        connection.execute(
            "UPDATE token SET label = ?, prefix = ?, token_hash = ?, rotated_at = ? WHERE id = ?",
            (label, prefix, token_hash, format_timestamp(now), token_id),
        )
    else:
        connection.execute(
            "UPDATE token SET label = ?, prefix = ?, token_hash = ? WHERE id = ?",
            (label, prefix, token_hash, token_id),
        )
    row = connection.execute("SELECT * FROM token WHERE id = ?", (token_id,)).fetchone()
    if row is None:
        raise sqlite3.DatabaseError("updated token row is missing")
    return _token_from_row(row)


def delete_token_row(connection: sqlite3.Connection, token_id: int) -> None:
    connection.execute("DELETE FROM token WHERE id = ?", (token_id,))


def delete_tokens_for_provider(connection: sqlite3.Connection, provider: str) -> None:
    connection.execute("DELETE FROM token WHERE provider = ?", (provider,))


def _token_from_row(row: sqlite3.Row) -> TokenRow:
    account_id = row["account_id"]
    return TokenRow(
        id=int(row["id"]),
        provider=str(row["provider"]),
        account_id=None if account_id is None else int(account_id),
        label=str(row["label"]),
        prefix=str(row["prefix"]),
        token_hash=str(row["token_hash"]),
        created_at=str(row["created_at"]),
        rotated_at=_optional_str(row["rotated_at"]),
    )


def _optional_str(value: object) -> str | None:
    return None if value is None else str(value)
