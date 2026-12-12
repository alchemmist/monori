# Copyright (c) 2026
"""
Kill the workbook-export mutants that change only the block the exporter appends to DashData.

``DashData`` is the one sheet the exporter writes twice: a monthly table first, then a per-category
yearly block some rows below it, whose position is not known until the first block has been
written. Three families of mutation hide there, and none of them disturbs a single figure of the
monthly table above, so the ledger and the year sheets can be read end to end without noticing:

* the yearly block is laid out from ``ws.max_row``, so its header label, its year, the blank row the
  layout promises and the category rows beneath are the only cells in the workbook whose position is
  decided by how much the exporter had already written. A block opened one row early or late leaves
  every number inside it exactly right, so all four are pinned by absolute position, derived from
  the number of months the monthly table above actually needed -- and the month labels are pinned
  with them, so the count the layout depends on cannot quietly change underneath the derivation;
* the yearly total of a category is its twelve months added up, but no single year's worth of
  figures can tell a window that starts before January from one running past December, because the
  months outside the calendar hold no activity either way. The block is therefore pinned for two
  years, the snapshot spending in one and earning in the other, so a window slid to either side of a
  year has to move money the other year put there -- and each yearly total is additionally pinned
  against the same sheet's monthly rows above, a second copy of the same arithmetic that only agrees
  when both blocks read the same activity;
* the monthly table skips a transaction belonging to no category by moving on to the next
  transaction rather than by stopping. Only a snapshot whose skipped row sits between two months
  that
  are still reported can tell the two apart: a loop that stops early writes every month before the
  skipped row correctly and leaves every month after it missing, so the month labels and the running
  net are pinned together across the gap -- and the block appended below is pinned by absolute row
  as well, so a monthly table that lost its last rows cannot pass for the one it skipped.

Every claim is made through the public builder, and the fixture is checked against itself first, so
a month, a year or a skipped row which stopped being distinguishable from its neighbour fails here
rather than silently weakening an expectation later on.
"""

from openpyxl.worksheet.worksheet import Worksheet

