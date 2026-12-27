# Copyright (c) 2026
"""Pin the PostgreSQL adapter's configuration, SQL translation and lock etiquette."""

import sqlite3
from decimal import Decimal
from typing import Any

import psycopg
import pytest

from monori.server.app import load_trace
from monori.server.app import pg_runtime as mod
from monori.server.app.pg_runtime import (
    Record,
    _translate_json_each,
    _translate_pragma,
    api_pool,
    check_socket,
    record_factory,
)


class Column:
    def __init__(self, name: str) -> None:
        self.name = name


class FakeCursor:
    def __init__(self, description: list[Column]) -> None:
        self.description = description


def test_record_factory_names_rows_and_normalizes_integral_decimals() -> None:
    build = record_factory(FakeCursor([Column("id"), Column("amount")]))
    row = build((7, Decimal(5)))
    assert isinstance(row, Record)
    assert row.keys() == ("id", "amount")
    assert row["id"] == 7
    assert row[1] == 5
    assert isinstance(row[1], int)


def test_record_factory_keeps_fractional_decimals() -> None:
    build = record_factory(FakeCursor([Column("amount")]))
    row = build((Decimal("5.5"),))
    assert row[0] == Decimal("5.5")


def test_record_lookup_by_unknown_name_raises_index_error() -> None:
    build = record_factory(FakeCursor([Column("id")]))
    row = build((1,))
    with pytest.raises(IndexError):
        _ = row["nope"]


def test_api_pool_pins_the_connection_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    class Recorder:
        def __init__(self, url: str, **kwargs: Any) -> None:
            captured["url"] = url
            captured.update(kwargs)

    monkeypatch.setattr(mod, "ConnectionPool", Recorder)
    api_pool("postgresql://db.example/monori")

    assert captured["url"] == "postgresql://db.example/monori"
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


class FakeInner:
    def __init__(self, *, rowcount: int = 0, row: tuple[int, ...] = (99,)) -> None:
        self.last: tuple[str, Any] = ("", ())
        self.rowcount = rowcount
        self.row = row
        self.results: list[Any] = []

    def execute(self, statement: str, params: Any) -> None:
        if params == (("boom",),) and statement.endswith("uniques") is False:
            pass
        self.statement = statement
        self.params = params

    def fetchone(self) -> Any:
        return self.row

    def executemany(self, statement: str, rows: Any) -> None:
        self.statement = statement
        self.rows = rows

    def fetchall(self) -> list[Any]:
        return []


class RawHandle:
    def __init__(self) -> None:
        self.statements: list[str] = []
        self.closed = False
        self.committed = 0
        self.rolled_back = 0

    def execute(self, sql: str, params: Any = ()) -> Any:
        self.statements.append(sql)
        return self

    def close(self) -> None:
        pass

    def commit(self) -> None:
        self.committed += 1

    def rollback(self) -> None:
        self.rolled_back += 1


def make_conn(monkeypatch: pytest.MonkeyPatch, *, stages: list[str]) -> mod.Connection:
    monkeypatch.setattr(load_trace, "stage", lambda label: context_null(label, stages))
    conn: mod.Connection = object.__new__(mod.Connection)
    conn._pool = None
    conn._raw = RawHandle()
    conn.locked = False
    conn.fake = FakeInner()
    conn._raw.cursor = lambda: conn.fake  # type: ignore[method-assign]
    return conn


class context_null:
    def __init__(self, label: str, stages: list[str]) -> None:
        stages.append(label)

    def __enter__(self) -> None:
        return None

    def __exit__(self, *args: object) -> None:
        return None


def write_conn(monkeypatch: pytest.MonkeyPatch, stages: list[str]) -> mod.Connection:
    return make_conn(monkeypatch, stages=stages)


def test_insert_into_identity_tables_gains_returning_id(monkeypatch: pytest.MonkeyPatch) -> None:
    stages: list[str] = []
    conn = write_conn(monkeypatch, stages)
    conn.locked = True
    conn.fake.rowcount = 1
    cursor = mod.Cursor(conn)
    cursor.execute("INSERT INTO categories (name) VALUES (?)", ("Groceries",))
    assert "RETURNING id" in conn.fake.statement
    assert conn.fake.statement.startswith("INSERT INTO categories")
    assert cursor.lastrowid == 99
    assert stages == ["db.sql"]


