# Copyright (c) 2026
"""
Mutation-focused unit coverage for the connection row loaders and writers.

These helpers sit on the SQLite/PostgreSQL boundary: ``_load`` turns a raw
result row into a ``ConnectionRow`` through the typed ``row_*`` accessors,
``_optional_blob`` guards the two encrypted blobs, and ``_mark_error`` /
``_mark_connected`` write the sync status back.  Before this module they were
only exercised end-to-end through HTTP routes, so a mutant that swapped a
column name, widened a status code or dropped a bound parameter survived the
unit suite untouched.

The fake rows are ``Record`` instances (the PostgreSQL row shape), whose named
lookup is case-sensitive.  That makes a mis-cased column constant -- the class
of change that a ``sqlite3.Row`` would silently absorb -- surface as a
``RowValueError``, which is exactly the regression we want the tests to catch.
"""

from collections.abc import Iterator
from typing import cast

import pytest
from fastapi import HTTPException

from monori.server.app.db_records import RowTypeError, RowValueError
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.domain_types import ConnectionStatus
from monori.server.app.pg_runtime import Record
from monori.server.app.routers import connections
from monori.server.app.routers import sync_runtime as runtime
from monori.server.app.routers.connection_context import ConnectionRow, LinkedAccount
from monori.server.app.routers.connection_delivery import _mark_connected, _mark_error
from monori.server.app.routers.sync_runtime import linked_accounts as _linked_accounts
from monori.server.app.routers.sync_runtime import load as _load
from monori.server.app.routers.sync_runtime import optional_blob as _optional_blob

type Cell = int | float | str | bytes | None


def _record(**columns: Cell) -> Record:
    """Build a case-sensitive named row from the given columns."""
    names = tuple(columns)
    record_type = type("Record", (Record,), {"__slots__": (), "_fields": names})
    return record_type(tuple(columns.values()))


def _connection_row_record(*, drop: tuple[str, ...] = (), **overrides: Cell) -> Record:
    """Build a full ``bank_connections`` result row as a ``Record``."""
    columns: dict[str, Cell] = {
        "id": 7,
        "bank": "tbank",
        "kind": "playwright",
        "credentials_encrypted": b"enc-creds",
        "session_encrypted": b"enc-session",
        "last_sync": "2026-02-01T10:00:00",
        "pending_account_id": 3,
        "status": "connected",
        "last_error": "boom",
        "created_at": "2026-01-01T00:00:00",
        "updated_at": "2026-01-02T00:00:00",
    }
    columns.update(overrides)
    for name in drop:
        columns.pop(name, None)
    return _record(**columns)


class _FakeCursor:
    """Record execute calls and replay a fixed fetch result."""

    def __init__(self, rows: tuple[Record, ...]) -> None:
        self._rows = rows
        self.calls: list[tuple[str, tuple[Cell, ...]]] = []

    def execute(self, sql: str, params: tuple[Cell, ...] = ()) -> "_FakeCursor":
        self.calls.append((sql, params))
        return self

    def fetchone(self) -> Record | None:
        return self._rows[0] if self._rows else None

    def __iter__(self) -> Iterator[Record]:
        return iter(self._rows)


class _FakeConnection:
    """Minimal stand-in for a DatabaseConnection recording writes."""

    def __init__(self, rows: tuple[Record, ...] = ()) -> None:
        self.cursor = _FakeCursor(rows)
        self.commits = 0

    def execute(self, sql: str, params: tuple[Cell, ...] = ()) -> _FakeCursor:
        return self.cursor.execute(sql, params)

    def commit(self) -> None:
        self.commits += 1


def _as_db(conn: _FakeConnection) -> DatabaseConnection:
    return cast("DatabaseConnection", conn)


def test_load_maps_every_column_onto_the_record() -> None:
    conn = _FakeConnection((_connection_row_record(),))
    row = _load(_as_db(conn), 7, 1)
    assert isinstance(row, ConnectionRow)
    assert row.id == 7
    assert row.bank == "tbank"
    assert row.kind == "playwright"
    assert row.credentials_encrypted == b"enc-creds"
    assert row.session_encrypted == b"enc-session"
    assert row.last_sync == "2026-02-01T10:00:00"
    assert row.pending_account_id == 3
    assert row.status is ConnectionStatus.CONNECTED
    assert row.last_error == "boom"
    assert row.created_at == "2026-01-01T00:00:00"
    assert row.updated_at == "2026-01-02T00:00:00"
    sql, params = conn.cursor.calls[0]
    assert sql.startswith("SELECT ")
    assert sql.rstrip().endswith("user_id=?")
    assert "FROM bank_connections" in sql
    assert "WHERE id=? AND user_id=?" in sql
    assert params == (7, 1)


