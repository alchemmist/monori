# Copyright (c) 2026
"""
Admin SQL console (issue #168): run one statement against the live database.

This is deliberately unrestricted full data access — the same scope the rest of
the admin API already has (#128), for an instance owner who would otherwise SSH
in and open the file with the sqlite3 CLI. What the endpoint does add over that
CLI is safety rails: one statement at a time, everything inside an explicit
transaction, writes refused unless the caller confirmed them, reads capped, a
wall-clock ceiling on runaway queries, and an audit row per attempt.
"""

import contextlib
import os
import sqlite3
import time
from datetime import UTC, datetime
from typing import Annotated, Never

from fastapi import APIRouter, Depends, HTTPException
from pydantic import ConfigDict, Field
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.server.app.admin import admin_user
from monori.server.app.auth import AuthenticatedUser
from monori.server.app.db import DatabaseConnection
from monori.server.app.deps import conn
from monori.server.app.pg_console import ConsoleRuntime
from monori.server.app.pg_console import run as run_pg_console

router = APIRouter(prefix="/api/admin", tags=["admin"])

ROW_LIMIT = 1000
STATEMENT_MAX_CHARS = 20000
AUDIT_MAX_CHARS = 4000
QUERY_TIMEOUT_S = 15.0


PROGRESS_INSTRUCTIONS = 10000
BLOB_PREVIEW = 32


CELL_MAX_CHARS = 4096

type SqliteValue = bytes | float | int | str | None
type SqlCell = float | int | str | None


def leading_keyword(sql: str) -> str:
    r"""
    Handle The first word of a statement, past any leading whitespace and comments —.

    ``UPDATE`` in ``/* fix */ -- one row\\n update users …``. Used only to name
    the statement back to the admin; classification never relies on it.

    Scanned character by character rather than with a regex on purpose: an
    alternation of whitespace and comment forms backtracks polynomially on
    adversarial input like ``/*/*/*…``, and the statement comes from a request.
    """
    i, n = 0, len(sql)
    while i < n:
        if sql[i].isspace():
            i += 1
        elif sql.startswith("--", i):
            end = sql.find("\n", i)
            if end < 0:
                return ""
            i = end + 1
        elif sql.startswith("/*", i):
            end = sql.find("*/", i + 2)
            if end < 0:
                return ""
            i = end + 2
        else:
            return sql[i:].split(None, 1)[0].upper()
    return ""


def cell(value: SqliteValue) -> SqlCell:
    """Handle cell."""
    if isinstance(value, bytes):
        head = value[:BLOB_PREVIEW].hex()
        return f"x'{head}{'…' if len(value) > BLOB_PREVIEW else ''}' ({len(value)} bytes)"
    if isinstance(value, str) and len(value) > CELL_MAX_CHARS:
        return f"{value[:CELL_MAX_CHARS]}… (+{len(value) - CELL_MAX_CHARS} chars)"
    return value


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class SqlBody:
    """Represent SqlBody."""

    sql: str
    confirm_write: bool = Field(alias="confirmWrite")
    dry_run: bool = Field(alias="dryRun")


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class SqlResponse:
    """Represent SqlResponse."""

    kind: str
    columns: list[str]
    rows: list[list[SqlCell]]
    truncated: bool
    row_count: int = Field(serialization_alias="rowCount")
    elapsed_ms: float = Field(serialization_alias="elapsedMs")


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class SqlDryResponse(SqlResponse):
    """Represent SqlDryResponse."""

    would_write: bool = Field(serialization_alias="wouldWrite")


