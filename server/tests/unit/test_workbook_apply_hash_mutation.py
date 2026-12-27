# Copyright (c) 2026
"""Workbook imports must dedupe inside an account, never across accounts."""

import sqlite3
from pathlib import Path

import monori.server.app.db as dbmod
from monori.server.app.workbook.apply import apply_workbook as _apply
from monori.server.app.workbook.models import (
    ParsedWorkbook,
    WorkbookBudget,
    WorkbookCategory,
    WorkbookGroup,
    WorkbookTransaction,
)


def _db(tmp_path: Path) -> tuple[sqlite3.Connection, int, int, int]:
    c = dbmod.connect(str(tmp_path / "t.db"))
    c.execute(
        "INSERT INTO users (email, email_canonical, password_hash, created_at)"
        " VALUES ('u@e.co', 'u@e.co', 'h', 't')",
    )
    user_row = c.execute("SELECT id FROM users").fetchone()
    assert user_row is not None
    uid = user_row[0]
    assert isinstance(uid, int)
    c.executemany(
        "INSERT INTO accounts (user_id, name, type, currency, sort)"
        " VALUES (?, ?, 'card', 'RUB', ?)",
        [(uid, "Card A", 1), (uid, "Card B", 2)],
    )
    c.commit()
    ids = [row[0] for row in c.execute("SELECT id FROM accounts ORDER BY sort")]
    return c, uid, ids[0], ids[1]


def _parsed(tx: WorkbookTransaction) -> ParsedWorkbook:
    return ParsedWorkbook(
        groups=[WorkbookGroup(name="Daily", sort=1, kind="expense")],
        categories=[WorkbookCategory("Daily", "Groceries", "expense")],
        transactions=[tx],
        budgets=[WorkbookBudget("Groceries", 2026, 1, 2000)],
        warnings=[],
        errors=[],
    )


def _tx(marker: str) -> WorkbookTransaction:
    return WorkbookTransaction(
        "2026-01-05T10:00:00",
        -12550,
        marker,
        "RUB",
        "Super",
        "5411",
        monori_category="Groceries",
    )


def test_same_transaction_on_two_accounts_is_inserted_twice(tmp_path: Path) -> None:
    c, uid, first, second = _db(tmp_path)
    tx = _tx("Lenta")
    assert _apply(c, uid, _parsed(tx), {"RUB:": first}, "overwrite").inserted == 1
    c.commit()
    # Identical content on another account is a different transaction: the
    # dedup hash is scoped by the destination account.
    assert _apply(c, uid, _parsed(tx), {"RUB:": second}, "overwrite").inserted == 1
    c.commit()
    rows = c.execute(
        "SELECT a.name, COUNT(*) AS n FROM transactions t"
        " JOIN accounts a ON a.id=t.account_id GROUP BY a.name"
    ).fetchall()
    assert {(row["name"], row["n"]) for row in rows} == {("Card A", 1), ("Card B", 1)}


def test_rerun_of_the_same_sheet_stays_deduplicated(tmp_path: Path) -> None:
    c, uid, first, _ = _db(tmp_path)
    parsed = _parsed(_tx("Lenta"))
    assert _apply(c, uid, parsed, {"RUB:": first}, "overwrite").inserted == 1
    c.commit()
    again = _apply(c, uid, _parsed(_tx("Lenta")), {"RUB:": first}, "overwrite")
    c.commit()
    assert again.inserted == 0
    assert again.skipped >= 1
    total = c.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    assert total == 1


def test_hash_covers_date_amount_and_description(tmp_path: Path) -> None:
    c, uid, first, _ = _db(tmp_path)
    assert _apply(c, uid, _parsed(_tx("Lenta")), {"RUB:": first}, "overwrite").inserted == 1
    c.commit()
    for changed in (
        WorkbookTransaction(
            "2026-01-06T10:00:00",
            -12550,
            "Lenta",
            "RUB",
            "Super",
            "5411",
            monori_category="Groceries",
        ),
        WorkbookTransaction(
            "2026-01-05T10:00:00",
            -12560,
            "Lenta",
            "RUB",
            "Super",
            "5411",
            monori_category="Groceries",
        ),
        WorkbookTransaction(
            "2026-01-05T10:00:00",
            -12550,
            "Mega",
            "RUB",
            "Super",
            "5411",
            monori_category="Groceries",
        ),
    ):
        assert _apply(c, uid, _parsed(changed), {"RUB:": first}, "overwrite").inserted == 1
        c.commit()
    total = c.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    assert total == 4


def test_zero_amount_rows_keep_their_named_category(tmp_path: Path) -> None:
    c, uid, first, _ = _db(tmp_path)
    zero = WorkbookTransaction(
        "2026-01-05T10:00:00", 0, "Lenta", "RUB", "Super", "5411", monori_category="Groceries"
    )
    result = _apply(c, uid, _parsed(zero), {"RUB:": first}, "overwrite")
    c.commit()
    assert result.inserted == 1
    row = c.execute(
        "SELECT t.category_id FROM transactions t JOIN accounts a ON a.id=t.account_id"
        " WHERE a.name='Card A'"
    ).fetchone()
    assert row is not None
    assert row["category_id"] is not None
