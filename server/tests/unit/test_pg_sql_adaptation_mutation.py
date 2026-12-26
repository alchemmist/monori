# Copyright (c) 2026
"""Pin the SQLite-to-PostgreSQL statement translation against mutants."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from typing import TYPE_CHECKING
from unittest.mock import Mock

import psycopg
import pytest

from monori.server.app import pg_runtime

if TYPE_CHECKING:
    from collections.abc import Iterator

ADVISORY_LOCK = "SELECT pg_advisory_xact_lock(1297043023)"


@contextmanager
def _unlocked_conn(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[pg_runtime.Connection]:
    """Yield a connection that has not taken the write lock yet."""
    fake = Mock(conninfo="test")
    inner = fake.getconn.return_value.cursor.return_value
    inner.rowcount = 1
    inner.fetchone = Mock(return_value=(7,))
    monkeypatch.setattr(pg_runtime.psycopg, "connect", Mock())
    with pg_runtime.request_pool(fake):
        yield pg_runtime.Connection("test")


@pytest.fixture
def conn(monkeypatch: pytest.MonkeyPatch) -> Iterator[pg_runtime.Connection]:
    """Hand out a pooled connection backed by a scripted cursor."""
    with _unlocked_conn(monkeypatch) as connection:
        yield connection


def executed(conn: pg_runtime.Connection) -> tuple[str, object]:
    """Return the statement and parameters most recently run by the cursor."""
    call = conn.raw.cursor.return_value.execute.call_args
    return (call.args[0], call.args[1])


@pytest.mark.parametrize(
    ("sql", "params"),
    [
        ("INSERT INTO users (email) VALUES ('a@b')", ()),
        ("UPDATE transactions SET amount = 1", ()),
        ("DELETE FROM splits WHERE id = 2", ()),
    ],
)
def test_each_write_form_takes_the_advisory_lock(
    monkeypatch: pytest.MonkeyPatch, sql: str, params: tuple[str | int, ...]
) -> None:
    fresh: pg_runtime.Connection
    with _unlocked_conn(monkeypatch) as fresh:
        fresh.execute(sql, params)
        assert fresh.locked
        assert fresh.raw.execute.call_count == 1
        assert fresh.raw.execute.call_args.args[0] == ADVISORY_LOCK


def test_write_lock_is_taken_once_per_lease(
    conn: pg_runtime.Connection,
) -> None:
    conn.execute("INSERT INTO users (email) VALUES ('a@b')")
    assert conn.locked
    assert conn.raw.execute.call_count == 1
    conn.execute("UPDATE transactions SET amount = 1")
    conn.execute("DELETE FROM splits WHERE id = 2")
    assert conn.raw.execute.call_count == 1
    assert conn.raw.execute.call_args.args[0] == ADVISORY_LOCK


def test_read_statement_leaves_the_connection_unlocked(conn: pg_runtime.Connection) -> None:
    conn.execute("SELECT 1 FROM accounts")
    assert not conn.locked


def test_pragma_foreign_keys_becomes_a_postgres_noop(conn: pg_runtime.Connection) -> None:
    conn.execute("PRAGMA foreign_keys=on")
    assert executed(conn) == ("SELECT 1", None)


def test_pragma_page_count_becomes_the_database_size(conn: pg_runtime.Connection) -> None:
    conn.execute("pragma page_count")
    statement, _ = executed(conn)
    assert statement == "SELECT pg_database_size(current_database())"


def test_pragma_page_size_becomes_a_postgres_noop(conn: pg_runtime.Connection) -> None:
    conn.execute("pragma page_size")
    assert executed(conn) == ("SELECT 1", None)


def test_untranslatable_pragma_passes_through_stripped(conn: pg_runtime.Connection) -> None:
    conn.execute("  pragma user_version  ")
    assert executed(conn) == ("pragma user_version", None)


def test_json_each_inside_the_source_in_clause_uses_a_text_cast(
    conn: pg_runtime.Connection,
) -> None:
    conn.execute(
        "SELECT count(*) FROM transactions t WHERE t.source IN (SELECT value FROM json_each(?))",
        ("[]",),
    )
    statement, params = executed(conn)
    assert statement == (
        "SELECT count(*) FROM transactions t WHERE t.source IN"
        " (SELECT value::text FROM json_array_elements_text(%s::json) AS elem(value))"
    )
    assert params == ("[]",)


def test_json_each_outside_the_source_in_clause_uses_a_bigint_cast(
    conn: pg_runtime.Connection,
) -> None:
    conn.execute(
        "SELECT count(*) FROM transactions t WHERE t.line IN (SELECT value FROM json_each(?))",
        ("[]",),
    )
    statement, _ = executed(conn)
    assert statement == (
        "SELECT count(*) FROM transactions t WHERE t.line IN"
        " (SELECT value::bigint FROM json_array_elements_text(%s::json) AS elem(value))"
    )


def test_statement_without_json_each_is_not_rewritten(conn: pg_runtime.Connection) -> None:
    conn.execute("SELECT value FROM other_json(?)", ("[]",))
    assert executed(conn) == ("SELECT value FROM other_json(%s)", ("[]",))


def test_insert_or_ignore_becomes_insert_on_conflict_do_nothing(
    conn: pg_runtime.Connection,
) -> None:
    conn.execute("insert or ignore into accounts (name) values (?)", ("card",))
    statement, params = executed(conn)
    assert (
        statement == "INSERT INTO accounts (name) values (%s) ON CONFLICT DO NOTHING RETURNING id"
    )
    assert params == ("card",)


@pytest.mark.parametrize("returned_id", [41, 907])
def test_identity_table_insert_appends_returning_id_and_sets_lastrowid(
    conn: pg_runtime.Connection, returned_id: int
) -> None:
    inner = conn.raw.cursor.return_value
    inner.fetchone = Mock(return_value=(returned_id,))
    cur = conn.execute("insert into users (email) values (?)", ("a@b",))
    statement, _ = executed(conn)
    assert statement == "insert into users (email) values (%s) RETURNING id"
    assert cur.lastrowid == returned_id


def test_insert_into_unknown_table_skips_returning_and_lastrowid(
    conn: pg_runtime.Connection,
) -> None:
    inner = conn.raw.cursor.return_value
    inner.rowcount = 1
    cur = conn.execute("insert into session_rows (data) values (?)", ("x",))
    statement, _ = executed(conn)
    assert statement == "insert into session_rows (data) values (%s)"
    assert cur.lastrowid is None
    assert inner.fetchone.call_count == 0


def test_insert_that_already_returns_keeps_the_users_own_clause(
    conn: pg_runtime.Connection,
) -> None:
    inner = conn.raw.cursor.return_value
    inner.rowcount = 1
    cur = conn.execute("insert into users (email) values (?) RETURNING id", ("a@b",))
    statement, _ = executed(conn)
    assert statement == "insert into users (email) values (%s) RETURNING id"
    assert cur.lastrowid is None


def test_named_parameters_become_postgres_placeholders(
    conn: pg_runtime.Connection,
) -> None:
    conn.execute("insert into splits (amount) values (:amt)", {"amt": 5})
    statement, params = executed(conn)
    assert statement == "insert into splits (amount) values (%(amt)s) RETURNING id"
    assert params == {"amt": 5}


def test_percent_signs_are_escaped_only_when_parameters_are_bound(
    conn: pg_runtime.Connection,
) -> None:
    conn.execute("select '100%' from t where a like ?", ("b",))
    statement, _ = executed(conn)
    assert statement == "select '100%%' from t where a like %s"
    conn.execute("select '100%' from t")
    statement, _ = executed(conn)
    assert statement == "select '100%' from t"


def test_upper_case_insert_or_ignore_is_rewritten_the_same_way(
    conn: pg_runtime.Connection,
) -> None:
    conn.execute("INSERT OR IGNORE INTO accounts (name) VALUES (?)", ("card",))
    statement, _ = executed(conn)
    assert statement == (
        "INSERT INTO accounts (name) VALUES (%s) ON CONFLICT DO NOTHING RETURNING id"
    )


def test_integrity_failure_maps_to_the_sqlite_error_type(
    conn: pg_runtime.Connection,
) -> None:
    conn.raw.cursor.return_value.execute = Mock(side_effect=psycopg.IntegrityError("duplicate key"))
    with pytest.raises(sqlite3.IntegrityError) as raised:
        conn.execute("insert into users (email) values ('a@b')")
    assert str(raised.value) == "database integrity constraint"


def test_statement_candidate_hashes_remain_text(conn: pg_runtime.Connection) -> None:
    conn.execute(
        "SELECT id FROM transactions WHERE hash IN (SELECT value FROM json_each(?))"
        " OR import_hash IN (SELECT value FROM json_each(?))",
        ('["abc"]', '["abc"]'),
    )
    statement, params = executed(conn)
    assert statement.count("value::text") == 2
    assert params == ('["abc"]', '["abc"]')
