# Copyright (c) 2026
"""Rehearse one reporting-amount batch on an offline clone. Read-only unless explicitly applied."""

import argparse
import json
import os
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import TypedDict

import psycopg
from psycopg.conninfo import conninfo_to_dict

from monori.server.app.currencies import CURRENCIES, PIVOT_CURRENCY, normalize
from monori.server.app.db import begin_write
from monori.server.app.db_records import db_int, db_optional_int, row_int
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.pg_runtime import Connection as PostgresConnection
from monori.server.app.rates import stored_rate
from scripts.currency_valuation_preflight import (
    LEDGER_FIELDS,
    Entry,
    Rates,
    Valuation,
    checked_rate,
    valuation,
    valuation_day,
)
from scripts.legacy_currency_inventory import currency_resolution

MAX_BATCH = 500
MIN_ID = -(2**63)
MAX_ID = 2**63 - 1
BATCH = "SELECT t.id, " + LEDGER_FIELDS + " WHERE t.id BETWEEN ? AND ? ORDER BY t.id LIMIT ?"


class BatchReport(TypedDict):
    """One scanned page and its checkpoint on the frozen clone."""

    applied: bool
    scanned: int
    outcomes: dict[str, int]
    resume: str | None


def _clone(*, apply: bool) -> DatabaseConnection:
    path = os.environ.get("MONORI_CLONE_DB")
    url = os.environ.get("MONORI_CLONE_DATABASE_URL", "").strip()
    if (
        os.environ.get("MONORI_DB")
        or os.environ.get("MONORI_DATABASE_URL")
        or bool(path) == bool(url)
    ):
        msg = "Expected one dedicated clone target"
        raise ValueError(msg)
    if path:
        mode = "rw" if apply else "ro"
        uri = Path(path).resolve(strict=True).as_uri() + "?mode=" + mode
        connection = sqlite3.connect(uri, uri=True)
        connection.row_factory = sqlite3.Row
        return connection
    target = conninfo_to_dict(url)
    if not target.get("host") or not target.get("dbname"):
        msg = "Specify the clone host and database"
        raise ValueError(msg)
    return PostgresConnection(url)


def _begin(connection: DatabaseConnection, *, apply: bool) -> None:
    if isinstance(connection, sqlite3.Connection):
        connection.execute("PRAGMA foreign_keys=ON")
        if not apply:
            connection.execute("BEGIN")
    else:
        if not apply:
            connection.raw.read_only = True
            connection.raw.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        connection.execute("SET LOCAL lock_timeout='5s'")
        connection.execute("SET LOCAL search_path=pg_catalog,public,pg_temp")
    if apply:
        begin_write(connection)
    revisions = connection.execute("SELECT version_num FROM alembic_version LIMIT 2").fetchall()
    if [row[0] for row in revisions] not in (["0049"], ["0050"], ["0051"], ["0052"]):
        msg = "Expected schema 0049, 0050, 0051 or 0052"
        raise ValueError(msg)


def _price(connection: DatabaseConnection, entry: Entry) -> Valuation:
    day = valuation_day(entry)
    resolution, source = currency_resolution(entry.currency, entry.account_currency)
    if not resolution.startswith("explicit/"):
        return Valuation(
            "inferred_unconfirmed" if resolution.startswith("inferred/") else "unresolved"
        )
    rates: Rates = {PIVOT_CURRENCY: (1, 1)}
    base = normalize(entry.base_currency, "")
    if day and entry.amount and source != base:
        for code in (source, base):
            if code in CURRENCIES and code != PIVOT_CURRENCY:
                row = stored_rate(connection, code, day)
                if row is not None:
                    rates[code] = checked_rate(
                        row_int(row, "numerator"), row_int(row, "denominator")
                    )
    return valuation(entry, source, day, rates, reporting=True)


def _process(connection: DatabaseConnection, tx_id: int, entry: Entry, *, apply: bool) -> str:
    result = _price(connection, entry)
    if result.amount is None:
        return result.status if entry.base_amount is None else f"unverified/{result.status}"
    if entry.base_amount is not None:
        return "matches" if db_int(entry.base_amount) == result.amount else "mismatch"
    if not apply:
        return "would_fill"
    updated = connection.execute(
        "UPDATE transactions SET base_amount=? WHERE id=? AND base_amount IS NULL",
        (result.amount, tx_id),
    )
    if updated.rowcount != 1:
        msg = "Transaction changed during rehearsal"
        raise ValueError(msg)
    return "filled"


def _bounds(connection: DatabaseConnection, resume: str | None) -> tuple[int, int | None]:
    if resume is None:
        (row,) = connection.execute("SELECT MAX(id) FROM transactions").fetchall()
        return MIN_ID, db_optional_int(row[0])
    after, high = map(int, resume.split(":"))
    if not MIN_ID <= after < high <= MAX_ID:
        msg = "Invalid batch bounds"
        raise ValueError(msg)
    return after + 1, high


def _batch(
    connection: DatabaseConnection, resume: str | None, limit: int, *, apply: bool
) -> BatchReport:
    _begin(connection, apply=apply)
    low, high = _bounds(connection, resume)
    rows = connection.execute(BATCH, (low, high, limit + 1)).fetchall()
    outcomes: Counter[str] = Counter()
    for row in rows[:limit]:
        tx_id = db_int(row[0])
        entry = Entry._make(row[1:])
        outcomes[_process(connection, tx_id, entry, apply=apply)] += 1
    cursor = f"{rows[limit - 1][0]}:{high}" if len(rows) > limit else None
    if apply:
        connection.commit()
    return {"applied": apply, "scanned": outcomes.total(), "outcomes": outcomes, "resume": cursor}


def main() -> None:
    """Print one private checkpoint only after the entire batch succeeds."""
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False, exit_on_error=False)
    parser.add_argument("--limit", default="100", help="transactions to scan (1-500)")
    parser.add_argument("--resume", help="previous checkpoint from the same frozen clone")
    parser.add_argument(
        "--apply-to-fenced-clone",
        action="store_true",
        help="confirm a disposable clone with all other writers stopped; fill missing values",
    )
    try:
        args, unknown = parser.parse_known_args()
    except argparse.ArgumentError:
        parser.error("Invalid arguments")
    if unknown:
        parser.error("Unexpected arguments")
    apply = args.apply_to_fenced_clone
    try:
        limit = int(args.limit)
        if not 1 <= limit <= MAX_BATCH:
            parser.error("Expected --limit between 1 and 500")
        with closing(_clone(apply=apply)) as connection:
            report = _batch(connection, args.resume, limit, apply=apply)
    except (sqlite3.Error, psycopg.Error, OSError, TypeError, ValueError):
        parser.error("Cannot rehearse batch; check clone, schema, checkpoint and data")
    sys.stdout.write(json.dumps(report, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