def test_returning_id_is_not_duplicated(monkeypatch: pytest.MonkeyPatch) -> None:
    stages: list[str] = []
    conn = write_conn(monkeypatch, stages)
    conn.locked = True
    cursor = mod.Cursor(conn)
    cursor.execute("INSERT INTO splits (txn) VALUES (?) RETURNING id", (1,))
    assert conn.fake.statement.count("RETURNING") == 1
    assert cursor.lastrowid is None


def test_insert_or_ignore_becomes_on_conflict_do_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    stages: list[str] = []
    conn = write_conn(monkeypatch, stages)
    conn.locked = True
    cursor = mod.Cursor(conn)
    cursor.execute("INSERT OR IGNORE INTO users (email) VALUES (?)", ("a@b.c",))
    assert (
        conn.fake.statement
        == "INSERT INTO users (email) VALUES (%s) ON CONFLICT DO NOTHING RETURNING id"
    )


def test_non_identity_inserts_do_not_return_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    stages: list[str] = []
    conn = write_conn(monkeypatch, stages)
    conn.locked = True
    cursor = mod.Cursor(conn)
    cursor.execute("INSERT INTO helper (x) VALUES (?)", (1,))
    assert "RETURNING" not in conn.fake.statement
    assert cursor.lastrowid is None


def test_write_statements_take_the_advisory_lock_once(monkeypatch: pytest.MonkeyPatch) -> None:
    stages: list[str] = []
    conn = write_conn(monkeypatch, stages)
    cursor = mod.Cursor(conn)
    cursor.execute("UPDATE accounts SET name=?", ("X",))
    assert conn._raw.statements == ["SELECT pg_advisory_xact_lock(1297043023)"]
    cursor.execute("DELETE FROM accounts WHERE id=?", (1,))
    assert len(conn._raw.statements) == 1
    assert "db.write_lock" in stages
    assert "db.sql" in stages


def test_reads_never_take_the_advisory_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    stages: list[str] = []
    conn = write_conn(monkeypatch, stages)
    cursor = mod.Cursor(conn)
    cursor.execute("SELECT * FROM accounts")
    assert conn._raw.statements == []
    cursor.execute("SELECT 1")
    assert conn._raw.statements == []
    assert "db.write_lock" not in stages


def test_placeholders_translate_from_sqlite_dialect(monkeypatch: pytest.MonkeyPatch) -> None:
    stages: list[str] = []
    conn = write_conn(monkeypatch, stages)
    conn.locked = True
    cursor = mod.Cursor(conn)
    cursor.execute("SELECT 50% ?", ("a",))
    assert conn.fake.params == ("a",)
    assert conn.fake.statement == "SELECT 50%% %s"


def test_named_parameters_use_dictionary_binding(monkeypatch: pytest.MonkeyPatch) -> None:
    stages: list[str] = []
    conn = write_conn(monkeypatch, stages)
    conn.locked = True
    cursor = mod.Cursor(conn)
    cursor.execute("SELECT :a, :b", {"a": 1, "b": 2})
    assert getattr(conn.fake, "params", None) == {"a": 1, "b": 2}
    assert "%(a)s" in conn.fake.statement
    assert "%(b)s" in conn.fake.statement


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


def test_connection_commit_clears_the_lock_under_trace_stage(monkeypatch) -> None:
    stages: list[str] = []
    conn = write_conn(monkeypatch, stages)
    conn.locked = True
    conn.commit()
    assert stages == ["db.commit"]
    assert conn.locked is False
    assert conn._raw.committed == 1


def test_connection_rollback_clears_the_lock() -> None:
    conn: mod.Connection = object.__new__(mod.Connection)
    raw = RawHandle()
    conn._pool = None
    conn._raw = raw
    conn.locked = True
    conn.rollback()
    assert conn.locked is False
    assert raw.rolled_back == 1


def test_connection_close_releases_the_pooled_handle() -> None:
    conn: mod.Connection = object.__new__(mod.Connection)
    raw = RawHandle()

    class Pool:
        conninfo = "x"

        def __init__(self) -> None:
            self.returned: list[RawHandle] = []

        def putconn(self, handle: RawHandle) -> None:
            self.returned.append(handle)

    pool = Pool()
    conn._pool = pool
    conn._raw = raw
    conn.close()
    assert pool.returned == [raw]
    assert raw.rolled_back == 1
    # Once closed the connection stops carrying a handle and never pings again.
    assert conn._raw is None
    with pytest.raises(psycopg.InterfaceError):
        conn.raw


