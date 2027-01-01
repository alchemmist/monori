# Copyright (c) 2026
"""
Pin budget editing and copy semantics at the unit level.

Zero deletes the assignment, a non-zero value upserts, a stale expected amount
conflicts, copies replace the destination scope exactly and stay inside the
requesting user's categories.
"""

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import HTTPException

import monori.server.app.db as dbmod
from monori.server.app.auth import AuthenticatedUser
from monori.server.app.routers.budgets import (
    BudgetCell,
    BudgetEdit,
    BulkBody,
    CopyBody,
    _set_cell,
    bulk_budgets,
    copy_budgets,
    put_budget,
)
from monori.server.app.sqlite_schema import schema_sql


@pytest.fixture
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[sqlite3.Connection]:
    monkeypatch.setattr(dbmod, "DB_PATH", str(tmp_path / "monori.db"))
    c = dbmod.connect()
    c.execute(
        "INSERT INTO users (id, email, email_canonical, password_hash, created_at)"
        " VALUES (7, 'u@example.com', 'u@example.com', 'hash', '2026-01-01')"
    )
    c.execute(
        "INSERT INTO users (id, email, email_canonical, password_hash, created_at)"
        " VALUES (8, 'v@example.com', 'v@example.com', 'hash', '2026-01-01')"
    )
    for uid, account_id in ((7, 20), (8, 21)):
        c.execute(
            "INSERT INTO accounts (id, user_id, name) VALUES (?, ?, 'Cash')", (account_id, uid)
        )
        c.execute(
            "INSERT INTO category_groups (id, user_id, name, sort, type_id)"
            " VALUES (?, ?, 'G', 0, 1)",
            (account_id, uid),
        )
        c.execute(
            "INSERT INTO categories (id, group_id, name) VALUES (?, ?, 'Food')",
            (account_id + 10, account_id),
        )
    c.commit()
    try:
        yield c
    finally:
        c.close()


def user() -> AuthenticatedUser:
    return AuthenticatedUser(
        id=7,
        email="u@example.com",
        created_at="2026-01-01",
        is_admin=False,
        last_login=None,
        default_account_id=None,
    )


def cell(category_id: int, amount: int, **overrides: object) -> BudgetEdit:
    fields = {"year": 2026, "month": 3, "categoryId": category_id, "amount": amount}
    fields.update(overrides)
    return BudgetEdit(**fields)


def stored(c: sqlite3.Connection, category_id: int, year: int, month: int) -> int | None:
    row = c.execute(
        "SELECT amount FROM budgets WHERE category_id=? AND year=? AND month=?",
        (category_id, year, month),
    ).fetchone()
    return None if row is None else row[0]


def _set_and_commit(c: sqlite3.Connection, edit: BudgetEdit, uid: int) -> None:
    _set_cell(c, edit, uid)
    c.commit()


def test_zero_amount_is_a_delete(db: sqlite3.Connection) -> None:
    _set_and_commit(db, cell(30, 500), 7)
    assert stored(db, 30, 2026, 3) == 500
    _set_and_commit(db, cell(30, 0), 7)
    assert stored(db, 30, 2026, 3) is None


def test_nonzero_amount_upserts_the_same_cell(db: sqlite3.Connection) -> None:
    _set_and_commit(db, cell(30, 500), 7)
    _set_and_commit(db, cell(30, 900), 7)
    assert stored(db, 30, 2026, 3) == 900


def test_stale_expected_amount_conflicts(db: sqlite3.Connection) -> None:
    _set_and_commit(db, cell(30, 500), 7)
    with pytest.raises(HTTPException) as err:
        _set_and_commit(db, cell(30, 400, expectedAmount=100), 7)
    assert err.value.status_code == 409
    assert err.value.detail == "budget assignment changed; reload before saving"


def test_matching_expected_amount_updates(db: sqlite3.Connection) -> None:
    _set_and_commit(db, cell(30, 500), 7)
    _set_and_commit(db, cell(30, 400, expectedAmount=500), 7)
    assert stored(db, 30, 2026, 3) == 400


def test_expected_zero_on_missing_row_passes(db: sqlite3.Connection) -> None:
    _set_and_commit(db, cell(30, 250, expectedAmount=0), 7)
    assert stored(db, 30, 2026, 3) == 250


def test_foreign_category_is_rejected(db: sqlite3.Connection) -> None:
    with pytest.raises(HTTPException) as err:
        _set_and_commit(db, cell(31, 400), 7)
    assert err.value.status_code == 400
    assert err.value.detail == "unknown category"


def test_bulk_counts_only_applied_cells(db: sqlite3.Connection) -> None:
    body = BulkBody(cells=[cell(30, 100), cell(30, 0), cell(30, 300)])
    assert bulk_budgets(body, user()).set == 3
    assert stored(db, 30, 2026, 3) == 300


@pytest.mark.usefixtures("db")
def test_put_commits_and_returns_ok() -> None:
    assert put_budget(cell(30, 150), user()).ok is True
    db2 = dbmod.connect()
    try:
        assert stored(db2, 30, 2026, 3) == 150
    finally:
        db2.close()


def test_copy_year_replaces_the_destination_exactly(db: sqlite3.Connection) -> None:
    for month in (1, 2):
        _set_and_commit(db, cell(30, month * 100, month=month, year=2026), 7)
    _set_and_commit(db, cell(30, 777, month=5, year=2027), 7)
    _set_and_commit(db, cell(31, 888, month=5, year=2027), 8)

    result = copy_budgets(CopyBody(fromYear=2026, toYear=2027), user())

    assert result.copied == 2
    assert sorted((c.year, c.month, c.amount) for c in result.budgets) == [
        (2027, 1, 100),
        (2027, 2, 200),
    ]
    assert stored(db, 30, 2027, 1) == 100
    assert stored(db, 30, 2027, 2) == 200
    assert stored(db, 30, 2027, 5) is None
    assert stored(db, 31, 2027, 5) == 888


@pytest.mark.usefixtures("db")
def test_copy_month_requires_both_sides() -> None:
    with pytest.raises(HTTPException) as err:
        copy_budgets(CopyBody(fromYear=2026, toYear=2027, fromMonth=1), user())
    assert err.value.status_code == 400


def test_copy_month_moves_a_single_month_exactly(db: sqlite3.Connection) -> None:
    _set_and_commit(db, cell(30, 100, month=1, year=2026), 7)
    _set_and_commit(db, cell(30, 200, month=2, year=2026), 7)
    _set_and_commit(db, cell(30, 999, month=1, year=2027), 7)

    result = copy_budgets(CopyBody(fromYear=2026, toYear=2027, fromMonth=1, toMonth=9), user())

    assert result.copied == 1
    assert [(c.month, c.amount) for c in result.budgets] == [(9, 100)]
    assert stored(db, 30, 2027, 9) == 100
    assert stored(db, 30, 2027, 1) == 999
    assert stored(db, 30, 2026, 2) == 200


@pytest.mark.usefixtures("db")
def test_copy_from_empty_year_yields_nothing() -> None:
    result = copy_budgets(CopyBody(fromYear=2030, toYear=2027), user())
    assert result.copied == 0
    assert result.budgets == []
