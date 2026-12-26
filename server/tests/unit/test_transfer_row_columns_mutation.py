# Copyright (c) 2026
"""
Column-name contracts for the transfer ledger reads.

The same hand-written SQL runs against both supported backends, but only
PostgreSQL hands back named records whose column lookup is exactly case
sensitive and refuses an unknown column. A projection that renames a column
still resolves under sqlite while it reads as a missing column in production,
silently dropping a leg of a real transfer instead of failing. Every read is
therefore pinned to the exact spellings its record type looks up, and to the
column it must refuse to coerce when the database disagrees. Statements are
answered by exact text, so a query that changes shape surfaces as an unknown
statement instead of quietly succeeding.
"""

import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import ClassVar

import pytest

from monori.server.app import transfer_service as service
from monori.server.app.db_records import RowTypeError, RowValueError
from monori.server.app.pg_runtime import Record

USER_ID = 42

Cell = int | str | None
Cells = tuple[Cell, ...]
Pair = tuple[int, int]
StatementKey = tuple[str, Cells]


class Renamed:
    """Mark an override as a column spelling rather than a cell value."""

    def __init__(self, column: str) -> None:
        self.column = column


def renamed(column: str) -> Renamed:
    """Ask for a column to arrive under a spelling other than the one readers want."""
    return Renamed(column)


TX_COLUMNS = (
    "id",
    "date",
    "amount",
    "currency",
    "base_amount",
    "description",
    "bank_category",
    "mcc",
    "category_id",
    "account_id",
    "transfer_id",
    "comment",
    "source",
    "hidden",
)
TX_VALUES: Cells = (
    11,
    "2026-03-10T09:00:00",
    -5000,
    "RUB",
    -5000,
    "coffee",
    "",
    "",
    3,
    7,
    None,
    "",
    "manual",
    0,
)


class FakeRecord(Record):
    """A psycopg shaped row: named lookup that is exactly case sensitive."""

    _fields: ClassVar[tuple[str, ...]] = ()


def record(columns: tuple[str, ...], values: Cells) -> FakeRecord:
    """Build a named record that answers only the exact spellings given."""
    return type("MadeRecord", (FakeRecord,), {"_fields": columns})(values)


def linkable_row(**overrides: Cell | Renamed) -> FakeRecord:
    """Build a row from the linkable-transaction projection."""
    return build_row(LINKABLE_COLUMNS, LINKABLE_CELLS, overrides)


def tx_row(**overrides: Cell | Renamed) -> FakeRecord:
    """Build a full transaction row as the ownership projection returns it."""
    return build_row(TX_COLUMNS, TX_VALUES, overrides)


def rejection_row(**overrides: Cell | Renamed) -> FakeRecord:
    """Build a row from the rejection projection."""
    names = ("out_tx_id", "in_tx_id")
    defaults: Cells = (11, 12)
    return build_row(names, defaults, overrides)


def build_row(
    names: tuple[str, ...],
    defaults: Cells,
    overrides: Mapping[str, Cell | Renamed],
) -> FakeRecord:
    """
    Build a record whose columns and cells follow ``overrides``.

    An entry keyed by a column name may hold a plain value, which replaces the
    cell, or a renamed pair, which replaces the column spelling instead.
    """
    columns: list[str] = []
    cells: list[Cell] = []
    for name, default in zip(names, defaults, strict=True):
        override = overrides.get(name)
        if isinstance(override, Renamed):
            columns.append(override.column)
            cells.append(default)
        elif override is None and name not in overrides:
            columns.append(name)
            cells.append(default)
        else:
            columns.append(name)
            cells.append(override)
    return record(tuple(columns), tuple(cells))


class FakeResult:
    """Serve one preset row set for a single matched statement."""

    def __init__(self, rows: list[FakeRecord]) -> None:
        self.rows = rows

    def __iter__(self) -> Iterator[FakeRecord]:
        return iter(self.rows)

    def fetchone(self) -> FakeRecord | None:
        return self.rows[0] if self.rows else None


