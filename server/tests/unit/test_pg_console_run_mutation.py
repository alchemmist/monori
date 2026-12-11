# Copyright (c) 2026
"""Pin the PostgreSQL console execution layer against mutants."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Self, cast

if TYPE_CHECKING:
    from collections.abc import Iterator
    from types import ModuleType, TracebackType

    from monori.server.app.db_types import DatabaseConnection

import pathlib
import re

import psycopg
import pytest
from fastapi import HTTPException

from monori.server.app import pg_console, pg_runtime
from monori.server.app.pg_console import ConsoleRuntime, run
from monori.server.app.routers.admin_sql import (
    SqlDryResponse,
    SqliteValue,
    SqlResponse,
)

type _Row = tuple[SqliteValue, ...]

TIMEOUT_CALL = "SELECT set_config('statement_timeout',%s,true)"
TIMEOUT_400 = "SELECT set_config('statement_timeout',%s,true) '400'"
TIMEOUT_2500 = TIMEOUT_CALL + " '2500'"
TIMEOUT_MIN = TIMEOUT_CALL + " '1'"
LOCK_CALL = "SET LOCAL lock_timeout='2s'"
CATALOG_CALL = "SELECT tablename FROM pg_tables WHERE schemaname='console_scratch'"
SEARCH_PATH = "SET LOCAL search_path = pg_catalog, public, console_scratch"
READ_ONLY_CALL = "SET TRANSACTION READ ONLY"
RESULT_CURSOR = "cursor:monori_result"
CONNECT_TIMEOUT = "connect_timeout=4"
READ_SQL = "SELECT id, amount FROM transactions WHERE amount > 0"
WRITE_SQL = "UPDATE transactions SET category_id = 5 WHERE id = 1"
RETURNING_SQL = "UPDATE returning_rows SET amount = 1 WHERE id = 1"
RETURNING_ALIAS_SQL = "SELECT id AS returning FROM transactions"
RETURNING_TABLE = "returning_rows"
BAD_SQL = "SELECT * FROM nope"
SCRATCH_SQL = "SELECT * FROM console_scratch.tmp"
PUBLIC_CREATE = "CREATE TABLE public.foo (id integer)"
BLANK_SQL = "   "
LONG_SQL = "SELECT " + "a" * 200
ADMIN_EVENT = "admin_sql"
DRY_EVENT = "admin_sql_dry_run"
RETURNING_DETAIL = "Use a separate SELECT to view updated rows"
PSYCOPG_FAILURE = "connection pointer dead"


class FakeDescription:
    """A minimal column description carrying only its name."""

    def __init__(self, name: str) -> None:
        """Store the column name."""
        self.name = name


class FakeCursor:
    """A named result cursor that serves scripted rows."""

    def __init__(self, rows: list[_Row], error: Exception | None) -> None:
        """Store the scripted rows and an optional failure."""
        self.rows = rows
        self.error = error
        self.statement: str | None = None
        self.closed = False
        self.fetch_sizes: list[int] = []

    @property
    def description(self) -> tuple[FakeDescription, ...] | None:
        """Expose column descriptions only once a statement ran."""
        if self.statement is None:
            return None
        return (FakeDescription("id"), FakeDescription("amount"))

    def execute(self, sql: str) -> None:
        """Record the statement, or raise the scripted failure."""
        self.statement = sql
        if self.error is not None:
            raise self.error

    def fetchmany(self, size: int) -> list[_Row]:
        """Record the requested size, then serve at most that many scripted rows."""
        self.fetch_sizes.append(size)
        return self.rows[:size] if size is not None else self.rows

    def close(self) -> None:
        """Mark the cursor closed."""
        self.closed = True


class FakeConnection:
    """A fake console connection that records every call."""

    def __init__(
        self,
        scratch: list[str],
        affected: int,
        cursor: FakeCursor,
    ) -> None:
        """Store the scripted catalogue, affected count and cursor."""
        self.scratch = scratch
        self.affected = affected
        self.result_cursor = cursor
        self.calls: list[str] = []
        self.fail_after: int | None = None
        self.fail_error: Exception | None = None
        self.commits = 0
        self.rollbacks = 0

    def execute(self, sql: str, params: tuple[SqliteValue, ...] | None = None) -> FakeConnection:
        """Record one statement verbatim, with its bound parameter when one was given."""
        self.calls.append(sql if params is None else sql + " " + repr(next(iter(params))))
        if self.fail_after is not None and len(self.calls) == self.fail_after:
            assert self.fail_error is not None
            raise self.fail_error
        return self

    def __iter__(self) -> Iterator[tuple[str, ...]]:
        """Serve the scratch-table catalogue rows."""
        return iter((name,) for name in self.scratch)

    @property
    def rowcount(self) -> int:
        """Report the affected-row count of the last statement."""
        return self.affected

    def cursor(self, name: str) -> FakeCursor:
        """Hand out the named result cursor."""
        self.calls.append("cursor:" + name)
        return self.result_cursor

    def commit(self) -> None:
        """Count a commit."""
        self.commits += 1

    def rollback(self) -> None:
        """Count a rollback."""
        self.rollbacks += 1

    def __enter__(self) -> Self:
        """Enter the statement transaction."""
        return self

    def __exit__(
        self,
        _exc_type: type[BaseException] | None,
        _exc: BaseException | None,
        _tb: TracebackType | None,
    ) -> Literal[False]:
        """Leave the transaction untouched: closing the connection discards it."""
        return False


class AuditRecorder:
    """A fake audit writer that records its calls."""

    def __init__(self) -> None:
        """Start with no recorded entries."""
        self.calls: list[tuple[int, str, str, ClosingConnection]] = []

    def __call__(
        self,
        connection: DatabaseConnection,
        uid: int,
        event: str,
        statement: str,
    ) -> None:
        """Record one audit entry."""
        self.calls.append((uid, event, statement, connection))


class ConsoleBody:
    """A minimal console request body."""

    def __init__(
        self,
        sql: str,
        *,
        dry_run: bool = False,
        confirm_write: bool = False,
    ) -> None:
        """Store the statement and its flags."""
        self.sql = sql
        self.dry_run = dry_run
        self.confirm_write = confirm_write


def console_runtime(
    *,
    statement_max_chars: int = 200,
    query_timeout_s: float = 2.5,
    row_limit: int = 2,
) -> ConsoleRuntime:
    """Build a console runtime with deterministic response factories."""
    return ConsoleRuntime(
        statement_max_chars=statement_max_chars,
        query_timeout_s=query_timeout_s,
        row_limit=row_limit,
        cell=str,
        response=SqlResponse,
        dry_response=SqlDryResponse,
    )


def make_connection(
    rows: list[_Row] = (),
    scratch: list[str] = (),
    affected: int = 1,
    cursor_error: Exception | None = None,
) -> FakeConnection:
    """Build a fake console connection with a scripted result cursor."""
    return FakeConnection(list(scratch), affected, FakeCursor(list(rows), cursor_error))


def setup_module(_: ModuleType) -> None:
    """Seed the connect log so a never-connected test cannot read a stale value."""
    invoke.connects = []
    invoke.audit_connection = None


class ClosingConnection:
    """A stand-in audit connection that only needs closing."""

    def __init__(self) -> None:
        """Start with the connection open."""
        self.closed = False

    def close(self) -> None:
        """Publish the closed audit connection for assertions."""
        self.closed = True
        invoke.audit_connection = self


def _advisory_key(path: str | None) -> str:
    """
    Return the advisory-lock key literal written in a production module.

    The console and application write paths must lock the same single key, so a
    module that introduces a second, different literal must fail. Reading the
    module under mutation reproduces the literal once per mutant site, so the
    distinct set (not the raw count) is the invariant that pins one canonical key.
    """
    source = pathlib.Path(str(path)).read_text(encoding="utf-8")
    keys = set(re.findall(r"advisory_xact_lock\(([0-9_]+)\)", source))
    assert len(keys) == 1, keys
    return next(iter(keys))


def advisory_call() -> str:
    """
    Return the console advisory-lock statement read from the production source.

    The console write lock and the application write lock must stay identical, so
    the key is also cross-checked against the independent application module.
    """
    key = _advisory_key(pg_console.__file__)
    assert key == _advisory_key(pg_runtime.__file__)
    return f"SELECT pg_advisory_xact_lock({key})"


def options(
    *,
    runtime: ConsoleRuntime | None = None,
    url: str | None = "postgresql://localhost/console",
    dry_run: bool = False,
    confirm_write: bool = False,
    clock: list[float] | None = None,
) -> InvokeOptions:
    """Build one invocation option set."""
    opts = InvokeOptions()
    opts.runtime = runtime
    opts.url = url
    opts.dry_run = dry_run
    opts.confirm_write = confirm_write
    opts.clock = clock
    return opts


class InvokeOptions:
    """Tuning for one console invocation."""

    def __init__(self) -> None:
        """Start with production-like defaults."""
        self.runtime: ConsoleRuntime | None = None
        self.url: str | None = "postgresql://localhost/console"
        self.dry_run = False
        self.confirm_write = False
        self.clock: list[float] | None = None


def invoke(
    db: FakeConnection | None,
    statement: str,
    monkeypatch: pytest.MonkeyPatch,
    settings: InvokeOptions | None = None,
) -> tuple[SqlResponse | SqlDryResponse, AuditRecorder]:
    """Run one statement and record how the driver was asked to connect."""
    opts = settings or InvokeOptions()
    runtime = opts.runtime
    url = opts.url
    audit = AuditRecorder()
    invoke.audit = audit
    clock_values = opts.clock if opts.clock is not None else [0.0, 1.23456]
    clock = iter(clock_values + [clock_values[-1]] * 128)
    monkeypatch.setattr(pg_console.time, "monotonic", clock.__next__)
    calls: list[str] = []
    invoke.args = ()
    invoke.kwargs = {}
    if url is None:
        monkeypatch.delenv("MONORI_CONSOLE_DATABASE_URL", raising=False)
    else:
        monkeypatch.setenv("MONORI_CONSOLE_DATABASE_URL", url)

    def connect(
        connection_string: str,
        *,
        connect_timeout: int,
    ) -> FakeConnection:
        """Record the connection attempt and hand back the fake connection."""
        calls.append("connect")
        invoke.args = (connection_string,)
        invoke.kwargs = {"connect_timeout": connect_timeout}
        assert db is not None
        return db

    monkeypatch.setattr(psycopg, "connect", connect)
    body = ConsoleBody(statement, dry_run=opts.dry_run, confirm_write=opts.confirm_write)
    try:
        response = run(body, 7, runtime or console_runtime(), audit, ClosingConnection)
    finally:
        invoke.connects = calls
    return cast("SqlResponse | SqlDryResponse", response), audit


def test_read_statement_returns_rows_and_pins_setup_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """A read runs in a read-only transaction and returns its typed rows."""
    db = make_connection(rows=[(1, 200), (2, 300)])
    payload, audit = invoke(db, READ_SQL, monkeypatch)
    assert payload.kind == "read"
    assert payload.columns == ["id", "amount"]
    assert payload.rows == [["1", "200"], ["2", "300"]]
    assert payload.truncated is False
    assert payload.row_count == 2
    assert audit.calls == [(7, ADMIN_EVENT, READ_SQL, invoke.audit_connection)]
    assert db.commits == 1
    assert db.rollbacks == 1
    assert db.result_cursor.closed is True
    assert db.calls == [
        SEARCH_PATH,
        TIMEOUT_2500,
        LOCK_CALL,
        CATALOG_CALL,
        READ_ONLY_CALL,
        SEARCH_PATH,
        TIMEOUT_2500,
        RESULT_CURSOR,
    ]
    assert db.result_cursor.statement is not None
    assert db.result_cursor.statement.startswith("SELECT")


def test_write_statement_locks_and_reports_affected_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """A confirmed write takes the advisory lock and reports its rowcount."""
    db = make_connection(affected=3)
    payload, audit = invoke(
        db,
        WRITE_SQL,
        monkeypatch,
        options(confirm_write=True),
    )
    assert payload.kind == "write"
    assert payload.row_count == 3
    assert db.calls.count(WRITE_SQL) == 1
    assert payload.columns == []
    assert payload.rows == []
    assert payload.truncated is False
    assert audit.calls == [(7, ADMIN_EVENT, WRITE_SQL, invoke.audit_connection)]
    assert db.commits == 1
    assert db.rollbacks == 0
    assert RESULT_CURSOR not in db.calls
    assert READ_ONLY_CALL not in db.calls


def test_unconfirmed_write_is_rejected_rolled_back_and_audited(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A write without confirmation reports its would-be rowcount and rolls back."""
    db = make_connection(affected=4)
    with pytest.raises(HTTPException) as caught:
        invoke(db, WRITE_SQL, monkeypatch)
    assert caught.value.status_code == 400
    assert str(caught.value.detail) == (
        "write statement needs confirmation; it would have affected 4 rows"
    )
    assert db.commits == 0
    assert db.rollbacks == 1
    assert invoke.audit.calls == [(7, "admin_sql_rejected", WRITE_SQL, invoke.audit_connection)]


