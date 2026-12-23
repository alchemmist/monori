# Copyright (c) 2026
"""
Pin group-scoped budget matching in _import_budgets against a real gap.

_import_budgets resolves a budget cell to a category id with the group-aware
lookup ``category_ids.get((group, name)) if cell.group else None``. The
overnight mutmut sweep reported the ``if cell.group`` ternary as a survivor:
turning the group key into ``None`` still let the whole suite pass, because no
test had a budget whose category name is reused across two groups *and* whose
cell carries an explicit group. In that exact case the group-aware lookup hits
the right category while a group-blind lookup (``get((None, name))``) misses
and skips the cell -- so budgets_written distinguishes the two.
"""

import pathlib
import sqlite3

import monori.server.app.db as dbmod
from monori.server.app.workbook.apply import apply_workbook
from monori.server.app.workbook.models import (
    ParsedWorkbook,
    WorkbookBudget,
    WorkbookCategory,
    WorkbookGroup,
)


def _db(tmp_path: pathlib.Path) -> tuple[sqlite3.Connection, int, int]:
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


def test_grouped_budget_targets_the_category_in_its_own_group(
    tmp_path: pathlib.Path,
) -> None:
    """
    ``category_ids.get((group, name))`` (mutmut_14/15) must stay group-aware.

    ``_import_budgets`` resolves a budget cell to a category id with the
    group-aware lookup ``category_ids.get((group, name)) if cell.group else
    None``; the overnight mutmut sweep reported the ``if cell.group`` ternary
    as a survivor. ``"Other"`` is defined in both Home and Travel. A budget
    cell names ``"Other"`` with ``group="Travel"``: the group-aware lookup
    resolves it to Travel's category and writes the budget, while a
    group-blind lookup (``get((None, name))``) misses and skips the cell -- so
    ``budgets_written`` tells the two apart.
    """
    c, uid, acct = _db(tmp_path)
    parsed = ParsedWorkbook(
        groups=[WorkbookGroup("Home", 1, "expense"), WorkbookGroup("Travel", 2, "expense")],
        categories=[
            WorkbookCategory("Home", "Other", "expense"),
            WorkbookCategory("Travel", "Other", "expense"),
        ],
        transactions=[],
        budgets=[WorkbookBudget("Other", 2026, 3, 4200, group="Travel")],
        warnings=[],
        errors=[],
    )

    result = apply_workbook(c, uid, parsed, {"RUB:": acct})
    c.commit()

    assert result.budgets_written == 1
    assert result.budgets_skipped == 0
    row = c.execute(
        "SELECT g.name, b.year, b.month, b.amount FROM budgets b"
        " JOIN categories cat ON cat.id=b.category_id"
        " JOIN category_groups g ON g.id=cat.group_id",
    ).fetchone()
    assert tuple(row) == ("Travel", 2026, 3, 4200)
