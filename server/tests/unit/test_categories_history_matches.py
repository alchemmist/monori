# Copyright (c) 2026
"""Unit tests for the keyword-history matcher in the categories router."""

from pathlib import Path

import monori.server.app.db as dbmod
from monori.server.app.db import DatabaseConnection
from monori.server.app.db_records import CategoryOwnershipRecord
from monori.server.app.domain_types import CategoryGroupKind
from monori.server.app.routers.categories import _history_matches

EXPENSE_GROUP = 1
INCOME_GROUP = 2


def _db(tmp_path: Path) -> DatabaseConnection:
    connection = dbmod.connect(str(tmp_path / "t.db"))
    connection.execute(
        "INSERT INTO users (email, email_canonical, password_hash, created_at)"
        " VALUES ('u@e.co', 'u@e.co', 'h', 't')",
    )
    expense_sign = connection.execute(
        "SELECT id FROM category_group_types WHERE transaction_sign=-1"
    ).fetchone()
    income_sign = connection.execute(
        "SELECT id FROM category_group_types WHERE transaction_sign=1"
    ).fetchone()
    assert expense_sign is not None
    assert income_sign is not None
    connection.execute(
        "INSERT INTO category_groups (user_id, name, sort, type_id) VALUES (1, 'e', 0, ?)",
        (expense_sign[0],),
    )
    connection.execute(
        "INSERT INTO category_groups (user_id, name, sort, type_id) VALUES (1, 'i', 0, ?)",
        (income_sign[0],),
    )
    connection.execute(
        "INSERT INTO users (email, email_canonical, password_hash, created_at)"
        " VALUES ('v@e.co', 'v@e.co', 'h', 't')",
    )
    connection.execute("INSERT INTO accounts (user_id, name) VALUES (1, 'cash')")
    connection.execute("INSERT INTO accounts (user_id, name) VALUES (2, 'other')")
    return connection


def _category(
    connection: DatabaseConnection, group_id: int, name: str, keywords: str, archived: int = 0
) -> int:
    cursor = connection.execute(
        "INSERT INTO categories (group_id, name, keywords, sort, archived) VALUES (?, ?, ?, 0, ?)",
        (group_id, name, keywords, archived),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def _tx(
    connection: DatabaseConnection,
    description: str,
    amount: int,
    account_id: int = 1,
    category_id: int | None = None,
) -> int:
    cursor = connection.execute(
        "INSERT INTO transactions"
        " (date, amount, description, account_id, category_id, hash)"
        " VALUES ('2026-01-01', ?, ?, ?, ?, ?)",
        (amount, description, account_id, category_id, description),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def _record(category_id: int, keywords: str, kind: CategoryGroupKind) -> CategoryOwnershipRecord:
    return CategoryOwnershipRecord(category_id, keywords, None, kind, is_goal=False)


def test_empty_keywords_skip_matching(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    cat_id = _category(connection, EXPENSE_GROUP, "food", "")
    _tx(connection, "lenta", -100)
    matches, conflicts, digest = _history_matches(
        connection, 1, _record(cat_id, "", CategoryGroupKind.EXPENSE)
    )
    assert len(bytes.fromhex(digest)) == 32
    assert matches == {}
    assert conflicts == {}


def test_matches_keep_current_assignment_and_sign(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    cat_id = _category(connection, EXPENSE_GROUP, "food", "lenta|Okey")
    other_id = _category(connection, EXPENSE_GROUP, "misc", "")
    plain = _tx(connection, "lenta shop", -100)
    assigned = _tx(connection, "okey market", -200, category_id=other_id)
    _tx(connection, "lenta refund", 300)
    _tx(connection, "unrelated", -400)
    matches, conflicts, digest = _history_matches(
        connection, 1, _record(cat_id, "lenta|Okey", CategoryGroupKind.EXPENSE)
    )
    assert len(bytes.fromhex(digest)) == 32
    assert matches == {plain: None, assigned: other_id}
    assert conflicts == {}


def test_income_matches_positive_amounts_only(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    cat_id = _category(connection, INCOME_GROUP, "salary", "payday")
    match = _tx(connection, "payday transfer", 9000)
    _tx(connection, "payday fee", -50)
    matches, _, digest = _history_matches(
        connection, 1, _record(cat_id, "payday", CategoryGroupKind.INCOME)
    )
    assert len(bytes.fromhex(digest)) == 32
    assert matches == {match: None}


def test_excluded_rows_never_match(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    cat_id = _category(connection, EXPENSE_GROUP, "food", "lenta")
    hidden = _tx(connection, "lenta hidden", -100)
    connection.execute("UPDATE transactions SET hidden=1 WHERE id=?", (hidden,))
    _tx(connection, "lenta zero", 0)
    transfer = _tx(connection, "lenta transfer", -200)
    connection.execute("UPDATE transactions SET transfer_id='t1' WHERE id=?", (transfer,))
    split = _tx(connection, "lenta split", -300)
    connection.execute(
        "INSERT INTO splits (transaction_id, category_id, amount) VALUES (?, ?, -300)",
        (split, cat_id),
    )
    refunded = _tx(connection, "lenta refund", -400)
    original = _tx(connection, "lenta original", -500)
    connection.execute(
        "INSERT INTO refund_links (refund_tx_id, original_tx_id) VALUES (?, ?)",
        (refunded, original),
    )
    _tx(connection, "lenta foreign", -600, account_id=2)
    matches, conflicts, digest = _history_matches(
        connection, 1, _record(cat_id, "lenta", CategoryGroupKind.EXPENSE)
    )
    assert len(bytes.fromhex(digest)) == 32
    assert matches == {}
    assert conflicts == {}


def test_conflicts_report_other_active_same_sign_categories(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    cat_id = _category(connection, EXPENSE_GROUP, "food", "lenta")
    _category(connection, EXPENSE_GROUP, "groceries", "market|lenta")
    _category(connection, EXPENSE_GROUP, "archived shop", "lenta", archived=1)
    _category(connection, INCOME_GROUP, "salary", "lenta")
    category_id = _category(connection, EXPENSE_GROUP, "misc", "")
    matched = _tx(connection, "BIG LENTA MARKET", -100, category_id=category_id)
    ambiguous = _tx(connection, "small lenta", -200)
    _tx(connection, "plain market", -300)
    matches, conflicts, digest = _history_matches(
        connection, 1, _record(cat_id, "lenta", CategoryGroupKind.EXPENSE)
    )
    assert len(bytes.fromhex(digest)) == 32
    assert matches == {matched: category_id, ambiguous: None}
    assert sorted(conflicts) == [matched, ambiguous]
    hot = conflicts[matched]
    assert hot.id == matched
    assert hot.description == "BIG LENTA MARKET"
    assert hot.categories == ["groceries"]
    assert hot.category_id == category_id
    cold = conflicts[ambiguous]
    assert cold.id == ambiguous
    assert cold.description == "small lenta"
    assert cold.categories == ["groceries"]
    assert cold.category_id is None
    connection.close()
