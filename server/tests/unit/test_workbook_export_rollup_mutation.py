# Copyright (c) 2026
"""
Pin the workbook export against the mutants that only show up in the numbers.

The geometry test walks rows and the round-trip test walks values a spreadsheet
reader would see, so neither of them notices when a total quietly stops accumulating,
when the first month of a twelve-month loop is dropped, when a second income inside
one month overwrites the first instead of adding to it, or when a ratio is rounded one
digit too far. This module builds snapshots whose months each carry more than one
contribution, which is exactly the shape those mutants cannot reproduce, and asserts
the resulting figures cell by cell.
"""

import datetime as dt

from openpyxl.worksheet.worksheet import Worksheet

from monori.server.app.deps import (
    AccountResponse,
    BudgetResponse,
    CategoryResponse,
    GroupResponse,
    SnapshotResponse,
    SplitResponse,
    TransactionResponse,
)
from monori.server.app.domain_types import (
    AccountType,
    CategoryGroupKind,
    TransactionSource,
)
from monori.server.app.workbook import export, spec

SCENARIO_YEAR = 2025
ACCOUNT_ID = 1
FOOD_GROUP_ID = 10
SALARY_GROUP_ID = 20
OFFICES_GROUP_ID = 30
FOOD_CATEGORY_ID = 100
SALARY_CATEGORY_ID = 200
OFFICES_CATEGORY_ID = 300
SPLIT_FIRST_ID = 701
SPLIT_SECOND_ID = 702
FIRST_MONTH = 1
THIRD_MONTH = 3
TWELFTH_MONTH = 12
FIRST_MONTH_FIRST_COLUMN = 2
MONTH_STRIDE = 3
TOTAL_COLUMN = 38
AVERAGE_COLUMN = 39
BALANCE_ROW = 3
GROUP_BAND_ROW = 4
FIRST_CATEGORY_ROW = 5
SUMMARY_LABEL_COLUMN = 1
RATIO_DECIMALS = 2
FIRST_MULTI_ROW = 2
UNKNOWN_ACCOUNT_ROW = 9
SPLIT_PARENT_ROW = 10
FIRST_SPLIT_ROW = 11
RUB = "RUB"
KOP_PER_RUB = 100
MARCH_INCOME_KOP = 595000
MARCH_EXPENSE_KOP = 350000


def _account(record_id: int, name: str) -> AccountResponse:
    """
    Build one card account so transactions can carry a name and a currency.
    """
    return AccountResponse(
        id=record_id,
        name=name,
        type=AccountType.CARD,
        icon="card",
        color="#5b6472",
        currency=RUB,
        sort=0,
        archived=False,
        icon_image=None,
        opening_balance=0,
        opening_base_amount=0,
        opening_date=None,
        connection_id=None,
        bank_ref="",
        card_tails=[],
    )


def _group(record_id: int, name: str, kind: CategoryGroupKind) -> GroupResponse:
    """
    Build a category group of the given income or expense kind.
    """
    return GroupResponse(id=record_id, name=name, sort=1, kind=kind)


def _category(record_id: int, group_id: int, name: str) -> CategoryResponse:
    """
    Build a category attached to one group, without goal metadata.
    """
    return CategoryResponse(
        id=record_id,
        name=name,
        keywords="",
        sort=1,
        archived=False,
        group_id=group_id,
        goal_target=None,
        goal_status=None,
        goal_target_date=None,
    )


def _transaction(
    when: dt.date,
    amount: int,
    category_id: int | None,
    record_id: int,
    account_id: int = ACCOUNT_ID,
) -> TransactionResponse:
    """
    Build one expense or income on the given day of its own year.

    Every amount below is a whole number of hundreds of kopecks, so the figures stay
    exact once the builder divides them into roubles, and no rounding step can hide a
    row that was dropped or counted twice.
    """
    return TransactionResponse(
        id=record_id,
        date=when.isoformat(),
        amount=amount,
        currency=RUB,
        base_amount=amount,
        account_amount=amount,
        description=f"tx {record_id}",
        mcc="5541",
        comment="",
        source=TransactionSource.MANUAL,
        hidden=False,
        splits=[],
        bank_category="",
        category_id=category_id,
        account_id=account_id,
        transfer_id=None,
        refund_of_id=None,
        refund_ids=[],
        refund_amounts={},
    )