class FakeConnection:
    """Answer registered statements by exact text; anything else is an error."""

    def __init__(self, statements: dict[StatementKey, list[FakeRecord]]) -> None:
        self.statements = statements
        self.executed: list[StatementKey] = []

    def execute(self, sql: str, params: Cells = ()) -> FakeResult:
        key = (" ".join(sql.split()), params)
        self.executed.append(key)
        if key not in self.statements:
            raise AssertionError("unmatched statement: " + sql)
        return FakeResult(self.statements[key])

    @property
    def in_transaction(self) -> bool:
        return False


def connection_for(
    pairs: Sequence[tuple[StatementKey, list[FakeRecord]]],
) -> FakeConnection:
    """Build a fake connection that answers exactly these statement fingerprints."""
    table: dict[StatementKey, list[FakeRecord]] = {}
    for sql, params, rows in pairs:
        table[(" ".join(sql.split()), params)] = rows
    return FakeConnection(table)


REJECTIONS_SQL = (
    "SELECT r.out_tx_id, r.in_tx_id FROM transfer_rejections r"
    " JOIN transactions t ON t.id = r.out_tx_id"
    " JOIN accounts a ON a.id = t.account_id WHERE a.user_id=?"
)


LINKABLE_COLUMNS = (
    "id",
    "date",
    "amount",
    "currency",
    "description",
    "account_id",
    "transfer_id",
    "off_budget",
    "transaction_sign",
)
LINKABLE_CELLS: Cells = (11, "2026-03-10T09:00:00", -5000, "RUB", "coffee", 7, None, 0, None)


def read_linkable(row: FakeRecord) -> list[FakeRecord]:
    """
    Drive the real candidates() read over one linkable row and capture it.

    The pairing stage is stubbed out, so what is observed is exactly what the
    projection and its validators produced, without a second transaction having
    to look like the other leg of a transfer.
    """
    seen: list[FakeRecord] = []

    def capture(
        rows: Sequence[FakeRecord], _days: int, _rejected: Sequence[Pair] = ()
    ) -> list[FakeRecord]:
        seen.extend(rows)
        return []

    connection = connection_for(
        [
            (service.LINKABLE_COLUMNS, (USER_ID,), [row]),
            (REJECTIONS_SQL, (USER_ID,), []),
        ]
    )
    original = service.find_pairs
    service.find_pairs = capture
    try:
        service.candidates(connection, USER_ID, max_days=0)
    finally:
        service.find_pairs = original
    return seen


LINKABLE_BAD_CELLS: tuple[tuple[str, Cell, str], ...] = (
    ("id", "seven", "an int"),
    ("date", 42, "a str"),
    ("amount", "50.00", "an int"),
    ("currency", 42, "a str"),
    ("description", 42, "a str"),
    ("account_id", 7.0, "an int"),
    ("transfer_id", 3, "a str"),
    ("off_budget", "0", "an int"),
    ("transaction_sign", "-1", "an int"),
)


@pytest.mark.parametrize(("column", "cell", "expect"), LINKABLE_BAD_CELLS)
def test_candidates_refuse_a_wrongly_typed_column_under_its_own_name(
    column: str, cell: Cell, expect: str
) -> None:
    """A wrongly typed column is refused, naming exactly the column it reads."""
    with pytest.raises(RowTypeError) as error:
        read_linkable(linkable_row(**{column: cell}))
    assert "SQL column " + repr(column) in str(error.value)
    assert expect in str(error.value)


@pytest.mark.parametrize("column", LINKABLE_COLUMNS)
def test_candidates_read_every_linkable_column_by_that_exact_name(column: str) -> None:
    """
    A projection that renames a column breaks the read instead of reading NULL.

    candidates() reads the value out of the row itself, so the record lookup
    failure surfaces directly and names the column that went missing.
    """
    broken = linkable_row(**{column: renamed(column.upper())})
    with pytest.raises(IndexError, match="^" + column + "$"):
        read_linkable(broken)


def test_candidates_keep_a_null_transfer_marker_read_as_none() -> None:
    """The nullable leg marker survives the read as None, keeping the leg linkable."""
    rows = read_linkable(linkable_row(transfer_id=None))
    assert [row.transfer_id for row in rows] == [None]


def read_rejections(rows: list[FakeRecord]) -> set[Pair]:
    """Feed pre-built rejection rows through the real rejections() read."""
    return service.rejections(connection_for([(REJECTIONS_SQL, (USER_ID,), rows)]), USER_ID)


