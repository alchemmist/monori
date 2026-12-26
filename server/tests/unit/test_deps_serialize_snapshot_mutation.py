# Copyright (c) 2026
"""
Pin the coercion and error-message contracts in ``deps`` serialization.

The mutation gate exercises only unit tests, and ``deps`` had survivors that no
test could reach because the failing states are never produced:

* ``snapshot`` aborts with a dedicated message when the transaction-count
  query unexpectedly returns no row; every existing probe always fed it a row.
* the validated ``COUNT(*)`` value is read under a fixed column label, so a
  regression to a different label is invisible unless the raised message is
  matched exactly rather than as a substring.
* ``serialize_transactions`` maps refund amounts read under the ``amount``
  label; the existing happy-path test asserted only the mapped value, never the
  label a coercion failure would name.

Each probe drives the real production function into one of those states and
asserts the exact diagnostic, so a mutant that renames the label or the message
fails the assertion instead of passing on a looser match.
"""

import sqlite3
from collections.abc import Iterator

import pytest

from monori.server.app.db_records import RowTypeError
from monori.server.app.deps import serialize_transactions, snapshot

_COUNT_LABEL = "count"
_NO_ROW_MESSAGE = "transaction count query returned no row"

_TX_SHAPE = (
    "CREATE TABLE r (id INTEGER, date TEXT, amount INTEGER, description TEXT,"
    " bank_category TEXT, mcc TEXT, category_id INTEGER, account_id INTEGER,"
    " transfer_id INTEGER, comment TEXT, source TEXT, hidden INTEGER, currency TEXT,"
    " base_amount INTEGER)"
)
_TX_INSERT = "INSERT INTO r VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'RUB', -100)"
_TX_VALUES: tuple[int | str | None, ...] = (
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
)
_LINK_SHAPE = (
    "CREATE TABLE r (refund_tx_id INTEGER, original_tx_id INTEGER, amount TEXT, part_uid TEXT)"
)
_LINK_BLOB = "INSERT INTO r VALUES (?, ?, x'010203', NULL)"
_COUNT_SHAPE = "CREATE TABLE r (c)"
_COUNT_INSERT = "INSERT INTO r VALUES (?)"


def _row(statement: str, insert: str, params: tuple) -> sqlite3.Row:
    """
    Build one ``sqlite3.Row`` from a throwaway in-memory table.

    Declaring the table inline lets a probe choose a column's affinity: a
    ``TEXT`` column keeps a ``x'..'`` blob as ``bytes``, which neither the int
    nor the text coercion accepts, so the row coercion is forced to raise.
    """
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute(statement)
    connection.execute(insert, params)
    row = connection.execute("SELECT * FROM r").fetchone()
    assert row is not None
    return row


def _tx_row(tx_id: int) -> sqlite3.Row:
    """
    Return a full transaction row matching the ``serialize_transactions`` shape.
    """
    return _row(_TX_SHAPE, _TX_INSERT, (tx_id, *_TX_VALUES[1:]))


def _link_row_blob_amount(refund_tx_id: int, original_tx_id: int) -> sqlite3.Row:
    """
    Return a refund-link row whose joined ``amount`` is a raw blob.

    A blob is neither an ``int`` nor a ``str``, so reading it through the amount
    coercion raises naming that column's label -- the only way to observe which
    label the production code asks the coercion helper to blame.
    """
    return _row(_LINK_SHAPE, _LINK_BLOB, (refund_tx_id, original_tx_id))


def _scalar_row(value: float) -> sqlite3.Row:
    """
    Wrap a COUNT scalar in a one-column row, as sqlite3 hands back aggregates.
    """
    return _row(_COUNT_SHAPE, _COUNT_INSERT, (value,))


class _Result:
    """
    Serve preset rows to whichever query iterates it, or none on fetchone.
    """

    def __init__(self, rows: list[sqlite3.Row]) -> None:
        self._rows = rows

    def __iter__(self) -> Iterator:
        return iter(self._rows)

    def fetchone(self) -> sqlite3.Row | None:
        """
        Return the first preset row, mirroring a sqlite3 cursor result.
        """
        return self._rows[0] if self._rows else None


class _LinkCursor:
    """
    Answer the split lookup with nothing and the refund-link query with rows.
    """

    def __init__(self, link_rows: list[sqlite3.Row]) -> None:
        self._link_rows = link_rows

    def execute(self, sql: str, _params: tuple) -> _Result:
        """
        Route the refund-link query to the preset rows; empty for the rest.
        """
        if "FROM accounts" in sql:
            return _Result(
                [_row("CREATE TABLE r (id, currency)", "INSERT INTO r VALUES (1,'RUB')", ())]
            )
        if "FROM splits" in sql:
            return _Result([])
        return _Result(self._link_rows)


def test_serialize_transactions_blames_amount_column_for_refund_amount() -> None:
    """
    A refund amount of the wrong type must be reported under the ``amount`` label.
    """
    cursor = _LinkCursor([_link_row_blob_amount(2, 1)])
    with pytest.raises(RowTypeError) as excinfo:
        serialize_transactions(cursor, [_tx_row(1)])
    expected = f"SQL column 'amount' must be an int, got {bytes.__name__}"
    assert str(excinfo.value) == expected


class _SnapshotCursor:
    """
    Serve the count query a chosen scalar or the no-row failure state.
    """

    def __init__(self, mode: str) -> None:
        self._mode = mode

    def execute(self, sql: str, _params: tuple) -> _Result:
        """
        Answer the count query per the probe's mode; nothing for the rest.
        """
        if "COUNT(*)" not in sql:
            return _Result([])
        if self._mode == "missing":
            return _Result([])
        value = 2.5 if self._mode == "float" else 2
        return _Result([_scalar_row(value)])


class _SnapshotConn:
    """
    A connection whose only cursor answers the snapshot count probes.
    """

    def __init__(self, mode: str) -> None:
        self._mode = mode

    def cursor(self) -> _SnapshotCursor:
        """
        Return the count-only cursor.
        """
        return _SnapshotCursor(self._mode)

    def execute(self, sql: str, _params: tuple) -> _Result:
        """
        Answer transfer listing (the only connection-level query) with nothing.
        """
        del sql
        return _Result([])


def test_snapshot_reports_no_row_when_count_query_is_empty() -> None:
    """
    An empty count result must abort with the dedicated no-row message.
    """
    with pytest.raises(RuntimeError) as excinfo:
        snapshot(_SnapshotConn("missing"), 1, tx_limit=0)
    assert str(excinfo.value) == _NO_ROW_MESSAGE


def test_snapshot_count_failure_blames_the_count_label_exactly() -> None:
    """
    A non-integer count must be reported under exactly the ``count`` label.
    """
    with pytest.raises(RowTypeError) as excinfo:
        snapshot(_SnapshotConn("float"), 1, tx_limit=0)
    expected = f"SQL column {_COUNT_LABEL!r} must be an int, got {float.__name__}"
    assert str(excinfo.value) == expected
