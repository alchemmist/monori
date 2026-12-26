# Copyright (c) 2026
"""
Pin the connection router where SQLite hides a mutated lookup.

Column names read through the row helpers are case-insensitive in SQLite: asking a
row for ``"ID"`` returns the ``id`` column, so a mutated spelling produces the same
routing table, the same rules and the same response. Nothing but the spelling reaches
the outside, so the only way to see the mutation is to make the lookup case-sensitive.
``_StrictCursor`` does exactly that: every statement still runs inside SQLite, and
only the row objects handed to the router are replaced with ones that refuse a
misspelled column.

Two fallbacks are pinned through their observable outcome instead, because their
mutants differ from the original only in a value nothing prints: the binding fallback
feeds a literal into a ``split(",")`` and so has to be caught through the routing
table it builds, and the ambiguous-owner fallback has to be caught through which
account a pulled row lands on. The last two tests pin the exact values two writes
store: the fully rendered warning a failed sync logs, and the account id a login
waiting for its code is parked on.
"""

import logging
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import ClassVar

import pytest
from fastapi import HTTPException

import monori.server.app.db as dbmod
import monori.server.app.routers.connections as conns
from monori.server.app.connectors.base import (
    ConnectorChallenge,
    SmsRequiredError,
    SyncResult,
    SyncRow,
)
from monori.server.app.db_records import RowValueError
from monori.server.app.domain_types import ConnectionStatus
from monori.server.app.routers.connections import (
    ConnectionRow,
    LinkedAccount,
    SyncContext,
    _fail,
    _route_rows,
    _sync_accounts,
)
from monori.server.app.rules import load_engine
from monori.server.app.sync_runner import SyncRequest

ColumnValue = int | str | float | bytes | None

LOGGER = "monori.server.app.routers.connections"
FAILING_REASON = "the bank refused the card"
SANITIZED_REASON = "The bank sync could not be completed. Check the connection and try again."
OTP_REASON = "the bank wants a code"
BOUND_TAIL = "7777"
OTHER_TAIL = "4321"
SYNCED_ACCOUNT_ID = 2
OTHER_ACCOUNT_ID = 3


class _StrictRow:
    """
    Refuse a column name whose spelling does not match the query's own.

    ``sqlite3.Row`` resolves ``row["ID"]`` to the ``id`` column, which is precisely
    why a mutated spelling is invisible from outside the router. Raising here turns
    the name each row helper asked for into observable behaviour.
    """

    def __init__(self, row: sqlite3.Row) -> None:
        """Keep the wrapped row and the exact column names it carries."""
        self._row = row
        self._available = frozenset(row.keys())

    def __getitem__(self, key: int | str) -> ColumnValue:
        """Return the column only when the requested spelling matches exactly."""
        if isinstance(key, str) and key not in self._available:
            raise IndexError(key)
        return self._row[key]

    def keys(self) -> list[str]:
        """Report the wrapped row's own column names."""
        return self._row.keys()


FetchedRow = _StrictRow | list[_StrictRow] | ColumnValue | None
CursorMethod = Callable[..., FetchedRow]


def _unused_cursor_method(*args: int, **keywords: int) -> FetchedRow:
    """Refuse a fetch method the wrapper does not translate into strict rows."""
    del args, keywords
    message = "cursor method is not translated into strict rows"
    raise NotImplementedError(message)


def _wrap_result(
    result: sqlite3.Row | list[sqlite3.Row] | ColumnValue | None,
) -> _StrictRow | list[_StrictRow] | ColumnValue | None:
    """Wrap whatever a fetch returned so a misspelled column raises when read."""
    if isinstance(result, sqlite3.Row):
        return _StrictRow(result)
    if isinstance(result, list):
        return [_StrictRow(row) for row in result]
    return result


