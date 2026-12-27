# Copyright (c) 2026
"""Pin the PostgreSQL adapter's configuration, SQL translation and lock etiquette."""

import sqlite3
from contextlib import nullcontext
from decimal import Decimal
from time import monotonic
from unittest.mock import Mock, patch

import psycopg
import pytest

from monori.server.app import load_trace
from monori.server.app import pg_runtime as mod
from monori.server.app.pg_runtime import (
    _translate_json_each,
    _translate_pragma,
    api_pool,
    check_socket,
    record_factory,
)


def described(*names: str) -> Mock:
    columns = [Mock() for _ in names]
    for column, name in zip(columns, names, strict=True):
        column.name = name
    return Mock(description=columns)


def test_record_factory_names_rows_and_normalizes_integral_decimals() -> None:
    build = record_factory(described("id", "amount"))
    row = build((7, Decimal(5)))
    assert isinstance(row, mod.Record)
    assert row.keys() == ("id", "amount")
    assert row["id"] == 7
    assert row[1] == 5
    assert isinstance(row[1], int)


def test_record_factory_keeps_fractional_decimals() -> None:
    build = record_factory(described("amount"))
    row = build((Decimal("5.5"),))
    assert row[0] == Decimal("5.5")


def test_record_lookup_by_unknown_name_raises_index_error() -> None:
    build = record_factory(described("id"))
    row = build((1,))
    with pytest.raises(IndexError):
        _ = row["nope"]


def test_api_pool_pins_the_connection_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    factory = Mock()
    monkeypatch.setattr(mod, "ConnectionPool", factory)
    api_pool("postgresql://db.example/monori")
    captured = factory.call_args.kwargs
    assert factory.call_args.args == ("postgresql://db.example/monori",)
    assert captured["connection_class"] is mod.PageConnection
    assert captured["check"] is check_socket
    assert captured["open"] is False
    assert captured["min_size"] == 2
    assert captured["max_size"] == 8
    assert captured["max_waiting"] == 40
    assert captured["timeout"] == 5
    assert captured["max_idle"] == 120
    assert captured["max_lifetime"] == 900
    kwargs = captured["kwargs"]
    assert kwargs["cursor_factory"] is psycopg.ClientCursor
    assert kwargs["row_factory"] is record_factory
    assert kwargs["connect_timeout"] == 5
    assert kwargs["target_session_attrs"] == "read-write"


URL = "postgresql://pg.example/monori"


def trace_stages(monkeypatch: pytest.MonkeyPatch, stages: list[str]) -> None:
    def stage(label: str) -> nullcontext[None]:
        stages.append(label)
        return nullcontext()

    monkeypatch.setattr(load_trace, "stage", stage)


def write_conn(monkeypatch: pytest.MonkeyPatch, stages: list[str]) -> tuple[mod.Connection, Mock]:
    raw = Mock()
    raw.cursor.return_value.fetchone.return_value = (99,)
    raw.cursor.return_value.rowcount = 0
    monkeypatch.setattr(psycopg, "connect", Mock(return_value=raw))
    conn = mod.Connection(URL)
    trace_stages(monkeypatch, stages)
    return conn, raw


def test_insert_into_identity_tables_gains_returning_id(monkeypatch: pytest.MonkeyPatch) -> None:
    stages: list[str] = []
    conn, raw = write_conn(monkeypatch, stages)
    conn.locked = True
    raw.cursor.return_value.rowcount = 1
    cursor = mod.Cursor(conn)
    cursor.execute("INSERT INTO categories (name) VALUES (?)", ("Groceries",))
    assert "RETURNING id" in raw.cursor.return_value.execute.call_args.args[0]
    assert raw.cursor.return_value.execute.call_args.args[0].startswith("INSERT INTO categories")
    assert cursor.lastrowid == 99
    assert stages == ["db.sql"]