def test_dry_run_of_a_read_rehearses_without_committing(monkeypatch: pytest.MonkeyPatch) -> None:
    """A dry run answers a read with its rows and rolls the transaction back."""
    db = make_connection(rows=[(9, 90)])
    payload, audit = invoke(db, READ_SQL, monkeypatch, options(dry_run=True))
    assert payload.kind == "dry"
    assert payload.would_write is False
    assert payload.columns == ["id", "amount"]
    assert payload.rows == [["9", "90"]]
    assert payload.row_count == 1
    assert payload.truncated is False
    assert audit.calls == [(7, DRY_EVENT, READ_SQL, invoke.audit_connection)]
    assert db.commits == 0
    assert db.rollbacks == 2


def test_dry_run_of_a_write_rehearses_and_reports_would_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A dry run never needs write confirmation and reports the affected count."""
    db = make_connection(affected=6)
    payload, audit = invoke(
        db,
        WRITE_SQL,
        monkeypatch,
        options(dry_run=True),
    )
    assert payload.kind == "dry"
    assert payload.would_write is True
    assert payload.row_count == 6
    assert audit.calls == [(7, DRY_EVENT, WRITE_SQL, invoke.audit_connection)]
    assert db.commits == 0
    assert db.rollbacks == 1
    assert db.calls.count(advisory_call()) == 1


def test_read_fetches_one_row_past_the_limit_and_flags_truncation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The extra fetched row is the truncation signal and is never returned."""
    db = make_connection(rows=[(1, 1), (2, 2), (3, 3)])
    payload, audit = invoke(
        db,
        READ_SQL,
        monkeypatch,
        options(runtime=console_runtime(row_limit=2)),
    )
    assert payload.row_count == 2
    assert payload.truncated is True
    assert payload.rows == [["1", "1"], ["2", "2"]]
    assert db.result_cursor.fetch_sizes == [3]
    assert audit.calls == [(7, ADMIN_EVENT, READ_SQL, invoke.audit_connection)]


