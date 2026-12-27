# Copyright (c) 2026
"""Import into a temporary ledger and measure duplicate and uncategorized rows."""

import pathlib
import sqlite3
from dataclasses import dataclass

from monori.server.app.db import connect
from monori.server.app.workbook.apply import apply_workbook
from monori.server.app.workbook.models import ParsedWorkbook, WorkbookApplyResult
from monori.server.app.workbook.parser import (
    account_slot,
    parse_workbook,
)


@dataclass(frozen=True, slots=True)
class DuplicateRow:
    """Detected duplicate workbook row used in import idempotence checks."""

    accounts: str
    date: str
    amount: int
    description: str
    count: int


@dataclass(frozen=True, slots=True)
class LedgerSnapshot:
    """In-memory snapshot of workbook-derived ledger data."""

    categories: dict[int, tuple[str, str]]
    transactions: dict[tuple[str, int, int], int]
    budgets: dict[tuple[str, int, int], int]
    uncategorized: int


def import_into_db(
    path: str, db_path: str
) -> tuple[sqlite3.Connection, int, ParsedWorkbook, WorkbookApplyResult]:
    """Parse workbook, map slots to matching accounts, and apply into DB."""
    parsed = parse_workbook(pathlib.Path(path).read_bytes())
    c = connect(db_path)
    c.execute(
        "INSERT INTO users (email, email_canonical, password_hash, created_at)"
        " VALUES ('parity@local', 'parity@local', 'x', '2020-01-01')"
    )
    uid = c.execute("SELECT id FROM users").fetchone()["id"]
    mapping: dict[str, int] = {}
    for row in parsed.transactions:
        key = account_slot(row)
        if key in mapping:
            continue
        currency = key.split(":", 1)[0]
        cur = c.execute(
            "INSERT INTO accounts (user_id, name, currency) VALUES (?, ?, ?)",
            (uid, key, currency),
        )
        lastrowid = cur.lastrowid
        if lastrowid is None:
            message = "inserted account did not return a row id"
            raise RuntimeError(message)
        mapping[key] = lastrowid
    result = apply_workbook(c, uid, parsed, mapping, "overwrite")
    c.commit()
    return c, uid, parsed, result


def snapshot(c: sqlite3.Connection, uid: int) -> LedgerSnapshot:
    """Read the category kinds and totals used for parity checks."""
    cats = {
        r["id"]: (r["name"], r["kind"])
        for r in c.execute(
            "SELECT c.id, c.name, t.type AS kind FROM categories c"
            " JOIN category_groups g ON g.id=c.group_id"
            " JOIN category_group_types t ON t.id=g.type_id WHERE g.user_id=?",
            (uid,),
        )
    }
    tx: dict[tuple[str, int, int], int] = {}
    uncategorized = 0
    for r in c.execute(
        "SELECT t.date, t.amount, t.category_id FROM transactions t"
        " JOIN accounts a ON a.id = t.account_id WHERE a.user_id=? AND t.transfer_id IS NULL",
        (uid,),
    ):
        if r["category_id"] is None:
            uncategorized += 1
            continue
        name = cats[r["category_id"]][0]
        key = (name, int(r["date"][:4]), int(r["date"][5:7]))
        tx[key] = tx.get(key, 0) + r["amount"]
    budgets: dict[tuple[str, int, int], int] = {}
    for r in c.execute(
        "SELECT b.year, b.month, b.amount, c.name FROM budgets b"
        " JOIN categories c ON c.id = b.category_id"
        " JOIN category_groups g ON g.id = c.group_id WHERE g.user_id=?",
        (uid,),
    ):
        budgets[(r["name"], r["year"], r["month"])] = r["amount"]
    return LedgerSnapshot(cats, tx, budgets, uncategorized)


def duplicates(c: sqlite3.Connection, uid: int) -> tuple[list[DuplicateRow], list[DuplicateRow]]:
    """
    Find duplicate ledger rows.

    Rows a human would read as the same entry twice — on one account, or the
    same day/amount/description spread over several accounts, which is how a
    feed delivered through two doors looks once routing has split the copies.
    """
    on_one: list[DuplicateRow] = [
        DuplicateRow(
            str(r["name"]),
            str(r["date"]),
            int(r["amount"]),
            str(r["description"]),
            int(r["n"]),
        )
        for r in c.execute(
            "SELECT a.name, t.date, t.amount, t.description, COUNT(*) n"
            " FROM transactions t JOIN accounts a ON a.id = t.account_id"
            " WHERE a.user_id=? GROUP BY t.account_id, t.date, t.amount, t.description"
            " HAVING n > 1 ORDER BY n DESC, t.date",
            (uid,),
        )
    ]
    across: list[DuplicateRow] = [
        DuplicateRow(
            str(r["names"]),
            str(r["day"]),
            int(r["amount"]),
            str(r["description"]),
            int(r["n"]),
        )
        for r in c.execute(
            "SELECT group_concat(DISTINCT a.name) names, substr(t.date, 1, 10) day,"
            " t.amount, t.description, COUNT(*) n"
            " FROM transactions t JOIN accounts a ON a.id = t.account_id"
            " WHERE a.user_id=? AND t.amount != 0"
            " GROUP BY day, t.amount, t.description"
            " HAVING n > 1 AND COUNT(DISTINCT t.account_id) > 1"
            " ORDER BY n DESC, day",
            (uid,),
        )
    ]
    return on_one, across