def test_returning_id_is_not_duplicated(monkeypatch: pytest.MonkeyPatch) -> None:
    stages: list[str] = []
    conn, raw = write_conn(monkeypatch, stages)
    conn.locked = True
    cursor = mod.Cursor(conn)
    cursor.execute("INSERT INTO splits (txn) VALUES (?) RETURNING id", (1,))
    assert raw.cursor.return_value.execute.call_args.args[0].count("RETURNING") == 1
    assert cursor.lastrowid is None


def test_insert_or_ignore_becomes_on_conflict_do_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    stages: list[str] = []
    conn, raw = write_conn(monkeypatch, stages)
    conn.locked = True
    cursor = mod.Cursor(conn)
    cursor.execute("INSERT OR IGNORE INTO users (email) VALUES (?)", ("a@b.c",))
    assert (
        raw.cursor.return_value.execute.call_args.args[0]
        == "INSERT INTO users (email) VALUES (%s) ON CONFLICT DO NOTHING RETURNING id"
    )


def test_non_identity_inserts_do_not_return_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    stages: list[str] = []
    conn, raw = write_conn(monkeypatch, stages)
    conn.locked = True
    cursor = mod.Cursor(conn)
    cursor.execute("INSERT INTO helper (x) VALUES (?)", (1,))
    assert "RETURNING" not in raw.cursor.return_value.execute.call_args.args[0]
    assert cursor.lastrowid is None


def test_write_statements_take_the_advisory_lock_once(monkeypatch: pytest.MonkeyPatch) -> None:
    stages: list[str] = []
    conn, raw = write_conn(monkeypatch, stages)
    cursor = mod.Cursor(conn)
    cursor.execute("UPDATE accounts SET name=?", ("X",))
    lock_key = int.from_bytes(b"MONO", "big")
    raw.execute.assert_called_once_with(f"SELECT pg_advisory_xact_lock({lock_key})")
    cursor.execute("DELETE FROM accounts WHERE id=?", (1,))
    raw.execute.assert_called_once()
    assert "db.write_lock" in stages
    assert "db.sql" in stages


def test_reads_never_take_the_advisory_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    stages: list[str] = []
    conn, raw = write_conn(monkeypatch, stages)
    cursor = mod.Cursor(conn)
    cursor.execute("SELECT * FROM accounts")
    raw.execute.assert_not_called()
    cursor.execute("SELECT 1")
    raw.execute.assert_not_called()
    assert "db.write_lock" not in stages


def test_placeholders_translate_from_sqlite_dialect(monkeypatch: pytest.MonkeyPatch) -> None:
    stages: list[str] = []
    conn, raw = write_conn(monkeypatch, stages)
    conn.locked = True
    cursor = mod.Cursor(conn)
    cursor.execute("SELECT 50% ?", ("a",))
    assert raw.cursor.return_value.execute.call_args.args[1] == ("a",)
    assert raw.cursor.return_value.execute.call_args.args[0] == "SELECT 50%% %s"


def test_named_parameters_use_dictionary_binding(monkeypatch: pytest.MonkeyPatch) -> None:
    stages: list[str] = []
    conn, raw = write_conn(monkeypatch, stages)
    conn.locked = True
    cursor = mod.Cursor(conn)
    cursor.execute("SELECT :a, :b", {"a": 1, "b": 2})
    assert raw.cursor.return_value.execute.call_args.args[1] == {"a": 1, "b": 2}
    assert "%(a)s" in raw.cursor.return_value.execute.call_args.args[0]
    assert "%(b)s" in raw.cursor.return_value.execute.call_args.args[0]


def test_pragmas_translate_to_postgres_equivalents() -> None:
    assert _translate_pragma("PRAGMA FOREIGN_KEYS=ON", "pragma foreign_keys=on") == "SELECT 1"
    assert (
        _translate_pragma("PRAGMA page_count", "pragma page_count")
        == "SELECT pg_database_size(current_database())"
    )
    assert _translate_pragma("PRAGMA page_size", "pragma page_size") == "SELECT 1"
    assert _translate_pragma("SELECT 1", "select 1") == "SELECT 1"