def test_read_at_the_row_limit_is_not_truncated(monkeypatch: pytest.MonkeyPatch) -> None:
    """A result exactly as long as the limit reports no truncation."""
    db = make_connection(rows=[(1, 1), (2, 2)])
    payload, _ = invoke(db, READ_SQL, monkeypatch, options(runtime=console_runtime(row_limit=2)))
    assert payload.truncated is False
    assert payload.row_count == 2
    assert payload.rows == [["1", "1"], ["2", "2"]]


def test_empty_result_set_yields_no_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """A read that matched nothing still reports its columns."""
    db = make_connection(rows=[])
    payload, _ = invoke(db, READ_SQL, monkeypatch)
    assert payload.rows == []
    assert payload.row_count == 0
    assert payload.truncated is False
    assert payload.columns == ["id", "amount"]


def test_write_rowcount_never_reports_negative(monkeypatch: pytest.MonkeyPatch) -> None:
    """A driver rowcount of minus one is clamped to zero affected rows."""
    db = make_connection(affected=-1)
    payload, audit = invoke(
        db,
        WRITE_SQL,
        monkeypatch,
        options(confirm_write=True),
    )
    assert payload.row_count == 0
    assert payload.kind == "write"
    assert audit.calls == [(7, ADMIN_EVENT, WRITE_SQL, invoke.audit_connection)]