@router.post("/sql")
def run_sql(
    body: SqlBody,
    admin: Annotated[AuthenticatedUser, Depends(admin_user)],
) -> SqlResponse | SqlDryResponse:
    """
    Execute one statement and return either its rows or its affected-row count.

    A statement is classified as a write by what it *did*, not by how it reads:
    anything that returned no result set or touched a row needs ``confirmWrite``,
    so a ``WITH … DELETE`` cannot slip through as a query. Unconfirmed writes are
    rolled back and reported, which doubles as a dry run — the response says how
    many rows the statement would have hit.

    ``dryRun`` asks for that rehearsal explicitly and for any statement: it runs
    inside the transaction, reports what it saw or would have touched, and rolls
    back unconditionally — a read is answered with its rows, a write with the
    count, and nothing is ever committed.
    """
    if os.environ.get("MONORI_DATABASE_URL"):
        return run_pg_console(
            body,
            admin.id,
            ConsoleRuntime(
                statement_max_chars=STATEMENT_MAX_CHARS,
                query_timeout_s=QUERY_TIMEOUT_S,
                row_limit=ROW_LIMIT,
                cell=cell,
                response=SqlResponse,
                dry_response=SqlDryResponse,
            ),
            audit=_audit,
            conn=conn,
        )
    uid = admin.id
    sql = body.sql.strip()
    if not sql:
        raise HTTPException(400, "empty statement")

    c = conn()
    if not isinstance(c, sqlite3.Connection):
        raise TypeError("SQLite connection required for SQL console")  # noqa: EM101, TRY003

    c.isolation_level = None
    try:
        started = time.perf_counter()
        before = c.total_changes
        cur, columns, rows = _execute_sqlite(c, uid, sql)
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)

        changed = c.total_changes - before
        is_write = not columns or changed > 0
        write_rows = max(changed, cur.rowcount, 0)

        if body.dry_run:
            c.rollback()
            _audit(c, uid, "admin_sql_dry_run", sql)
            return _dry_summary(columns, rows, write_rows, elapsed_ms, is_write=is_write)

        if is_write and not body.confirm_write:
            _reject_write(c, uid, sql, write_rows)

        if is_write:
            c.commit()
            _audit(c, uid, "admin_sql", sql)
            return SqlResponse(
                kind="write",
                columns=[],
                rows=[],
                row_count=write_rows,
                truncated=False,
                elapsed_ms=elapsed_ms,
            )

        c.rollback()
        _audit(c, uid, "admin_sql", sql)
        truncated = len(rows) > ROW_LIMIT
        return SqlResponse(
            kind="read",
            columns=columns,
            rows=rows[:ROW_LIMIT],
            row_count=min(len(rows), ROW_LIMIT),
            truncated=truncated,
            elapsed_ms=elapsed_ms,
        )
    finally:
        c.close()


def _audit(c: DatabaseConnection, uid: int, kind: str, sql: str) -> None:
    """Record a SQL-console attempt in the active database backend."""
    with contextlib.suppress(sqlite3.Error):
        c.execute(
            "INSERT INTO activity_events (user_id, kind, created_at, detail) VALUES (?, ?, ?, ?)",
            (uid, kind, datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S"), sql[:AUDIT_MAX_CHARS]),
        )
        c.commit()


def _execute_sqlite(
    c: sqlite3.Connection, uid: int, sql: str
) -> tuple[sqlite3.Cursor, list[str], list[list[SqlCell]]]:

    deadline = time.monotonic() + QUERY_TIMEOUT_S
    try:
        try:
            c.set_progress_handler(
                lambda: 1 if time.monotonic() > deadline else 0,
                PROGRESS_INSTRUCTIONS,
            )
            c.execute("BEGIN")

            cur = c.execute(sql)
            columns = [d[0] for d in cur.description] if cur.description else []
            rows = [[cell(v) for v in r] for r in cur.fetchmany(ROW_LIMIT + 1)] if columns else []
        finally:
            c.set_progress_handler(None, 0)
    except sqlite3.Error as e:
        c.rollback()
        _audit(c, uid, "admin_sql_failed", sql)
        raise HTTPException(400, str(e)) from e

    return cur, columns, rows


def _dry_summary(
    columns: list[str],
    rows: list[list[SqlCell]],
    write_rows: int,
    elapsed_ms: float,
    *,
    is_write: bool,
) -> SqlDryResponse:

    return SqlDryResponse(
        kind="dry",
        would_write=is_write,
        columns=columns,
        rows=rows[:ROW_LIMIT],
        row_count=write_rows if is_write else min(len(rows), ROW_LIMIT),
        truncated=not is_write and len(rows) > ROW_LIMIT,
        elapsed_ms=elapsed_ms,
    )


def _reject_write(c: sqlite3.Connection, uid: int, sql: str, write_rows: int) -> Never:

    c.rollback()
    _audit(c, uid, "admin_sql_rejected", sql)
    raise HTTPException(
        400,
        f"write statement ({leading_keyword(sql) or 'statement'}) needs confirmation;"
        f" it would have affected {write_rows} row{'' if write_rows == 1 else 's'}",
    )
