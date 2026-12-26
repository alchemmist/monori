# Copyright (c) 2026
"""
Pins that a workbook import accumulates per-account skip counts.

``_import_transactions`` commits one batch per account and folds each batch's
``(inserted, skipped)`` into running totals. A single-account sheet cannot tell
"accumulate across accounts" apart from "keep only the last account's number",
so these tests spread the same duplicate-detection work over two accounts and
assert the totals add up.
"""

import pathlib
import sqlite3

import monori.server.app.db as dbmod
from monori.server.app.ingest import tx_hash
from monori.server.app.workbook.apply import apply_workbook
from monori.server.app.workbook.models import (
    ParsedWorkbook,
    WorkbookCategory,
    WorkbookGroup,
    WorkbookTransaction,
)

_DATE_A = "2026-01-05T10:00:00"
_DATE_B = "2026-01-06T10:00:00"


def _two_accounts(tmp_path: pathlib.Path) -> tuple[sqlite3.Connection, int, int, int]:
    c = dbmod.connect(str(tmp_path / "t.db"))
    c.execute(
        "INSERT INTO users (email, email_canonical, password_hash, created_at)"
        " VALUES ('u@e.co', 'u@e.co', 'h', 't')",
    )
    uid = c.execute("SELECT id FROM users").fetchone()[0]
    c.execute(
        "INSERT INTO accounts (user_id, name, type, currency, sort)"
        " VALUES (?, 'Card', 'card', 'RUB', 1)",
        (uid,),
    )
    card = c.execute("SELECT id FROM accounts WHERE name='Card'").fetchone()[0]
    c.execute(
        "INSERT INTO accounts (user_id, name, type, currency, sort)"
        " VALUES (?, 'CardB', 'card', 'RUB', 2)",
        (uid,),
    )
    other = c.execute("SELECT id FROM accounts WHERE name='CardB'").fetchone()[0]
    c.commit()
    return c, uid, card, other


def _seed_duplicate(
    c: sqlite3.Connection,
    account_id: int,
    date: str,
    amount: int,
    description: str,
) -> None:
    c.execute(
        "INSERT INTO transactions (currency, date, amount, description, account_id, hash, source)"
        " VALUES ('RUB', ?, ?, ?, ?, ?, 'sync')",
        (date, amount, description, account_id, tx_hash(account_id, date, amount, description)),
    )


def _tx(date: str, amount: int, description: str, marker: str) -> WorkbookTransaction:
    return WorkbookTransaction(
        date,
        amount,
        description,
        "RUB",
        marker=marker,
        monori_category="Groceries",
    )


def test_duplicate_over_two_accounts_counts_as_already_imported(
    tmp_path: pathlib.Path,
) -> None:
    c, uid, card, other = _two_accounts(tmp_path)
    _seed_duplicate(c, card, _DATE_A, -100, "A")
    _seed_duplicate(c, other, _DATE_B, -200, "B")
    c.commit()

    parsed = ParsedWorkbook(
        groups=[WorkbookGroup("Daily", 1, "expense")],
        categories=[WorkbookCategory("Daily", "Groceries", "expense")],
        transactions=[
            _tx(_DATE_A, -100, "A", ""),
            _tx(_DATE_B, -200, "B", "9999"),
        ],
        budgets=[],
        warnings=[],
        errors=[],
    )

    result = apply_workbook(c, uid, parsed, {"RUB:": card, "RUB:9999": other})
    c.commit()

    assert result.inserted == 0
    assert result.skipped == 2
    assert result.batches == []


def test_second_copy_on_each_account_accumulates_skips(tmp_path: pathlib.Path) -> None:
    """One stored row per account leaves exactly one skip for each account batch."""
    c, uid, card, other = _two_accounts(tmp_path)
    _seed_duplicate(c, card, _DATE_A, -100, "A")
    _seed_duplicate(c, other, _DATE_B, -200, "B")
    c.commit()

    parsed = ParsedWorkbook(
        groups=[WorkbookGroup("Daily", 1, "expense")],
        categories=[WorkbookCategory("Daily", "Groceries", "expense")],
        transactions=[
            _tx(_DATE_A, -100, "A", ""),
            _tx(_DATE_A, -100, "A", ""),
            _tx(_DATE_B, -200, "B", "9999"),
            _tx(_DATE_B, -200, "B", "9999"),
        ],
        budgets=[],
        warnings=[],
        errors=[],
    )

    result = apply_workbook(c, uid, parsed, {"RUB:": card, "RUB:9999": other})
    c.commit()

    assert result.inserted == 2
    assert result.skipped == 2
    assert [batch.inserted for batch in result.batches] == [1, 1]
    assert len(result.batches) == 2


def test_fuzzy_match_reserves_only_the_routed_account(tmp_path: pathlib.Path) -> None:
    c, uid, card, other = _two_accounts(tmp_path)
    _seed_duplicate(c, card, _DATE_A, -100, "Cafe!")
    parsed = ParsedWorkbook(
        groups=[WorkbookGroup("Daily", 1, "expense")],
        categories=[WorkbookCategory("Daily", "Groceries", "expense")],
        transactions=[_tx(_DATE_A, -100, "CAFE", "9999"), _tx(_DATE_A, -100, "cafe", "")],
        budgets=[],
        warnings=[],
        errors=[],
    )
    result = apply_workbook(c, uid, parsed, {"RUB:": card, "RUB:9999": other})
    assert (result.inserted, result.skipped) == (1, 1)
    assert [(batch.account_id, batch.inserted) for batch in result.batches] == [(other, 1)]
    c.close()