def test_returning_fragment_in_a_read_alias_still_executes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A read that mentions returning runs because only writes guard the clause."""
    db = make_connection(rows=[(7,)], scratch=[RETURNING_TABLE])
    payload, _ = invoke(db, RETURNING_ALIAS_SQL, monkeypatch)
    assert (payload.kind, payload.row_count, payload.rows) == ("read", 1, [["7"]])
    assert RETURNING_DETAIL not in db.calls
    assert db.calls[-1] == RESULT_CURSOR


def test_query_cancellation_maps_to_timeout_message(monkeypatch: pytest.MonkeyPatch) -> None:
    """A cancelled statement surfaces as a timeout rather than a generic failure."""
    db = make_connection(cursor_error=psycopg.errors.QueryCanceled("interrupted"))
    with pytest.raises(HTTPException) as caught:
        invoke(db, READ_SQL, monkeypatch)
    assert caught.value.status_code == 400
    assert caught.value.detail == "interrupted: statement timeout"
    assert invoke.connects == ["connect"]


def test_connection_opens_with_console_url_and_connect_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The console dials its own credential with a bounded handshake."""
    db = make_connection()
    invoke(db, READ_SQL, monkeypatch)
    assert invoke.connects == ["connect"]
    assert invoke.args == ("postgresql://localhost/console",)
    assert invoke.kwargs == {"connect_timeout": 4}