def test_connection_close_closes_the_private_handle() -> None:
    conn: mod.Connection = object.__new__(mod.Connection)
    raw = RawHandle()
    closed: list[bool] = []
    raw.close = lambda: closed.append(True)  # type: ignore[method-assign]
    conn._pool = None
    conn._raw = raw
    conn.close()
    assert closed == [True]
    # A second close is a no-op, not an error.
    conn.close()


def test_pool_release_closes_handles_that_cannot_roll_back() -> None:
    conn: mod.Connection = object.__new__(mod.Connection)

    class BrokenRaw(RawHandle):
        def rollback(self) -> None:
            msg = "gone"
            raise psycopg.OperationalError(msg)

    raw = BrokenRaw()
    closed: list[bool] = []
    raw.close = lambda: closed.append(True)  # type: ignore[method-assign]

    class Pool:
        conninfo = "x"
        returned: list[RawHandle] = []

        def putconn(self, handle: RawHandle) -> None:
            Pool.returned.append(handle)

    conn._pool = Pool()
    conn._raw = raw
    conn.close()
    assert closed == [True]
    # The pool is told about the handle either way so its bookkeeping stays honest.
    assert len(Pool.returned) == 1


def test_context_manager_commits_on_success_and_rolls_back_on_error() -> None:
    conn: mod.Connection = object.__new__(mod.Connection)
    raw = RawHandle()
    conn._pool = None
    conn._raw = raw
    with conn:
        pass
    assert raw.committed == 1
    try:
        with conn:
            msg = "boom"
            raise ValueError(msg)
    except ValueError:
        pass
    assert raw.rolled_back == 1


def test_connection_init_connects_privately_with_traced_stage(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    def fake_connect(url: str, **kwargs: Any) -> RawHandle:
        captured["url"] = url
        captured.update(kwargs)
        return RawHandle()

    stages: list[str] = []
    monkeypatch.setattr(mod.psycopg, "connect", fake_connect)
    monkeypatch.setattr(load_trace, "stage", lambda label: context_null(label, stages))
    conn = mod.Connection("postgresql://pg.example/monori")
    assert captured == {
        "url": "postgresql://pg.example/monori",
        "cursor_factory": psycopg.ClientCursor,
        "row_factory": record_factory,
        "connect_timeout": 5,
    }
    assert stages == ["db.connect"]
    assert conn.locked is False


def test_connection_init_reuses_the_request_pool_for_matching_urls(monkeypatch) -> None:
    stages: list[str] = []

    class Pool:
        conninfo = "postgresql://pg.example/monori"
        acquired = 0

        def getconn(self) -> RawHandle:
            Pool.acquired += 1
            return RawHandle()

    raw_private = RawHandle()
    monkeypatch.setattr(mod.psycopg, "connect", lambda url, **kw: raw_private)
    monkeypatch.setattr(load_trace, "stage", lambda label: context_null(label, stages))
    with mod.request_pool(Pool()):  # type: ignore[arg-type]
        mod.Connection("postgresql://pg.example/monori")
        assert Pool.acquired == 1
        assert stages == ["db.pool.acquire"]
        other = mod.Connection("postgresql://pg.example/other")
        assert Pool.acquired == 1
        assert stages == ["db.pool.acquire", "db.connect"]
    assert other._raw is raw_private


def test_integrity_errors_surface_as_sqlite3_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    stages: list[str] = []
    conn = write_conn(monkeypatch, stages)

    def raise_integrity(statement: str, params: Any) -> None:
        msg = "dup"
        raise psycopg.errors.UniqueViolation(msg)

    conn.fake.execute = raise_integrity  # type: ignore[method-assign]
    conn.locked = True
    cursor = mod.Cursor(conn)
    with pytest.raises(sqlite3.IntegrityError):
        cursor.execute("INSERT INTO users (email) VALUES (?)", ("a",))


def test_check_socket_pings_at_most_once_per_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    pinged: list[RawHandle] = []
    monkeypatch.setattr(mod.ConnectionPool, "check_connection", pinged.append)

    class FakePgConn:
        def __init__(self) -> None:
            self.calls = 0

        def consume_input(self) -> None:
            self.calls += 1

    raw: Any = object.__new__(mod.PageConnection)
    fresh = FakePgConn()
    raw.pgconn = fresh
    from time import monotonic

    raw.checked_at = monotonic()
    mod.check_socket(raw)
    assert fresh.calls == 1
    assert pinged == []
    raw.checked_at = 0
    mod.check_socket(raw)
    assert pinged == [raw]