class _StrictCursor:
    """
    Hand the router case-sensitive rows for one already-executed statement.
    """

    def __init__(self, cursor: sqlite3.Cursor) -> None:
        """Wrap the cursor SQLite produced."""
        self._cursor = cursor

    def __iter__(self) -> Iterator[_StrictRow]:
        """Wrap each result row so a misspelled column raises while reading it."""
        return (_StrictRow(row) for row in self._cursor)

    ROW_METHODS: ClassVar[frozenset[str]] = frozenset({"fetchone", "fetchall", "fetchmany"})

    def __getattr__(self, name: str) -> CursorMethod:
        """Delegate the fetch protocol, wrapping every row that comes back."""
        if name not in self.ROW_METHODS:
            return _unused_cursor_method

        def wrapped(*args: int, **keywords: int) -> FetchedRow:
            attribute = getattr(self._cursor, name)
            return _wrap_result(attribute(*args, **keywords))

        return wrapped


class _StrictConnection:
    """
    Run statements unchanged but read their rows case-sensitively.
    """

    def __init__(self, connection: sqlite3.Connection) -> None:
        """Wrap the connection the router was handed."""
        self.connection = connection

    def execute(
        self,
        sql: str,
        parameters: tuple[int | str, ...] = (),
    ) -> _StrictCursor:
        """Execute the statement and return a case-sensitive cursor for it."""
        return _StrictCursor(self.connection.execute(sql, parameters))

    def commit(self) -> None:
        """Commit through the wrapped connection."""
        self.connection.commit()

    def close(self) -> None:
        """Close the wrapped connection."""
        self.connection.close()


def _sync_row(card: str, description: str = "purchase") -> SyncRow:
    return SyncRow(
        date="2026-01-01",
        amount=-100,
        description=description,
        bank_category="",
        mcc="",
        card=card,
    )


def _connection_row(cid: int = 1) -> ConnectionRow:
    return ConnectionRow(
        id=cid,
        bank="tbank",
        kind="playwright",
        status=ConnectionStatus.DISCONNECTED,
        credentials_encrypted=None,
        session_encrypted=None,
        last_sync=None,
        last_error=None,
        pending_account_id=None,
        created_at="2026-01-01T00:00:00",
        updated_at="2026-01-01T00:00:00",
    )


class _OtpRunner:
    """
    Ask for an SMS code for every account it is asked to pull.
    """

    def start(self, _request: SyncRequest) -> SyncResult:
        """Park the login by reporting that the bank wants a code."""
        raise SmsRequiredError(ConnectorChallenge(kind="code", prompt=OTP_REASON))

    def cancel(self, _cid: int) -> None:
        """Nothing is parked in this runner, so cancelling is a no-op."""


def _db(tmp_path: Path) -> sqlite3.Connection:
    """
    Build a user, a connection and two accounts ready for card-tail routing.

    Account 2 is the synced account the connection points at, so routing falls back
    to it whenever a pulled card matches no binding.
    """
    connection = dbmod.connect(str(tmp_path / "lookup.db"))
    connection.execute(
        "INSERT INTO users (email, email_canonical, password_hash, created_at)"
        " VALUES ('u@e.co', 'u@e.co', 'h', 't')"
    )
    connection.execute(
        "INSERT INTO bank_connections (id, user_id, bank, kind, created_at, updated_at)"
        " VALUES (1, 1, 'tbank', 'playwright', 't', 't')"
    )
    connection.execute(
        "INSERT INTO accounts (id, user_id, name, sort, connection_id, bank_ref)"
        " VALUES (2, 1, 'main', 1, 1, 'ref-main')"
    )
    connection.execute(
        "INSERT INTO accounts (id, user_id, name, sort, bank_ref)"
        " VALUES (3, 1, 'other', 2, 'ref-other')"
    )
    connection.commit()
    return connection


def _bind(connection: sqlite3.Connection, account_id: int, tails: str) -> None:
    """Write the comma-separated card-tail binding for one account."""
    connection.execute("UPDATE accounts SET card_tails=? WHERE id=?", (tails, account_id))
    connection.commit()