def _split_container(
    record_id: int,
    when: dt.date,
    parts: tuple[tuple[int, int, int], ...],
) -> TransactionResponse:
    """
    Build a container whose split parts land in the given categories on one date.

    The container itself carries the sum of its parts, so a builder that keeps the
    container alongside the parts reports the month as holding that sum twice.
    """
    amount = sum(amount for _, amount, _ in parts)
    return TransactionResponse(
        id=record_id,
        date=when.isoformat(),
        amount=amount,
        currency=RUB,
        base_amount=amount,
        account_amount=amount,
        description="container",
        mcc="5541",
        comment="",
        source=TransactionSource.MANUAL,
        hidden=False,
        splits=[
            SplitResponse(id=part_id, amount=amount, comment="", category_id=category_id)
            for part_id, amount, category_id in parts
        ],
        bank_category="",
        category_id=None,
        account_id=ACCOUNT_ID,
        transfer_id=None,
        refund_of_id=None,
        refund_ids=[],
        refund_amounts={},
    )


def _multi_entry_snapshot() -> SnapshotResponse:
    """
    Build a March in which several rows of both kinds have to be added up.

    Three food expenses of March carry three different amounts and two salary incomes
    carry two more, so neither monthly figure can come from a single row; the month earns
    more than it spends, so the ratio drops below one and lands on a third decimal place
    where rounding can be measured; the container's two parts share what one March salary
    paid, so counting the container with its parts would report income the ledger never
    booked; one row names an account no account owns; and the year's only other month,
    May, holds one offices expense of its own category and no income at all, so the months
    themselves stay pinned.
    """
    return SnapshotResponse(
        accounts=[_account(ACCOUNT_ID, "Card")],
        groups=[
            _group(FOOD_GROUP_ID, "Food", CategoryGroupKind.EXPENSE),
            _group(SALARY_GROUP_ID, "Salary", CategoryGroupKind.INCOME),
            _group(OFFICES_GROUP_ID, "Offices", CategoryGroupKind.EXPENSE),
        ],
        categories=[
            _category(FOOD_CATEGORY_ID, FOOD_GROUP_ID, "Groceries"),
            _category(SALARY_CATEGORY_ID, SALARY_GROUP_ID, "Pay"),
            _category(OFFICES_CATEGORY_ID, OFFICES_GROUP_ID, "Stationery"),
        ],
        transactions=[
            _transaction(dt.date(2024, 3, 5), -105000, FOOD_CATEGORY_ID, 1),
            _transaction(dt.date(2024, 3, 7), -35000, FOOD_CATEGORY_ID, 2),
            _transaction(dt.date(2024, 3, 13), -70000, FOOD_CATEGORY_ID, 3),
            _transaction(dt.date(2024, 3, 19), -140000, FOOD_CATEGORY_ID, 4),
            _transaction(dt.date(2024, 3, 8), 105000, SALARY_CATEGORY_ID, 5),
            _transaction(dt.date(2024, 3, 26), 105000, SALARY_CATEGORY_ID, 6),
            _transaction(dt.date(2024, 5, 14), -30100, OFFICES_CATEGORY_ID, 7),
            _transaction(dt.date(2024, 3, 15), 35000, SALARY_CATEGORY_ID, 8, ACCOUNT_ID + 500),
            _split_container(
                9,
                dt.date(2024, 3, 28),
                (
                    (SPLIT_FIRST_ID, 175000, SALARY_CATEGORY_ID),
                    (SPLIT_SECOND_ID, 175000, SALARY_CATEGORY_ID),
                ),
            ),
        ],
        transfers=[],
        budgets=[],
        connections=[],
        base_currency=RUB,
        rates=[],
        transactions_total=9,
    )