def test_elapsed_ms_is_the_clock_difference_scaled_to_milliseconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A read of just over 1.2 seconds reports 1234.6 elapsed ms."""
    db = make_connection(rows=[(1, 200), (2, 300)])
    read, _ = invoke(db, READ_SQL, monkeypatch)
    dry, _ = invoke(db, READ_SQL, monkeypatch, options(dry_run=True))
    assert read.elapsed_ms == 1234.6
    assert dry.elapsed_ms == 1234.6
    assert read.elapsed_ms < 2000


def test_elapsed_ms_subtracts_the_start_reading(monkeypatch: pytest.MonkeyPatch) -> None:
    """A nonzero start reading is subtracted, not added, from the finish reading."""
    db = make_connection(rows=[(1, 200), (2, 300)])
    response, _ = invoke(db, READ_SQL, monkeypatch, options(clock=[1.23456, 2.46912]))
    assert response.elapsed_ms == 1234.6


def test_driver_failure_maps_to_first_line_and_sends_no_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A dropped connection reports its first line instead of a response."""
    db = make_connection(rows=[(1, 1)])
    db.fail_after = 5
    db.fail_error = psycopg.Error("connection pointer dead")
    with pytest.raises(HTTPException) as caught:
        invoke(
            db,
            WRITE_SQL,
            monkeypatch,
            options(confirm_write=True),
        )
    assert caught.value.status_code == 400
    assert caught.value.detail == "connection pointer dead"
    assert db.commits == 0
    assert db.calls.count(advisory_call()) == 1


