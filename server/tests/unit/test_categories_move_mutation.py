# Copyright (c) 2026
"""
Unit tests pinning the move branch of the category patch flow.

``_move_category`` was previously covered only by integration tests, so
mutmut survivors reported the whole function as unguarded: the group_id
short-circuit, unknown-group and missing-category rejections, duplicate
name checks, the goal-target requirement and goal field clearing all
survived point mutations at the unit level.
"""

import sqlite3
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from pydantic import TypeAdapter

import monori.server.app.db as dbmod
from monori.server.app.routers.categories import (
    CategoryOwnershipRecord,
    CategoryPatch,
    _latest_sort,
    _move_category,
    _owned_category,
)

_PATCH = TypeAdapter(CategoryPatch)


def _db(tmp_path: Path) -> sqlite3.Connection:
    c = dbmod.connect(str(tmp_path / "t.db"))
    c.commit()
    return c


def _add_user(c: sqlite3.Connection, email: str) -> int:
    c.execute(
        "INSERT INTO users (email, email_canonical, password_hash, created_at)"
        " VALUES (?, ?, 'h', 't')",
        (email, email),
    )
    row = c.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()
    assert row is not None
    return int(row["id"])


def _add_group(c: sqlite3.Connection, uid: int, name: str, type_id: int = 2) -> int:
    c.execute(
        "INSERT INTO category_groups (user_id, name, sort, type_id) VALUES (?, ?, 1, ?)",
        (uid, name, type_id),
    )
    row = c.execute("SELECT last_insert_rowid()").fetchone()
    assert row is not None
    return int(row[0])


def _add_category(
    c: sqlite3.Connection,
    group_id: int,
    name: str,
    goal_target: int | None = None,
) -> int:
    c.execute(
        "INSERT INTO categories (group_id, name, keywords, sort, goal_target)"
        " VALUES (?, ?, '', 0, ?)",
        (group_id, name, goal_target),
    )
    row = c.execute("SELECT last_insert_rowid()").fetchone()
    assert row is not None
    return int(row[0])


def _set_goal_state(
    c: sqlite3.Connection,
    cat_id: int,
    status: str,
    target_date: str,
) -> None:
    c.execute(
        "UPDATE categories SET goal_status=?, goal_target_date=? WHERE id=?",
        (status, target_date, cat_id),
    )


def _owned(c: sqlite3.Connection, cat_id: int, uid: int) -> CategoryOwnershipRecord:
    record = _owned_category(c, cat_id, uid)
    assert record is not None
    return record


def _row(c: sqlite3.Connection, cat_id: int) -> sqlite3.Row:
    row = c.execute("SELECT * FROM categories WHERE id=?", (cat_id,)).fetchone()
    assert row is not None
    return row


@pytest.mark.parametrize("is_goal", [False, True])
def test_move_without_group_id_keeps_group_and_returns_goal_flag(
    tmp_path: Path,
    *,
    is_goal: bool,
) -> None:
    c = _db(tmp_path)
    uid = _add_user(c, "u@e.co")
    group_id = _add_group(c, uid, "g", type_id=3 if is_goal else 2)
    cat_id = _add_category(c, group_id, "Cat", 5 if is_goal else None)

    result = _move_category(c, cat_id, uid, _owned(c, cat_id, uid), _PATCH.validate_python({}))

    assert result is is_goal
    assert int(_row(c, cat_id)["group_id"]) == group_id
    c.close()


def test_move_rejects_group_owned_by_another_user(tmp_path: Path) -> None:
    c = _db(tmp_path)
    uid = _add_user(c, "u@e.co")
    other = _add_group(c, _add_user(c, "o@e.co"), "theirs")
    cat_id = _add_category(c, _add_group(c, uid, "mine"), "Cat")

    with pytest.raises(HTTPException) as e:
        _move_category(
            c, cat_id, uid, _owned(c, cat_id, uid), _PATCH.validate_python({"groupId": other})
        )
    assert e.value.status_code == 400
    assert e.value.detail == "unknown group"
    assert int(_row(c, cat_id)["group_id"]) != other
    c.close()


def test_move_rejects_missing_category(tmp_path: Path) -> None:
    c = _db(tmp_path)
    uid = _add_user(c, "u@e.co")
    group_id = _add_group(c, uid, "g")
    cat_id = _add_category(c, group_id, "Cat")
    category = _owned(c, cat_id, uid)
    c.execute("DELETE FROM categories WHERE id=?", (cat_id,))

    with pytest.raises(HTTPException) as e:
        _move_category(c, cat_id, uid, category, _PATCH.validate_python({"groupId": group_id}))
    assert e.value.status_code == 404
    assert e.value.detail == "category not found"
    c.close()