def _month_carry_snapshot() -> SnapshotResponse:
    """
    Build a scenario where the balance, the category total and the ratio all move.

    March spends more than it was given, April and May carry nothing at all so the
    summary row can only stay non-zero there by carrying the shortfall forward, and the
    year ends in the red while the month it opened in was already negative -- so a
    summary that re-derives its balance per month cannot reproduce either figure. The
    same year spreads expenses over three days of one month and incomes over three
    months, which is what a monthly rollup has to add up rather than overwrite.
    """
    return SnapshotResponse(
        accounts=[_account(ACCOUNT_ID, "Card")],
        groups=[
            _group(FOOD_GROUP_ID, "Food", CategoryGroupKind.EXPENSE),
            _group(SALARY_GROUP_ID, "Salary", CategoryGroupKind.INCOME),
        ],
        categories=[
            _category(FOOD_CATEGORY_ID, FOOD_GROUP_ID, "Groceries"),
            _category(SALARY_CATEGORY_ID, SALARY_GROUP_ID, "Pay"),
        ],
        transactions=[
            _transaction(dt.date(2025, 3, 4), -210000, FOOD_CATEGORY_ID, 1),
            _transaction(dt.date(2025, 3, 6), -140000, FOOD_CATEGORY_ID, 2),
            _transaction(dt.date(2025, 3, 13), -70000, FOOD_CATEGORY_ID, 3),
            _transaction(dt.date(2025, 6, 18), 140000, SALARY_CATEGORY_ID, 4),
            _transaction(dt.date(2025, 12, 17), 210000, SALARY_CATEGORY_ID, 5),
        ],
        transfers=[],
        budgets=[
            BudgetResponse(
                year=SCENARIO_YEAR, month=THIRD_MONTH, amount=140000, category_id=FOOD_CATEGORY_ID
            )
        ],
        connections=[],
        base_currency=RUB,
        rates=[],
        transactions_total=5,
    )


def _split_snapshot() -> SnapshotResponse:
    """
    Build a March in which containers and plain rows share both categories.

    Both categories hold a plain row and a container's part of a different amount each,
    so the month and both category rows can only report 3500.00 of income and 4200.00 of
    outflow when a container contributes its parts once rather than its parts plus itself.
    """
    return SnapshotResponse(
        accounts=[_account(ACCOUNT_ID, "Card")],
        groups=[
            _group(FOOD_GROUP_ID, "Food", CategoryGroupKind.EXPENSE),
            _group(SALARY_GROUP_ID, "Salary", CategoryGroupKind.INCOME),
        ],
        categories=[
            _category(FOOD_CATEGORY_ID, FOOD_GROUP_ID, "Groceries"),
            _category(SALARY_CATEGORY_ID, SALARY_GROUP_ID, "Pay"),
        ],
        transactions=[
            _transaction(dt.date(2024, 3, 5), -280000, FOOD_CATEGORY_ID, 10),
            _transaction(dt.date(2024, 3, 13), 140000, SALARY_CATEGORY_ID, 11),
            _split_container(
                12,
                dt.date(2024, 3, 20),
                ((SPLIT_FIRST_ID, -139000, FOOD_CATEGORY_ID), (9901, -1000, FOOD_CATEGORY_ID)),
            ),
            _split_container(
                13,
                dt.date(2024, 3, 27),
                ((SPLIT_SECOND_ID, 209000, SALARY_CATEGORY_ID), (9902, 1000, SALARY_CATEGORY_ID)),
            ),
        ],
        transfers=[],
        budgets=[],
        connections=[],
        base_currency=RUB,
        rates=[],
        transactions_total=4,
    )


def _year(year: int, snap: SnapshotResponse) -> Worksheet:
    """
    Return the yearly sheet of the workbook built from one snapshot.
    """
    return export.build_workbook(snap)[str(year)]