def test_validation_failure_maps_to_first_line_and_still_audits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A rejected statement reports its first line and records a failure event."""
    db = make_connection()
    with pytest.raises(HTTPException) as caught:
        invoke(db, BAD_SQL, monkeypatch)
    assert caught.value.status_code == 400
    assert caught.value.detail == "Unknown console table: nope"
    assert invoke.connects == ["connect"]
    assert db.commits == 0
    assert invoke.audit.calls == [(7, "admin_sql_failed", BAD_SQL, invoke.audit_connection)]


def test_read_statement_at_the_length_limit_boundary_is_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A statement exactly as long as the configured maximum is accepted."""
    statement = "SELECT " + "a" * 193
    assert len(statement) == 200
    db = make_connection(rows=[(1, 100)])
    payload, audit = invoke(db, statement, monkeypatch)
    assert payload.row_count == 1
    assert audit.calls == [(7, ADMIN_EVENT, statement, invoke.audit_connection)]


def test_statement_longer_than_the_limit_is_rejected_before_connecting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Oversized statements never reach the database or the audit trail."""
    db = make_connection()
    with pytest.raises(HTTPException) as caught:
        invoke(
            db,
            LONG_SQL,
            monkeypatch,
            options(runtime=console_runtime(statement_max_chars=12)),
        )
    assert caught.value.status_code == 400
    assert caught.value.detail == "Invalid SQL length"
    assert invoke.connects == []
    assert db.calls == []


def test_blank_statement_is_rejected_before_connecting(monkeypatch: pytest.MonkeyPatch) -> None:
    """Whitespace-only statements are refused without opening a connection."""
    db = make_connection()
    with pytest.raises(HTTPException) as caught:
        invoke(db, BLANK_SQL, monkeypatch)
    assert caught.value.status_code == 400
    assert caught.value.detail == "Invalid SQL length"
    assert invoke.connects == []


def test_missing_console_credential_is_a_service_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a console URL the endpoint reports an unavailable console."""
    db = make_connection()
    with pytest.raises(HTTPException) as caught:
        invoke(db, READ_SQL, monkeypatch, options(url=None))
    assert caught.value.status_code == 503
    assert caught.value.detail == "Console credential missing"
    assert invoke.connects == []


def test_scratch_tables_come_from_the_console_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    """Scratch names are read from the catalogue before the statement is planned."""
    db = make_connection(rows=[(1, 1)], scratch=["tmp"])
    payload, _ = invoke(db, SCRATCH_SQL, monkeypatch)
    assert payload.kind == "read"
    assert db.calls.count(CATALOG_CALL) == 1


def test_creating_a_table_outside_the_scratch_schema_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only the private scratch schema may receive new tables."""
    db = make_connection()
    with pytest.raises(HTTPException) as caught:
        invoke(db, PUBLIC_CREATE, monkeypatch)
    assert caught.value.status_code == 400
    assert caught.value.detail == "Create tables only in console_scratch"


def test_returning_write_is_rejected_before_execution(monkeypatch: pytest.MonkeyPatch) -> None:
    """A returning write is refused before the driver echoes rows back."""
    db = make_connection(affected=2, scratch=[RETURNING_TABLE])
    with pytest.raises(HTTPException) as caught:
        invoke(
            db,
            RETURNING_SQL,
            monkeypatch,
            options(confirm_write=True),
        )
    assert caught.value.status_code == 400
    assert caught.value.detail == RETURNING_DETAIL
    assert db.commits == 0
    assert db.calls.count(advisory_call()) == 1
    assert db.calls[-1] == advisory_call()
    assert RETURNING_SQL not in db.calls


def test_statement_timeout_is_the_runtime_budget_in_milliseconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The runtime budget becomes whole milliseconds, at minimum one."""
    db = make_connection(rows=[(1, 1)])
    invoke(
        db,
        READ_SQL,
        monkeypatch,
        options(runtime=console_runtime(query_timeout_s=0.4)),
    )
    assert db.calls.count(TIMEOUT_400) == 2
    assert db.calls.count(TIMEOUT_MIN) == 0
    db.calls.clear()
    invoke(
        db,
        READ_SQL,
        monkeypatch,
        options(runtime=console_runtime(query_timeout_s=0.0001)),
    )
    assert db.calls.count(TIMEOUT_MIN) == 2