@pytest.mark.parametrize("column", ["out_tx_id", "in_tx_id"])
def test_rejections_read_both_leg_columns_by_that_exact_name(column: str) -> None:
    """A renamed rejection column is a missing column, not an invisible pair."""
    broken = rejection_row(**{column: renamed(column.upper())})
    with pytest.raises(IndexError, match="^" + column + "$"):
        read_rejections([broken])


@pytest.mark.parametrize("column", ["out_tx_id", "in_tx_id"])
def test_rejections_refuse_a_wrongly_typed_leg_column_under_its_own_name(column: str) -> None:
    """A rejection id must be a real int, reported under the column it reads."""
    with pytest.raises(RowTypeError) as error:
        read_rejections([rejection_row(**{column: "11"})])
    assert "SQL column " + repr(column) in str(error.value)


def test_rejections_round_trip_the_stored_pair() -> None:
    """The stored pair survives the read unchanged, so detection still skips it."""
    assert read_rejections([rejection_row()]) == {(11, 12)}


OWNED_SQL = (
    "SELECT t.* FROM transactions t JOIN accounts a ON a.id = t.account_id"
    " WHERE t.id=? AND a.user_id=?"
)


def read_owned(tx_id: int = 11, uid: int = USER_ID) -> FakeRecord | None:
    """Feed a single transaction row through the real ownership lookup."""
    connection = connection_for([(OWNED_SQL, (tx_id, uid), [tx_row()])])
    return service.owned_tx(connection, uid, tx_id)


def test_owned_tx_reads_the_whole_transaction_projection() -> None:
    """The ownership read must deliver every column the record needs."""
    record_value = read_owned()
    assert record_value is not None
    assert record_value.id == 11
    assert record_value.amount == -5000
    assert record_value.transfer_id is None


@pytest.mark.parametrize("column", TX_COLUMNS)
def test_owned_tx_refuses_a_projection_that_renames_a_column(column: str) -> None:
    """
    Renaming a column in the ownership projection loses that field outright.

    Every column is named back to the caller, so a projection that drifts away
    from the record is attributable instead of silently reading a wrong value.
    """
    connection = connection_for(
        [(OWNED_SQL, (11, USER_ID), [tx_row(**{column: renamed(column.upper())})])]
    )
    with pytest.raises(RowValueError, match=repr(column)):
        service.owned_tx(connection, USER_ID, 11)


@pytest.fixture
def ledger() -> Iterator[sqlite3.Connection]:
    """
    Build the real schema so statement semantics stay observable.

    A projection is only correct if it still runs, and still names its columns,
    against an actual database. The fakes pin the reader; this pins the SQL.
    """
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    schema = Path(service.__file__).resolve().parent.parent / "schema.sql"
    if not schema.is_file():
        message = "schema.sql is not beside the module under test: " + str(schema)
        raise AssertionError(message)
    connection.executescript(schema.read_text())
    connection.execute(
        "INSERT INTO users (id, email, email_canonical, password_hash, created_at)"
        " VALUES (?, ?, ?, 'hash', '2026-01-01')",
        (USER_ID, "u@example.invalid", "u@example.invalid"),
    )
    connection.execute(
        "INSERT INTO accounts (id, user_id, name) VALUES (?, ?, ?)",
        (7, USER_ID, "Checking"),
    )
    connection.execute(
        "INSERT INTO accounts (id, user_id, name) VALUES (?, ?, ?)",
        (8, USER_ID, "Wallet"),
    )
    try:
        yield connection
    finally:
        connection.close()


def add_tx(connection: sqlite3.Connection, tx_id: int, amount: int, account: int) -> None:
    """Insert a minimal ledger transaction owned by the test user."""
    connection.execute(
        "INSERT INTO transactions"
        " (id, amount, currency, base_amount, account_id, date, description, hash)"
        " VALUES (?, ?, 'RUB', ?, ?, '2026-03-10T09:00:00', 'coffee', ?)",
        (tx_id, amount, amount, account, "hash-" + str(tx_id)),
    )


def test_owned_tx_still_reads_a_row_from_the_real_schema(ledger: sqlite3.Connection) -> None:
    """The ownership projection must keep delivering a readable full row."""
    add_tx(ledger, 11, -5000, 7)
    record_value = service.owned_tx(ledger, USER_ID, 11)
    assert record_value is not None
    assert record_value.id == 11
    assert record_value.account_id == 7
    assert service.owned_tx(ledger, 999, 11) is None