def test_summary_balance_carries_the_shortfall_into_months_it_has_no_activity_for() -> None:
    """
    Keep the March deficit visible in the months that follow it.

    A summary row that re-derived its balance month by month instead of carrying it
    forward would report April and December as balanced years of their own, and a summary
    that dropped the first month of its own loop would move every figure one column left,
    both of which a reader would call a different year.
    """
    year = _year(SCENARIO_YEAR, _month_carry_snapshot())

    assert year.cell(row=BALANCE_ROW, column=SUMMARY_LABEL_COLUMN).value == "Month Summary"
    march_balance = FIRST_MONTH_FIRST_COLUMN + (THIRD_MONTH - 1) * MONTH_STRIDE + 2
    april_balance = FIRST_MONTH_FIRST_COLUMN + (4 - 1) * MONTH_STRIDE + 2
    december_balance = FIRST_MONTH_FIRST_COLUMN + (TWELFTH_MONTH - 1) * MONTH_STRIDE + 2
    assert year.cell(row=BALANCE_ROW, column=march_balance).value == -2800.0
    assert year.cell(row=BALANCE_ROW, column=april_balance).value == -2800.0
    assert year.cell(row=BALANCE_ROW, column=december_balance).value == -2800.0
    assert year.cell(row=BALANCE_ROW, column=TOTAL_COLUMN).value == 4200.0
    assert year.cell(row=BALANCE_ROW, column=AVERAGE_COLUMN).value == 350.0


def test_category_row_reports_the_month_the_activity_actually_happened_in() -> None:
    """
    Write the first month's cells from the first month, not from February.

    A category loop that opens in February shifts every figure one month to the left
    and leaves January's three cells as an unlabelled zero column.
    """
    year = _year(SCENARIO_YEAR, _month_carry_snapshot())

    march_first = FIRST_MONTH_FIRST_COLUMN + (THIRD_MONTH - 1) * MONTH_STRIDE
    january_first = FIRST_MONTH_FIRST_COLUMN
    assert year.cell(row=FIRST_CATEGORY_ROW, column=january_first).value == 0.0
    assert year.cell(row=FIRST_CATEGORY_ROW, column=january_first + 1).value == 0.0
    assert year.cell(row=FIRST_CATEGORY_ROW, column=january_first + 2).value == 0.0
    assert year.cell(row=FIRST_CATEGORY_ROW, column=march_first).value == 1400.0
    assert year.cell(row=FIRST_CATEGORY_ROW, column=march_first + 1).value == 4200.0
    assert year.cell(row=FIRST_CATEGORY_ROW, column=march_first + 2).value == -2800.0
    december_first = FIRST_MONTH_FIRST_COLUMN + (TWELFTH_MONTH - 1) * MONTH_STRIDE
    salary_row = FIRST_CATEGORY_ROW + 3
    assert year.cell(row=salary_row, column=december_first + 1).value == 2100.0
    assert year.cell(row=salary_row, column=TOTAL_COLUMN).value == 3500.0
    assert year.cell(row=FIRST_CATEGORY_ROW, column=TOTAL_COLUMN).value == 4200.0
    assert year.cell(row=FIRST_CATEGORY_ROW, column=AVERAGE_COLUMN).value == 350.0


def test_group_band_starts_at_the_first_category_row_below_the_summary() -> None:
    """
    Keep the first group band directly under the summary row.

    Dropping the first month from the category loop also drops the row the band is
    written on, because the band and the categories share the same row counter.
    """
    year = _year(SCENARIO_YEAR, _month_carry_snapshot())

    assert year.cell(row=GROUP_BAND_ROW, column=SUMMARY_LABEL_COLUMN).value == spec.group_display(
        "Food", CategoryGroupKind.EXPENSE.value
    )
    assert year.cell(row=FIRST_CATEGORY_ROW, column=SUMMARY_LABEL_COLUMN).value == "Groceries"


def test_one_month_sums_every_expense_it_contains() -> None:
    """
    Add three March expenses into one monthly outflow instead of keeping the last.

    Each month's expense column can only equal the total of that month's rows if the
    dashboard accumulates per month; assigning leaves the final -1400.00 standing alone,
    and dropping the first or the last row of the month leaves 2800.00 or 2100.00.
    """
    dash = export.build_workbook(_multi_entry_snapshot())[spec.SHEET_DASHDATA]

    assert dash.cell(row=2, column=1).value == "2024-03"
    assert dash.cell(row=2, column=2).value == 5950.0
    assert dash.cell(row=2, column=3).value == 3500.0
    assert dash.cell(row=2, column=4).value == 0.59
    assert dash.cell(row=2, column=5).value == 2450.0
    assert dash.cell(row=3, column=1).value == "2024-05"
    assert dash.cell(row=3, column=2).value == 0.0
    assert dash.cell(row=3, column=3).value == 301.0
    assert dash.cell(row=3, column=4).value == ""
    assert dash.cell(row=3, column=5).value == 2149.0