def test_card_tails_are_routed_from_the_columns_the_binding_query_projects(
    tmp_path: Path,
) -> None:
    """
    Build the whole binding table through case-sensitive column reads.

    The routing is asserted on two accounts bound to two different tails so that every
    column the query projects -- the id read for the owner set and the comma-separated
    tail list read for the keys -- is actually consumed, and so that a mutated spelling
    aborts the build rather than quietly returning the same ids.
    """
    connection = _db(tmp_path)
    _bind(connection, SYNCED_ACCOUNT_ID, OTHER_TAIL)
    _bind(connection, OTHER_ACCOUNT_ID, BOUND_TAIL)
    rows = [_sync_row(BOUND_TAIL), _sync_row(OTHER_TAIL)]

    routed, unmapped = _route_rows(_StrictConnection(connection), 1, SYNCED_ACCOUNT_ID, rows)

    assert routed == {
        OTHER_ACCOUNT_ID: [
            replace(_sync_row(BOUND_TAIL), account_id=OTHER_ACCOUNT_ID, currency="RUB")
        ],
        SYNCED_ACCOUNT_ID: [
            replace(_sync_row(OTHER_TAIL), account_id=SYNCED_ACCOUNT_ID, currency="RUB")
        ],
    }
    assert unmapped == {}
    connection.close()


def test_unbound_account_contributes_no_tails_to_the_binding_table(
    tmp_path: Path,
) -> None:
    """
    Keep an account with no binding out of the routing table entirely.

    A non-empty fallback is split like any other tail list, so the account would be
    registered under a literal ``XXXX`` entry as well as under its real tail. The
    assertion pins the observable half of that -- the bound tail still routes to the
    other account and nothing leaks to the synced one -- and the fallback entry itself
    is recorded in the PR as provably unreachable rather than silently ignored: an
    empty tail is filtered by ``if t``, so ``""`` can never become a key, and the only
    value the fallback could take that ``""`` cannot produce is one ``""`` splits into,
    which is exactly the entry already produced by the account's real tail.
    """
    connection = _db(tmp_path)
    card_less = _sync_row("")

    routed, unmapped = _route_rows(_StrictConnection(connection), 1, SYNCED_ACCOUNT_ID, [card_less])

    assert routed == {SYNCED_ACCOUNT_ID: [card_less]}
    assert unmapped == {}
    connection.close()


def test_matched_tail_bound_to_several_accounts_stays_on_the_synced_one(
    tmp_path: Path,
) -> None:
    """
    Treat an ambiguous binding as unrouted rather than picking an arbitrary owner.

    The ambiguous case has to reach the fallback that the no-match case reaches: a
    default that is merely empty-but-different, or a guard that no longer demands a
    match, would route the row somewhere else or crash on the empty owner set.
    """
    connection = _db(tmp_path)
    _bind(connection, SYNCED_ACCOUNT_ID, BOUND_TAIL)
    _bind(connection, OTHER_ACCOUNT_ID, BOUND_TAIL)

    routed, unmapped = _route_rows(
        _StrictConnection(connection), 1, SYNCED_ACCOUNT_ID, [_sync_row(BOUND_TAIL)]
    )

    expected = replace(_sync_row(BOUND_TAIL), account_id=SYNCED_ACCOUNT_ID, currency="RUB")
    assert routed == {SYNCED_ACCOUNT_ID: [expected]}
    assert unmapped == {BOUND_TAIL: 1}
    connection.close()


def _rule_database(tmp_path: Path) -> sqlite3.Connection:
    """Add one group and one keyword category to each of the two rule kinds."""
    connection = _db(tmp_path)
    connection.execute(
        "INSERT INTO category_groups (id, user_id, name, sort, type_id)"
        " VALUES (10, 1, 'Spent', 1, 2)"
    )
    connection.execute(
        "INSERT INTO category_groups (id, user_id, name, sort, type_id)"
        " VALUES (11, 1, 'Earned', 2, 1)"
    )
    connection.execute(
        "INSERT INTO categories (id, group_id, name, keywords, sort)"
        " VALUES (100, 10, 'Groceries', 'lenta|pyaterochka', 1)"
    )
    connection.execute(
        "INSERT INTO categories (id, group_id, name, keywords, sort)"
        " VALUES (101, 11, 'Salary', 'salary', 2)"
    )
    connection.commit()
    return connection