def test_json_each_translates_by_target_column_type() -> None:
    text_sql = (
        "SELECT ... FROM transactions WHERE t.source IN (SELECT value FROM json_each(?)) AND 1=1"
    )
    assert "::text" in _translate_json_each(text_sql)
    hash_sql = "DELETE FROM t WHERE hash IN (SELECT value FROM json_each(?))"
    assert "::text" in _translate_json_each(hash_sql)
    plain_sql = "SELECT id FROM t WHERE x IN (SELECT value FROM json_each(?))"
    assert "::bigint" in _translate_json_each(plain_sql)
    assert _translate_json_each("SELECT 1") == "SELECT 1"


def test_connection_commit_clears_the_lock_under_trace_stage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stages: list[str] = []
    conn, raw = write_conn(monkeypatch, stages)
    conn.locked = True
    conn.commit()
    assert stages == ["db.commit"]
    assert conn.locked is False
    raw.commit.assert_called_once_with()


def test_connection_rollback_clears_the_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    conn, raw = write_conn(monkeypatch, [])
    conn.locked = True
    conn.rollback()
    assert not conn.locked
    raw.rollback.assert_called_once_with()


@pytest.mark.parametrize("broken", [False, True])
def test_connection_close_releases_the_pooled_handle(*, broken: bool) -> None:
    pool = Mock(conninfo=URL)
    raw = pool.getconn.return_value
    if broken:
        raw.rollback.side_effect = psycopg.OperationalError("gone")
    with mod.request_pool(pool):
        conn = mod.Connection(URL)
    conn.close()
    raw.rollback.assert_called_once_with()
    pool.putconn.assert_called_once_with(raw)
    assert raw.close.call_count == int(broken)
    with pytest.raises(psycopg.InterfaceError):
        _ = conn.raw


def test_connection_close_closes_the_private_handle(monkeypatch: pytest.MonkeyPatch) -> None:
    conn, raw = write_conn(monkeypatch, [])
    conn.close()
    conn.close()
    raw.close.assert_called_once_with()


def test_context_manager_commits_on_success_and_rolls_back_on_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn, raw = write_conn(monkeypatch, [])
    with conn:
        pass
    raw.commit.assert_called_once_with()
    msg = "boom"
    with pytest.raises(ValueError, match=msg), conn:
        raise ValueError(msg)
    raw.rollback.assert_called_once_with()


def test_connection_init_connects_privately_with_traced_stage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stages: list[str] = []
    trace_stages(monkeypatch, stages)
    with patch.object(psycopg, "connect") as connect:
        conn = mod.Connection(URL)
    connect.assert_called_once_with(
        URL, cursor_factory=psycopg.ClientCursor, row_factory=record_factory, connect_timeout=5
    )
    assert stages == ["db.connect"]
    assert not conn.locked


def test_connection_init_reuses_the_request_pool_for_matching_urls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stages: list[str] = []
    trace_stages(monkeypatch, stages)
    pool = Mock(conninfo=URL)
    with patch.object(psycopg, "connect") as connect, mod.request_pool(pool):
        assert mod.Connection(URL).raw is pool.getconn.return_value
        assert mod.Connection("postgresql://pg.example/other").raw is connect.return_value
    pool.getconn.assert_called_once_with()
    assert stages == ["db.pool.acquire", "db.connect"]


def test_integrity_errors_surface_as_sqlite3_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    stages: list[str] = []
    conn, raw = write_conn(monkeypatch, stages)

    raw.cursor.return_value.execute.side_effect = psycopg.errors.UniqueViolation("dup")
    conn.locked = True
    cursor = mod.Cursor(conn)
    with pytest.raises(sqlite3.IntegrityError):
        cursor.execute("INSERT INTO users (email) VALUES (?)", ("a",))


def test_check_socket_pings_at_most_once_per_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    ping = Mock()
    monkeypatch.setattr(mod.ConnectionPool, "check_connection", ping)
    raw = Mock(checked_at=monotonic())
    mod.check_socket(raw)
    raw.pgconn.consume_input.assert_called_once_with()
    ping.assert_not_called()
    raw.checked_at = 0
    mod.check_socket(raw)
    ping.assert_called_once_with(raw)