def test_split_container_contributes_each_part_exactly_once() -> None:
    """
    Keep a container's split parts from being counted twice in its month.

    Summing a container with its parts reports March as having spent and earned more than
    the ledger holds: its 3500.00 of income and 4200.00 of outflow would read as 4200.00
    and 5600.00, and the per-category year rows would carry the same inflation.
    """
    dash = export.build_workbook(_split_snapshot())[spec.SHEET_DASHDATA]
    year = _year(2024, _split_snapshot())

    assert dash.cell(row=2, column=2).value == 3500.0
    assert dash.cell(row=2, column=3).value == 4200.0
    march_first = FIRST_MONTH_FIRST_COLUMN + (THIRD_MONTH - 1) * MONTH_STRIDE
    assert year.cell(row=FIRST_CATEGORY_ROW, column=march_first + 1).value == 4200.0
    assert year.cell(row=FIRST_CATEGORY_ROW + 3, column=march_first + 1).value == 3500.0


def test_expense_ratio_is_reported_to_the_cent() -> None:
    """
    Round the income-to-expense ratio where a reader can no longer hide a digit.

    The March ratio runs to three decimals, so rounding one digit wider moves the figure
    a reader sees away from the cent it rounded to, and rounding one digit tighter erases
    that cent. The May row earns nothing at all, so only a guard a reader would call a
    blank month keeps its ratio an empty cell rather than a division by zero.
    """
    dash = export.build_workbook(_multi_entry_snapshot())[spec.SHEET_DASHDATA]

    ratio = dash.cell(row=2, column=4).value
    assert isinstance(ratio, float)
    assert ratio == round(MARCH_EXPENSE_KOP / MARCH_INCOME_KOP, RATIO_DECIMALS)
    assert ratio != round(MARCH_EXPENSE_KOP / MARCH_INCOME_KOP, RATIO_DECIMALS + 1)
    assert ratio != 0.6
    assert dash.cell(row=3, column=4).value == ""


def test_transaction_rows_keep_their_split_and_unknown_account_positions() -> None:
    """
    Keep the split parts and the unmatched account on the rows the ledger put them on.

    The sheet writes the plain category group of a row rather than the banded group label
    the year sheet uses, so a builder that reached for the banded label here would leave a
    reader sorting the ledger with a stray arrow in every group cell. Dropping an identity
    from an unknown account leaves a row that cannot be traced back to the account it came
    from, and a container written next to its own parts would add a row to the ledger the
    reader never booked.
    """
    sheet = export.build_workbook(_multi_entry_snapshot())[spec.SHEET_TRANSACTIONS]

    assert sheet.max_row == FIRST_SPLIT_ROW
    assert sheet.cell(row=FIRST_MULTI_ROW, column=6).value == -1050.0
    assert sheet.cell(row=FIRST_MULTI_ROW, column=14).value == "Food"
    assert sheet.cell(row=FIRST_MULTI_ROW, column=15).value == "Groceries"
    assert sheet.cell(row=FIRST_MULTI_ROW, column=16).value == "Card"
    assert sheet.cell(row=UNKNOWN_ACCOUNT_ROW, column=15).value == "Pay"
    assert sheet.cell(row=UNKNOWN_ACCOUNT_ROW, column=16).value == ""
    assert sheet.cell(row=SPLIT_PARENT_ROW, column=6).value == 1750.0
    assert sheet.cell(row=SPLIT_PARENT_ROW, column=14).value == "Salary"
    assert sheet.cell(row=SPLIT_PARENT_ROW, column=15).value == "Pay"
    assert sheet.cell(row=SPLIT_PARENT_ROW, column=16).value == "Card"
    assert sheet.cell(row=FIRST_SPLIT_ROW, column=6).value == 1750.0
    assert sheet.cell(row=FIRST_SPLIT_ROW, column=14).value == "Salary"
    assert sheet.cell(row=FIRST_SPLIT_ROW, column=15).value == "Pay"
    assert sheet.cell(row=FIRST_SPLIT_ROW, column=16).value == "Card"
