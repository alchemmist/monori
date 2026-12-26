# Copyright (c) 2026
"""
Pin workbook-export maths that the value/geometry tests leave open.

The round-trip and geometry tests drive ``build_workbook`` but with a fixture of
one transaction per category and one budget per category-month, so several
accumulations never face a second contributor and cannot separate an accumulate
from an overwrite, a full January-to-December month band from a truncated one,
or a two-element blank category fallback from a missing or sentinel default. This
module reuses the public ``build_workbook`` with a fixture that does separate
them: two income transactions collapse into a single January DashData bucket,
two budgeted expense categories share January, every transaction lands in
January, and one transaction carries a category id that is set but absent from
the identity map. It pins the income accumulation and cumulative net of the
DashData month row, the January-only category year totals, the hero-driven Month
Summary budget/outflow/balance row, and the blank category identity written for
an unresolvable category id.
"""

from openpyxl import Workbook

from monori.server.app.deps import (
    AccountResponse,
    BudgetResponse,
    CategoryResponse,
    GroupResponse,
    SnapshotResponse,
    TransactionResponse,
)
from monori.server.app.domain_types import (
    AccountType,
    CategoryGroupKind,
    TransactionSource,
)
from monori.server.app.workbook import export


def _account(record_id: int, name: str) -> AccountResponse:
    return AccountResponse(
        id=record_id,
        name=name,
        type=AccountType.CARD,
        icon="i",
        color="#ffffff",
        currency="RUB",
        sort=0,
        archived=False,
        icon_image=None,
        opening_balance=0,
        opening_base_amount=0,
        opening_date=None,
        connection_id=None,
        bank_ref="ref",
        card_tails=[],
    )


def _group(record_id: int, name: str, kind: CategoryGroupKind) -> GroupResponse:
    return GroupResponse(id=record_id, name=name, sort=1, kind=kind)


def _category(record_id: int, group_id: int, name: str) -> CategoryResponse:
    return CategoryResponse(
        id=record_id,
        name=name,
        keywords="k",
        sort=1,
        archived=False,
        group_id=group_id,
        goal_target=None,
        goal_status=None,
        goal_target_date=None,
    )


def _transaction(
    record_id: int,
    date: str,
    amount: int,
    category_id: int | None,
    account_id: int = 1,
) -> TransactionResponse:
    return TransactionResponse(
        id=record_id,
        date=date,
        amount=amount,
        currency="RUB",
        base_amount=amount,
        account_amount=amount,
        description="desc",
        mcc="5541",
        comment="",
        source=TransactionSource.MANUAL,
        hidden=False,
        splits=[],
        bank_category="cat",
        category_id=category_id,
        account_id=account_id,
        transfer_id=None,
        refund_of_id=None,
        refund_ids=[],
        refund_amounts={},
    )


def _snapshot() -> SnapshotResponse:
    return SnapshotResponse(
        accounts=[_account(1, "Card")],
        groups=[
            _group(1, "Food", CategoryGroupKind.EXPENSE),
            _group(2, "Pay", CategoryGroupKind.INCOME),
            _group(3, "Vault", CategoryGroupKind.GOAL),
        ],
        categories=[
            _category(10, 1, "Groceries"),
            _category(11, 1, "Cafe"),
            _category(20, 2, "Pay"),
            _category(21, 2, "Bonus"),
            _category(30, 3, "Buf"),
        ],
        transactions=[
            _transaction(1, "2024-01-05", -1000, 10),
            _transaction(2, "2024-01-11", -2000, 11),
            _transaction(3, "2024-01-15", 5000, 20),
            _transaction(4, "2024-01-20", 7000, 21),
            _transaction(5, "2024-01-25", -100, None),
            _transaction(6, "2024-01-26", -300, 999),
        ],
        transfers=[],
        budgets=[
            BudgetResponse(year=2024, month=1, amount=1000, category_id=10),
            BudgetResponse(year=2024, month=1, amount=2000, category_id=11),
        ],
        connections=[],
        base_currency="RUB",
        rates=[],
        transactions_total=6,
    )


def _book() -> Workbook:
    return export.build_workbook(_snapshot())


def test_dashdata_income_accumulates_within_a_month() -> None:
    dash = _book()["DashData"]
    assert [dash.cell(row=2, column=c).value for c in range(1, 6)] == [
        "2024-01",
        120.0,
        30.0,
        0.25,
        90.0,
    ]


def test_category_year_totals_include_january_activity() -> None:
    dash = _book()["DashData"]
    totals = {
        dash.cell(row=row, column=1).value: dash.cell(row=row, column=2).value
        for row in range(1, dash.max_row + 1)
    }
    assert totals["Category"] == 2024
    assert totals["Groceries"] == -10.0
    assert totals["Cafe"] == -20.0
    assert totals["Pay"] == 50.0
    assert totals["Bonus"] == 70.0


def test_summary_row_accumulates_budget_and_outflow_across_categories() -> None:
    year = _book()["2024"]
    assert year.cell(row=3, column=1).value == "Month Summary"
    assert year.cell(row=3, column=2).value == 30.0
    assert year.cell(row=3, column=3).value == 30.0
    assert year.cell(row=3, column=4).value == 0.0


def test_unresolvable_category_id_yields_blank_identity() -> None:
    transactions = _book()["Transactions"]
    by_amount = {
        transactions.cell(row=row, column=6).value: row
        for row in range(2, transactions.max_row + 1)
    }
    dangling = by_amount[-3.0]
    resolved = by_amount[-10.0]
    assert transactions.cell(row=dangling, column=14).value == ""
    assert transactions.cell(row=dangling, column=15).value == ""
    assert transactions.cell(row=resolved, column=14).value == "Food"
    assert transactions.cell(row=resolved, column=15).value == "Groceries"