def test_move_rejects_duplicate_name_in_target_group(tmp_path: Path) -> None:
    c = _db(tmp_path)
    uid = _add_user(c, "u@e.co")
    first = _add_group(c, uid, "first")
    second = _add_group(c, uid, "second")
    cat_id = _add_category(c, first, "Cat")
    _add_category(c, second, "Cat")

    with pytest.raises(HTTPException) as e:
        _move_category(
            c, cat_id, uid, _owned(c, cat_id, uid), _PATCH.validate_python({"groupId": second})
        )
    assert e.value.status_code == 409
    assert e.value.detail == "category with this name already exists"
    assert int(_row(c, cat_id)["group_id"]) == first
    c.close()


def test_move_to_regular_group_clears_goal_fields(tmp_path: Path) -> None:
    c = _db(tmp_path)
    uid = _add_user(c, "u@e.co")
    goals = _add_group(c, uid, "goals", type_id=3)
    expenses = _add_group(c, uid, "expenses", type_id=2)
    cat_id = _add_category(c, goals, "Trip", 100)
    _set_goal_state(c, cat_id, "active", "2026-12-31")

    result = _move_category(
        c, cat_id, uid, _owned(c, cat_id, uid), _PATCH.validate_python({"groupId": expenses})
    )

    assert result is False
    row = _row(c, cat_id)
    assert int(row["group_id"]) == expenses
    assert row["goal_target"] is None
    assert row["goal_status"] is None
    assert row["goal_target_date"] is None
    c.close()


def test_move_to_goal_group_requires_goal_target(tmp_path: Path) -> None:
    c = _db(tmp_path)
    uid = _add_user(c, "u@e.co")
    income = _add_group(c, uid, "income", type_id=1)
    goals = _add_group(c, uid, "goals", type_id=3)
    cat_id = _add_category(c, income, "New goal")

    with pytest.raises(HTTPException) as e:
        _move_category(
            c, cat_id, uid, _owned(c, cat_id, uid), _PATCH.validate_python({"groupId": goals})
        )
    assert e.value.status_code == 400
    assert e.value.detail == "goalTarget is required for goal categories"
    assert int(_row(c, cat_id)["group_id"]) == income
    c.close()


def test_move_to_goal_group_with_existing_target_keeps_goal_fields(tmp_path: Path) -> None:
    c = _db(tmp_path)
    uid = _add_user(c, "u@e.co")
    goals = _add_group(c, uid, "goals", type_id=3)
    cat_id = _add_category(c, goals, "Trip", 100)
    _set_goal_state(c, cat_id, "active", "2026-12-31")

    result = _move_category(
        c, cat_id, uid, _owned(c, cat_id, uid), _PATCH.validate_python({"groupId": goals})
    )

    assert result is True
    row = _row(c, cat_id)
    assert int(row["group_id"]) == goals
    assert int(row["goal_target"]) == 100
    assert row["goal_status"] == "active"
    assert row["goal_target_date"] == "2026-12-31"
    c.close()


def test_move_reports_direction_conflict_on_integrity_error(tmp_path: Path) -> None:
    c = _db(tmp_path)
    uid = _add_user(c, "u@e.co")
    income = _add_group(c, uid, "income", type_id=1)
    expenses = _add_group(c, uid, "expenses", type_id=2)
    cat_id = _add_category(c, income, "Cat")

    class FailingUpdate:
        def __init__(self, inner: sqlite3.Connection) -> None:
            self._inner = inner

        def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
            if sql.startswith("UPDATE categories SET group_id"):
                conflict = sqlite3.IntegrityError("direction")
                raise conflict
            return self._inner.execute(sql, params)

    with pytest.raises(HTTPException) as e:
        _move_category(
            FailingUpdate(c),
            cat_id,
            uid,
            _owned(c, cat_id, uid),
            _PATCH.validate_python({"groupId": expenses}),
        )
    assert e.value.status_code == 409
    assert e.value.detail == "cannot change the direction of a used category"
    c.close()


def test_missing_sort_aggregate_is_not_an_empty_category_list() -> None:
    connection = Mock()
    connection.execute.return_value.fetchone.return_value = None
    with pytest.raises(ValueError, match=r"^$"):
        _latest_sort(connection, 1)
