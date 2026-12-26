# Copyright (c) 2026
"""Pin the required-column and count-label contracts in deps serialization."""

import sqlite3
from collections.abc import Iterator

import pytest

from monori.server.app import sync_lease
from monori.server.app.db_records import RowTypeError, RowValueError
from monori.server.app.deps import serialize_transactions, snapshot

RowValue = int | str | None

_TX_SHAPE = (
    "CREATE TABLE r (id INTEGER, date TEXT, amount INTEGER, description TEXT,"
    " bank_category TEXT, mcc TEXT, category_id INTEGER, account_id INTEGER,"
    " transfer_id INTEGER, comment TEXT, source TEXT, hidden INTEGER, currency TEXT,"
    " base_amount INTEGER)"
)
_TX_INSERT = "INSERT INTO r VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
_TX_VALUES: tuple[RowValue, ...] = (
    1,
    "2026-01-01",
    -100,
    "",
    "",
    "",
    None,
    1,
    None,
    "",
    "manual",
    0,
    "RUB",
    -100,
)
_LINK_SHAPE = (
    "CREATE TABLE r (refund_tx_id INTEGER, original_tx_id INTEGER, amount INTEGER, part_uid TEXT)"
)
_LINK_INSERT = "INSERT INTO r VALUES (?, ?)"
_LINK_BAD_SHAPE = "CREATE TABLE r (refund_tx_id INTEGER, WRONG_ORIG INTEGER)"
_ORIG_ONLY_SHAPE = "CREATE TABLE r (orig_only INTEGER)"
_C_SHAPE = "CREATE TABLE r (c INTEGER)"
_C_INSERT = "INSERT INTO r VALUES (?)"


def _new_conn() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    return connection


def _tx_row(tx_id: int) -> sqlite3.Row:
    """Build a full transaction row matching the serialize_transactions contract."""
    connection = _new_conn()
    connection.execute(_TX_SHAPE)
    connection.execute(_TX_INSERT, (tx_id, *_TX_VALUES[1:]))
    return connection.execute("SELECT * FROM r").fetchone()


def _link_row_orig_only(value: int) -> sqlite3.Row:
    """Return a refund_links row that lacks refund_tx_id entirely."""
    connection = _new_conn()
    connection.execute(_ORIG_ONLY_SHAPE)
    connection.execute(_C_INSERT, (value,))
    return connection.execute("SELECT * FROM r").fetchone()


def _link_row_bad(refund_tx_id: int, wrong_orig: int) -> sqlite3.Row:
    """Return a refund_links row that has refund_tx_id but names the original column wrongly."""
    connection = _new_conn()
    connection.execute(_LINK_BAD_SHAPE)
    connection.execute(_LINK_INSERT, (refund_tx_id, wrong_orig))
    return connection.execute("SELECT * FROM r").fetchone()


def _link_row_ok(refund_tx_id: int, original_tx_id: int) -> sqlite3.Row:
    """Return a joined refund row with the linked transaction amount."""
    connection = _new_conn()
    connection.execute(_LINK_SHAPE)
    connection.execute("INSERT INTO r VALUES (?, ?, ?, NULL)", (refund_tx_id, original_tx_id, 750))
    return connection.execute("SELECT * FROM r").fetchone()


def _c_row(value: RowValue) -> sqlite3.Row:
    """Return a COUNT result row labelled exactly ``c``."""
    connection = _new_conn()
    connection.execute(_C_SHAPE)
    connection.execute(_C_INSERT, (value,))
    return connection.execute("SELECT * FROM r").fetchone()


class _Result:
    """Serve preset rows to the two serialize_transactions queries."""

    def __init__(self, rows: list[sqlite3.Row]) -> None:
        self._rows = rows

    def __iter__(self) -> Iterator[sqlite3.Row]:
        return iter(self._rows)

    def fetchone(self) -> sqlite3.Row | None:
        return self._rows[0] if self._rows else None