def test_load_scopes_query_to_connection_and_owner() -> None:
    conn = _FakeConnection((_connection_row_record(),))
    _load(_as_db(conn), 42, 99)
    assert conn.cursor.calls[0][1] == (42, 99)


def test_load_raises_not_found_when_row_missing() -> None:
    conn = _FakeConnection(())
    with pytest.raises(HTTPException) as excinfo:
        _load(_as_db(conn), 7, 1)
    assert excinfo.value.status_code == 404
    assert excinfo.value.detail == "unknown connection"


def test_load_reads_typed_status_enum() -> None:
    conn = _FakeConnection((_connection_row_record(status="awaiting_sms"),))
    row = _load(_as_db(conn), 7, 1)
    assert row.status is ConnectionStatus.AWAITING_SMS


def test_load_rejects_mis_cased_column_name() -> None:
    conn = _FakeConnection((_connection_row_record(drop=("bank",), BANK="tbank"),))
    with pytest.raises(RowValueError):
        _load(_as_db(conn), 7, 1)


def test_load_rejects_wrong_type_for_required_int() -> None:
    conn = _FakeConnection((_connection_row_record(id="not-an-int"),))
    with pytest.raises(RowTypeError):
        _load(_as_db(conn), 7, 1)


def test_optional_blob_returns_none_for_null_column() -> None:
    row = _record(credentials_encrypted=None)
    assert _optional_blob(row, "credentials_encrypted") is None


def test_optional_blob_passes_through_bytes_and_memoryview() -> None:
    row = _record(blob=b"raw", view=memoryview(b"view"))
    assert _optional_blob(row, "blob") == b"raw"
    assert bytes(_optional_blob(row, "view")) == b"view"


def test_optional_blob_rejects_a_non_blob_column() -> None:
    row = _record(credentials_encrypted="plaintext")
    with pytest.raises(RowTypeError) as excinfo:
        _optional_blob(row, "credentials_encrypted")
    message = str(excinfo.value)
    assert "credentials_encrypted" in message
    assert "must be a blob" in message
    assert "str" in message


def test_mark_error_writes_status_message_and_commits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(runtime, "now", lambda: "2026-01-02T03:04:05")
    conn = _FakeConnection()
    _mark_error(_as_db(conn), 11, "bank said no")
    sql, params = conn.cursor.calls[0]
    assert sql.startswith("UPDATE ")
    assert sql.rstrip().endswith("WHERE id=?")
    assert "SET status='error'" in sql
    assert "last_error=?" in sql
    assert "pending_account_id=NULL" in sql
    assert "updated_at=?" in sql
    assert params == ("bank said no", "2026-01-02T03:04:05", 11)
    assert conn.commits == 1


def test_mark_connected_writes_status_timestamps_and_commits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(runtime, "now", lambda: "2026-01-02T03:04:05")
    conn = _FakeConnection()
    _mark_connected(_as_db(conn), 5)
    sql, params = conn.cursor.calls[0]
    assert sql.startswith("UPDATE ")
    assert sql.rstrip().endswith("WHERE id=?")
    assert "SET status='connected'" in sql
    assert "last_sync=COALESCE(?, last_sync)" in sql
    assert "last_error=NULL" in sql
    assert "pending_account_id=NULL" in sql
    assert "updated_at=?" in sql
    assert params == ("2026-01-02T03:04:05", "2026-01-02T03:04:05", 5)
    assert conn.commits == 1


def test_mark_connected_preserves_cursor_when_importing_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(runtime, "now", lambda: "2026-01-02T03:04:05")
    conn = _FakeConnection()
    _mark_connected(_as_db(conn), 5, advance=False)
    sql, params = conn.cursor.calls[0]
    assert "last_sync=COALESCE(?, last_sync)" in sql
    assert params == (None, "2026-01-02T03:04:05", 5)
    assert conn.commits == 1


def test_linked_accounts_maps_rows_in_query_order() -> None:
    rows = (
        _record(id=1, name="Alpha", bank_ref="a-ref"),
        _record(id=2, name="Beta", bank_ref=None),
    )
    conn = _FakeConnection(rows)
    accounts = _linked_accounts(_as_db(conn), 4, 9)
    assert accounts == [
        LinkedAccount(id=1, name="Alpha", bank_ref="a-ref"),
        LinkedAccount(id=2, name="Beta", bank_ref=None),
    ]
    sql, params = conn.cursor.calls[0]
    assert sql.startswith("SELECT ")
    assert sql.rstrip().endswith("ORDER BY sort, id")
    assert "FROM accounts" in sql
    assert "WHERE connection_id=? AND user_id=?" in sql
    assert params == (4, 9)