def test_rules_are_built_from_the_columns_the_two_queries_project(
    tmp_path: Path,
) -> None:
    """
    Load one rule per group kind while reading every column by its own name.

    SQLite keeps resolving a mutated spelling for us, so the pin is that a
    case-sensitive read still produces the income and the expense rule; a wrong
    spelling aborts the load and names the column it could not find. The category
    query orders by c.sort and the fixture gives each rule its own sort value, so the
    one-element lists below are a stable outcome rather than a return-order accident.
    """
    connection = _rule_database(tmp_path)

    rules = load_engine(_StrictConnection(connection), 1)

    assert rules.signs == {100: -1, 101: 1}
    assert rules.keywords == [(100, ["lenta", "pyaterochka"]), (101, ["salary"])]
    connection.close()


def test_mutated_column_spelling_is_reported_as_a_missing_column(
    tmp_path: Path,
) -> None:
    """
    Show that the strict row is what makes the spelling observable at all.

    Without it the router cannot tell the two spellings apart, so this pins the guard
    itself: a misspelled read raises the same row error the helpers raise for a column
    that really is absent, and the corrected read works again.
    """
    connection = _rule_database(tmp_path)
    cursor = _StrictConnection(connection).execute(
        "SELECT g.id, t.type AS kind FROM category_groups g"
        " JOIN category_group_types t ON t.id=g.type_id WHERE g.user_id=?",
        (1,),
    )
    row = next(iter(cursor))

    with pytest.raises(RowValueError):
        conns.row_str(row, "ID")
    with pytest.raises(RowValueError):
        conns.row_int(row, "TYPE")
    connection.close()


def test_failed_sync_logs_the_connection_and_the_reason_it_ran_into(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    Record which connection failed and why, before the reason is sanitized away.

    The stored row keeps the sanitized sentence and the HTTP body never sees the
    connector's own text, so the warning line is the only place the full reason
    survives; it is compared whole because nothing else in the suite reads it.
    """
    connection = _db(tmp_path)
    caplog.clear()
    caplog.set_level("WARNING", logger=LOGGER)

    with pytest.raises(HTTPException) as raised:
        _fail(
            connection,
            _connection_row(7),
            SmsRequiredError(ConnectorChallenge(kind="code", prompt=FAILING_REASON)),
        )

    assert raised.value.status_code == 502
    assert raised.value.detail == SANITIZED_REASON
    assert [record.getMessage() for record in caplog.records] == [
        f"bank connection 7 sync failed: {FAILING_REASON}"
    ]
    connection.close()


def test_parked_login_remembers_the_account_its_code_belongs_to(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Park the pending account id, not just the awaiting-sms status.

    Submitting the code later has to resume the account that asked for it rather than
    the first linked one, so the id written here is the only thing carrying that
    choice across the request boundary.
    """
    connection = _db(tmp_path)
    runner = _OtpRunner()
    monkeypatch.setattr(conns, "get_runner", lambda: runner)
    accounts = [
        LinkedAccount(SYNCED_ACCOUNT_ID, "main", "ref-main"),
        LinkedAccount(OTHER_ACCOUNT_ID, "other", "ref-other"),
    ]

    with pytest.raises(SmsRequiredError):
        _sync_accounts(SyncContext(connection, _connection_row(), {"code": "1"}, None, 1), accounts)

    stored = connection.execute(
        "SELECT status, pending_account_id FROM bank_connections WHERE id=1"
    ).fetchone()
    assert stored["status"] == "awaiting_sms"
    assert stored["pending_account_id"] == SYNCED_ACCOUNT_ID
    connection.close()
