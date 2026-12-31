# Copyright (c) 2026
"""
Shared builders for the workbook unit tests.

Each builder lived verbatim in several ``test_workbook_*`` files. Keep them
in one place; tests import them under their old local names.
"""

import datetime as dt
import pathlib
import sqlite3

import monori.server.app.db as dbmod
from monori.server.app.deps import CategoryResponse


def workbook_db(tmp_path: pathlib.Path) -> tuple[sqlite3.Connection, int, int]:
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
    c.commit()
    return c, uid, c.execute("SELECT id FROM accounts").fetchone()[0]


def workbook_category(
    record_id: int, group_id: int, name: str, *, keywords: str = "k"
) -> CategoryResponse:
    """Build a category attached to one group, without goal metadata."""
    return CategoryResponse(
        id=record_id,
        name=name,
        keywords=keywords,
        sort=1,
        archived=False,
        group_id=group_id,
        goal_target=None,
        goal_status=None,
        goal_target_date=None,
    )


def workbook_datetime(*parts: int) -> dt.datetime:
    values = list(parts) + [0] * (6 - len(parts))
    return dt.datetime(
        values[0],
        values[1],
        values[2],
        values[3],
        values[4],
        values[5],
        tzinfo=dt.UTC,
    ).replace(tzinfo=None)