class _LinkCursor:
    """Return preset rows for the two serialize_transactions queries."""

    def __init__(self, split_rows: list[sqlite3.Row], link_rows: list[sqlite3.Row]) -> None:
        self.connection = _new_conn()
        self.connection.execute("CREATE TABLE accounts (id INTEGER, currency TEXT)")
        self.connection.execute("INSERT INTO accounts VALUES (1, 'RUB')")
        self._split_rows = split_rows
        self._link_rows = link_rows

    def execute(self, sql: str, _params: tuple) -> _Result:
        if "FROM accounts" in sql:
            return _Result(self.connection.execute("SELECT * FROM accounts").fetchall())
        if "FROM splits" in sql:
            return _Result(self._split_rows)
        return _Result(self._link_rows)


class _CountResult:
    """Wrap the count scalar so fetchone returns a Row (matching sqlite3)."""

    def __init__(self, value: RowValue) -> None:
        self._value = value

    def __iter__(self) -> Iterator[sqlite3.Row]:
        return iter(())

    def fetchone(self) -> sqlite3.Row:
        return _c_row(self._value)


class _EmptyResult:
    """An empty iterable result (and fetchone is None) for non-count queries."""

    def __iter__(self) -> Iterator[sqlite3.Row]:
        return iter(())

    def fetchone(self) -> sqlite3.Row | None:
        return None


class _SnapshotCursor:
    """Serve an empty tx result and a configurable COUNT scalar."""

    def __init__(self, count_mode: str, connection: "_SnapshotConn") -> None:
        self._count_mode = count_mode
        self.connection = connection

    def execute(self, sql: str, _params: tuple) -> _EmptyResult | _CountResult:
        if "COUNT(*)" in sql:
            if self._count_mode == "text":
                return _CountResult(7.5)
            if self._count_mode == "none":
                return _CountResult(None)
            return _CountResult(7)
        return _EmptyResult()


class _SnapshotConn:
    """A connection whose cursor only answers the snapshot probes."""

    def __init__(self, count_mode: str) -> None:
        self._count_mode = count_mode

    def cursor(self) -> _SnapshotCursor:
        return _SnapshotCursor(self._count_mode, self)

    def execute(self, _sql: str, _params: tuple) -> _EmptyResult:
        return _EmptyResult()


def test_serialize_transactions_requires_refund_tx_id_column() -> None:
    """A refund_links row without refund_tx_id must fail, not read NULL."""
    cursor = _LinkCursor(split_rows=[], link_rows=[_link_row_orig_only(5)])
    with pytest.raises(RowValueError) as excinfo:
        serialize_transactions(cursor, [_tx_row(1)])
    assert "refund_tx_id" in str(excinfo.value)


def test_serialize_transactions_requires_original_tx_id_column() -> None:
    """A refund_links row without original_tx_id must fail, not read NULL."""
    cursor = _LinkCursor(split_rows=[], link_rows=[_link_row_bad(2, 5)])
    with pytest.raises(RowValueError) as excinfo:
        serialize_transactions(cursor, [_tx_row(1)])
    assert "original_tx_id" in str(excinfo.value)


def test_serialize_transactions_refund_link_round_trips() -> None:
    """The happy path maps both required refund columns onto the response."""
    cursor = _LinkCursor(split_rows=[], link_rows=[_link_row_ok(2, 1)])
    result = serialize_transactions(cursor, [_tx_row(1), _tx_row(2)])
    by_id = {tx.id: tx for tx in result}
    assert by_id[2].refund_of_id == 1
    assert by_id[1].refund_ids == [2]
    assert by_id[1].refund_amounts == {2: 750}


def test_snapshot_validates_count_under_the_count_label(monkeypatch: pytest.MonkeyPatch) -> None:
    """transactions_total must be a validated int; the COUNT label must be ``count``."""
    monkeypatch.setattr(sync_lease, "database_time", lambda _conn: 1_800_000_000)
    assert snapshot(_SnapshotConn("int"), 1, tx_limit=0).transactions_total == 7
    with pytest.raises(RowTypeError) as excinfo:
        snapshot(_SnapshotConn("text"), 1, tx_limit=0)
    assert "count" in str(excinfo.value)
    with pytest.raises(RowTypeError):
        snapshot(_SnapshotConn("none"), 1, tx_limit=0)