def test_rejections_scope_pairs_to_the_owner_over_the_real_schema(
    ledger: sqlite3.Connection,
) -> None:
    """
    A rejected pair is only hidden from its own owner.

    The join walks from the rejection to the outflow leg and from there to the
    account owner, so dropping either join widens the set to other users.
    """
    add_tx(ledger, 11, -5000, 7)
    add_tx(ledger, 12, 5000, 8)
    ledger.execute(
        "INSERT INTO users (id, email, email_canonical, password_hash, created_at)"
        " VALUES (999, 'other@example.invalid', 'other@example.invalid', 'hash', '2026-01-01')"
    )
    ledger.execute("INSERT INTO accounts (id, user_id, name) VALUES (77, 999, 'Theirs')")
    ledger.execute("INSERT INTO accounts (id, user_id, name) VALUES (78, 999, 'Their Wallet')")
    add_tx(ledger, 21, -100, 77)
    add_tx(ledger, 22, 100, 78)
    ledger.executemany(
        "INSERT INTO transfer_rejections (out_tx_id, in_tx_id) VALUES (?, ?)",
        [(11, 12), (21, 22)],
    )
    assert service.rejections(ledger, USER_ID) == {(11, 12)}


def test_candidates_link_only_columns_the_projection_selects(
    ledger: sqlite3.Connection,
) -> None:
    """A real pair is proposed, and a leg already in a transfer is not."""
    add_tx(ledger, 11, -5000, 7)
    add_tx(ledger, 12, 5000, 8)
    pairs = [(row.out_tx_id, row.in_tx_id) for row in service.candidates(ledger, USER_ID, 0)]
    assert pairs == [(11, 12)]
    ledger.execute("UPDATE transactions SET transfer_id='t1' WHERE id=12")
    assert service.candidates(ledger, USER_ID, 0) == []


def test_link_split_and_list_round_trip_over_the_real_schema(
    ledger: sqlite3.Connection,
) -> None:
    """
    Merge a pair, list it, undo it, and merge it again.

    The transfers statements name their columns positionally against the real
    table; listing is what proves the projection still matches the row the
    insert wrote, and the second merge is what proves the undo really put both
    ledger rows back the way they were.
    """
    add_tx(ledger, 11, -5000, 7)
    add_tx(ledger, 12, 5000, 8)
    transfer_id = service.link(ledger, USER_ID, service.LinkRequest(11, 12))

    listed = service.list_transfers(ledger, USER_ID)
    assert [row.id for row in listed] == [transfer_id]
    assert listed[0].out_tx_id == 11
    assert listed[0].in_tx_id == 12
    assert listed[0].origin == "manual"

    assert service.split(ledger, USER_ID, transfer_id) is True
    assert service.list_transfers(ledger, USER_ID) == []

    again = service.link(ledger, USER_ID, service.LinkRequest(11, 12))
    assert [row.id for row in service.list_transfers(ledger, USER_ID)] == [again]


def test_reject_hides_a_pair_from_both_sides_and_link_clears_it(
    ledger: sqlite3.Connection,
) -> None:
    """
    A rejection is stored keyed by the pair, and a merge removes it again.

    The insert columns and the delete predicate both matter: reversing the pair
    on the way in, or on the way out, leaves a rejection that keeps hiding a
    pair the user has since merged.
    """
    add_tx(ledger, 11, -5000, 7)
    add_tx(ledger, 12, 5000, 8)
    service.reject(ledger, USER_ID, 11, 12)

    assert service.rejections(ledger, USER_ID) == {(11, 12)}
    assert service.candidates(ledger, USER_ID, 0) == []

    transfer_id = service.link(ledger, USER_ID, service.LinkRequest(11, 12))
    assert transfer_id
    assert service.rejections(ledger, USER_ID) == set()
    assert service.candidates(ledger, USER_ID, 0) == []

    assert service.split(ledger, USER_ID, transfer_id) is True
    assert [(row.out_tx_id, row.in_tx_id) for row in service.candidates(ledger, USER_ID, 0)] == [
        (11, 12)
    ]