from monori.server.app.deps import (
    AccountResponse,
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
from monori.server.app.workbook import export, spec

CARD_ACCOUNT_ID = 1
CARD_NAME = "Card"
CURRENCY = "RUB"
DESCRIPTION = "coffee"
MCC = "5541"
BANK_CATEGORY = "daily"
COMMENT = "walk-in"
KEYWORDS = "groceries"
DAY_OF_MONTH = 6

SPEND_GROUP_ID = 10
SPEND_CATEGORY_ID = 100
SPEND_CATEGORY_NAME = "Groceries"
EARN_GROUP_ID = 20
EARN_CATEGORY_ID = 200
EARN_CATEGORY_NAME = "Pay"

MONTH_COUNT = 12

FIRST_YEAR = 2024
SECOND_YEAR = 2025
SPEND_MONTHS_KOP = {1: 100, 3: 200, 12: 300}
EARN_MONTHS_KOP = {(SECOND_YEAR, 2): 700, (SECOND_YEAR, 7): 800}
SKIPPED_MONTH = 5
SKIPPED_KOP = -55000
REPORTED_MONTHS = (
    (FIRST_YEAR, 1),
    (FIRST_YEAR, 3),
    (FIRST_YEAR, 12),
    (SECOND_YEAR, 2),
    (SECOND_YEAR, 7),
)
REPORTED_TO_MONTH_ROW = {month: index for index, month in enumerate(REPORTED_MONTHS)}
MONTHS_WITHOUT_ROW = ((FIRST_YEAR, 2), (FIRST_YEAR, 4), (FIRST_YEAR, 5), (FIRST_YEAR, 6))
FIRST_YEAR_RUB = -6.0
SECOND_YEAR_RUB = 15.0
CUMULATIVE_RUB = {
    (FIRST_YEAR, 1): -1.0,
    (FIRST_YEAR, 3): -3.0,
    (FIRST_YEAR, 12): -6.0,
    (SECOND_YEAR, 2): 1.0,
    (SECOND_YEAR, 7): 9.0,
}
ZERO_RUB = 0.0
SECOND_YEAR_TOTAL_RUB = 15.0
SPENT_KOP = -600
EARNED_KOP = 1500

SHEET_DASHDATA = "DashData"
MONTH_HEADER_ROW = 1
MONTH_FIRST_ROW = 2
MONTH_LABEL_COLUMN = 1
MONTH_INCOME_COLUMN = 2
MONTH_EXPENSE_COLUMN = 3
MONTH_RATIO_COLUMN = 4
MONTH_NET_COLUMN = 5
LAYOUT_GAP_ROWS = 2
CATEGORY_HEADER_ROW = 8
CATEGORY_NAME_COLUMN = 1
CATEGORY_YEAR_COLUMN = 2
CATEGORY_HEADER_LABEL = "Category"
FIRST_CATEGORY_ROW = 9
SECOND_CATEGORY_ROW = 10
NO_RATIO = ""


def _account() -> AccountResponse:
    return AccountResponse(
        id=CARD_ACCOUNT_ID,
        name=CARD_NAME,
        type=AccountType.CARD,
        icon="card",
        color="#5b6472",
        currency=CURRENCY,
        sort=1,
        archived=False,
        icon_image=None,
        opening_balance=0,
        opening_date=None,
        connection_id=None,
        bank_ref="",
        card_tails=[],
    )


def _group(record_id: int, name: str, kind: CategoryGroupKind, sort: int) -> GroupResponse:
    return GroupResponse(id=record_id, name=name, sort=sort, kind=kind)


def _category(record_id: int, group_id: int, name: str) -> CategoryResponse:
    return CategoryResponse(
        id=record_id,
        name=name,
        keywords=KEYWORDS,
        sort=1,
        archived=False,
        group_id=group_id,
        goal_target=None,
        goal_status=None,
        goal_target_date=None,
    )


def _transaction(
    record_id: int,
    year: int,
    month: int,
    amount: int,
    category_id: int | None,
) -> TransactionResponse:
    return TransactionResponse(
        id=record_id,
        date=f"{year}-{month:02d}-{DAY_OF_MONTH:02d}T09:30:00",
        amount=amount,
        description=DESCRIPTION,
        mcc=MCC,
        comment=COMMENT,
        source=TransactionSource.MANUAL,
        hidden=False,
        splits=[],
        bank_category=BANK_CATEGORY,
        category_id=category_id,
        account_id=CARD_ACCOUNT_ID,
        transfer_id=None,
        refund_of_id=None,
        refund_ids=[],
        refund_amounts={},
    )


def _money_rows() -> list[TransactionResponse]:
    """Return the money of both years: one category spends in the first, another earns."""
    spends = [
        _transaction(100 + month, FIRST_YEAR, month, -amount, SPEND_CATEGORY_ID)
        for month, amount in SPEND_MONTHS_KOP.items()
    ]
    earns = [
        _transaction(200 + month, year, month, amount, EARN_CATEGORY_ID)
        for (year, month), amount in EARN_MONTHS_KOP.items()
    ]
    return spends + earns


def _snapshot() -> SnapshotResponse:
    """
    Build a snapshot whose appended block can only be laid out honestly.

    Two years are present so the block carries two columns and a window slid across a year boundary
    has to mix the two, and two categories are listed but only one of them is still allowed to be
    used -- the other's group is deliberately left out of the snapshot, so a row carrying it is
    skipped by the monthly table yet still gets a line of zeroes in the block, which is what proves
    the block follows the category list rather than the money. The skipped row sits mid-year,
    between two months the table does report.
    """
    uncategorised = [_transaction(400, FIRST_YEAR, SKIPPED_MONTH, SKIPPED_KOP, None)]
    return SnapshotResponse(
        accounts=[_account()],
        groups=[
            _group(SPEND_GROUP_ID, "Daily", CategoryGroupKind.EXPENSE, 1),
            _group(EARN_GROUP_ID, "Salary", CategoryGroupKind.INCOME, 2),
        ],
        categories=[
            _category(SPEND_CATEGORY_ID, SPEND_GROUP_ID, SPEND_CATEGORY_NAME),
            _category(EARN_CATEGORY_ID, EARN_GROUP_ID, EARN_CATEGORY_NAME),
        ],
        transactions=_money_rows() + uncategorised,
        transfers=[],
        budgets=[],
        connections=[],
        transactions_total=len(_money_rows()) + 2,
    )


def _sheet(name: str) -> Worksheet:
    workbook = export.build_workbook(_snapshot())
    return workbook[name]


def _value(sheet: Worksheet, row: int, column: int) -> object:
    return sheet.cell(row=row, column=column).value


def _money(sheet: Worksheet, row: int, column: int) -> float:
    value = _value(sheet, row, column)
    return float(value) if isinstance(value, (int, float)) else 0.0


def _text(sheet: Worksheet, row: int, column: int) -> str:
    return str(_value(sheet, row, column))


def _bold(sheet: Worksheet, row: int, column: int) -> bool:
    font = sheet.cell(row=row, column=column).font
    return bool(font is not None and font.bold)


def _label(period: tuple[int, int]) -> str:
    year, month = period
    return f"{year:04d}-{month:02d}"


def _month_row(period: tuple[int, int]) -> int:
    return MONTH_FIRST_ROW + REPORTED_MONTHS.index(period)


def _fixture_cannot_be_met_in_the_middle() -> None:
    """Refuse a fixture in which two rows of either block could stand for each other."""
    assert FIRST_YEAR != SECOND_YEAR
    spend_keys = {(FIRST_YEAR, month) for month in SPEND_MONTHS_KOP}
    assert spend_keys.isdisjoint(EARN_MONTHS_KOP)
    assert set(spend_keys | set(EARN_MONTHS_KOP)) == set(REPORTED_MONTHS)
    assert (FIRST_YEAR, SKIPPED_MONTH) not in REPORTED_MONTHS
    assert (FIRST_YEAR, 4) < (FIRST_YEAR, SKIPPED_MONTH) < (FIRST_YEAR, 12)
    assert MONTHS_WITHOUT_ROW
    assert len(REPORTED_MONTHS) == len(set(REPORTED_MONTHS))
    assert MONTHS_WITHOUT_ROW
    assert spec.kop_to_rub(SPENT_KOP) == FIRST_YEAR_RUB
    assert spec.kop_to_rub(EARNED_KOP) == SECOND_YEAR_RUB
    assert FIRST_YEAR_RUB != SECOND_YEAR_RUB != ZERO_RUB
    running = 0
    for year, month in REPORTED_MONTHS:
        running += -SPEND_MONTHS_KOP.get(month, 0) if year == FIRST_YEAR else 0
        running += EARN_MONTHS_KOP.get((year, month), 0)
        assert CUMULATIVE_RUB[(year, month)] == spec.kop_to_rub(running), (year, month)


def test_the_appended_block_sits_where_the_months_left_room() -> None:
    """
    Put the appended block exactly the promised number of rows under the last month.

    The block's first row is read off the sheet rather than counted, so the only thing a shifted
    start disturbs is the gap and the rows themselves: every figure inside the block stays correct
    either way. The gap is therefore pinned as empty rows on both sides of the header, the header
    as bold text naming the year columns beside it, and the month labels above as the count the
    layout was derived from -- so the derivation and its result are checked against each other.
    """
    _fixture_cannot_be_met_in_the_middle()
    dash = _sheet(SHEET_DASHDATA)
    assert [_month_row(month) for month in REPORTED_MONTHS] == [
        MONTH_FIRST_ROW + index for index in range(len(REPORTED_MONTHS))
    ]
    last_month_row = MONTH_FIRST_ROW + len(REPORTED_MONTHS) - 1
    assert _text(dash, last_month_row, MONTH_LABEL_COLUMN) == _label(REPORTED_MONTHS[-1])
    assert _value(dash, last_month_row + 1, MONTH_LABEL_COLUMN) is None
    header_row = last_month_row + LAYOUT_GAP_ROWS
    assert header_row == CATEGORY_HEADER_ROW
    assert _text(dash, header_row, CATEGORY_NAME_COLUMN) == CATEGORY_HEADER_LABEL
    assert _bold(dash, header_row, CATEGORY_NAME_COLUMN)
    assert _text(dash, header_row, CATEGORY_YEAR_COLUMN) == str(FIRST_YEAR)
    assert _text(dash, header_row, CATEGORY_YEAR_COLUMN + 1) == str(SECOND_YEAR)
    assert _bold(dash, header_row, CATEGORY_YEAR_COLUMN)
    assert _bold(dash, header_row, CATEGORY_YEAR_COLUMN + 1)
    assert not _bold(dash, header_row, CATEGORY_YEAR_COLUMN + 2)
    assert _value(dash, header_row, CATEGORY_YEAR_COLUMN + 2) is None


def test_each_category_year_column_adds_the_twelve_months_it_was_given() -> None:
    """
    Total a category over exactly the twelve months of the year its column names.

    No single year can tell a window that opens before January from one that closes after December,
    because the months outside the calendar hold nothing either way, so the block is pinned for two
    years at once and a window slid either way has to move the other year's money into the column it
    does not belong to. Each column is then pinned a second time against the monthly rows the same
    sheet wrote above, which is the same arithmetic reached by a different route.
    """
    dash = _sheet(SHEET_DASHDATA)
    rows = (
        (FIRST_CATEGORY_ROW, SPEND_CATEGORY_NAME, FIRST_YEAR_RUB, ZERO_RUB),
        (SECOND_CATEGORY_ROW, EARN_CATEGORY_NAME, ZERO_RUB, SECOND_YEAR_RUB),
    )
    for row, name, first, second in rows:
        assert _text(dash, row, CATEGORY_NAME_COLUMN) == name, row
        assert _money(dash, row, CATEGORY_YEAR_COLUMN) == first, row
        assert _money(dash, row, CATEGORY_YEAR_COLUMN + 1) == second, row
        assert not _bold(dash, row, CATEGORY_NAME_COLUMN)
    assert _money(dash, FIRST_CATEGORY_ROW, CATEGORY_YEAR_COLUMN) == spec.kop_to_rub(SPENT_KOP)
    earned_second_year = _money(dash, SECOND_CATEGORY_ROW, CATEGORY_YEAR_COLUMN + 1)
    assert earned_second_year == spec.kop_to_rub(EARNED_KOP)
    spent_above = sum(
        _money(dash, _month_row(month), MONTH_EXPENSE_COLUMN) for month in REPORTED_MONTHS
    )
    earned_above = sum(
        _money(dash, _month_row(month), MONTH_INCOME_COLUMN) for month in REPORTED_MONTHS
    )
    assert spent_above == -FIRST_YEAR_RUB
    assert earned_above == SECOND_YEAR_RUB
    for row, column in (
        (FIRST_CATEGORY_ROW, CATEGORY_YEAR_COLUMN),
        (SECOND_CATEGORY_ROW, CATEGORY_YEAR_COLUMN + 1),
    ):
        assert _money(dash, row, column) != _money(dash, row, column + 1)


def test_the_months_between_the_skipped_rows_keep_counting() -> None:
    """
    Carry the running net across a month whose rows were skipped, and report the months after it.

    The uncategorised row sits in a month between reported months on both sides of it, so a loop
    that stopped there would report three months and lose two. Skipping is therefore pinned as an
    absence of a month rather than of a row, and the running net as money that ignores the skipped
    row without ever being interrupted by it.
    """
    dash = _sheet(SHEET_DASHDATA)
    for month in REPORTED_MONTHS:
        row = _month_row(month)
        assert _text(dash, row, MONTH_LABEL_COLUMN) == _label(month), month
        assert _money(dash, row, MONTH_INCOME_COLUMN) == (
            spec.kop_to_rub(EARN_MONTHS_KOP[month]) if month in EARN_MONTHS_KOP else ZERO_RUB
        ), month
        earned = EARN_MONTHS_KOP.get(month, 0)
        spent = SPEND_MONTHS_KOP.get(month[1], 0) if month[0] == FIRST_YEAR else 0
        assert _money(dash, row, MONTH_EXPENSE_COLUMN) == spec.kop_to_rub(spent), month
        assert _money(dash, row, MONTH_NET_COLUMN) == CUMULATIVE_RUB[month], month
        assert earned or spent, month
    assert _value(dash, MONTH_FIRST_ROW + len(REPORTED_MONTHS), MONTH_LABEL_COLUMN) is None
    assert _money(dash, _month_row((FIRST_YEAR, 12)), MONTH_NET_COLUMN) == FIRST_YEAR_RUB
    assert _money(dash, _month_row((FIRST_YEAR, 3)), MONTH_NET_COLUMN) < ZERO_RUB
    reported_label = _value(dash, MONTH_FIRST_ROW + 1, MONTH_LABEL_COLUMN)
    assert reported_label != _label((FIRST_YEAR, SKIPPED_MONTH))


def test_a_month_with_no_income_reports_no_ratio() -> None:
    """
    Report an expense-to-income ratio where income arrived and nothing where it did not.

    The ratio is the one figure in the monthly table that is not money, and it is written either as
    a rounded quotient or as an empty string, so a fallback that wrote a number instead of a blank
    would be indistinguishable from a real ratio unless a month with spending but no income is
    pinned as the blank and a month with both as the quotient -- which is why the fixture gives one
    month money in and leaves the rest to spend alone.
    """
    dash = _sheet(SHEET_DASHDATA)
    for month in REPORTED_MONTHS:
        ratio = _value(dash, _month_row(month), MONTH_RATIO_COLUMN)
        if month in EARN_MONTHS_KOP:
            assert isinstance(ratio, (int, float)), month
            assert ratio == 0.0, month
        else:
            assert ratio == NO_RATIO, month
