# Copyright (c) 2026
"""
Kill the workbook-export mutants that change no figure, no row and no column index.

The value tests read the workbook the way a spreadsheet reader would and the geometry
tests read its row and column offsets, so what survives both is a mutation that keeps
every number and every position. Six families do, and each needs its own kind of
pressure:

* a frozen header written as ``a2`` rather than ``A2``, or anchored one cell away,
  reads back as a frozen header all the same, so the pane has to be pinned as the split
  it installs rather than as the string that produced it;
* a band whose font assignment is dropped keeps its colour and its values, and the
  style table then hands the reader the workbook's default font, so the font objects
  themselves have to be pinned cell by cell;
* the month header row holds twelve labels and the sub-label row repeats the same three
  words twelve times, so a name written into the wrong row or a triple written once per
  month is invisible to a reader who checks each label on its own row -- both rows have
  to be read as whole grids;
* a month whose column triple is shifted by one still puts money somewhere, so the
  months have to be pinned as overlapping triples whose balances carry over;
* a split part that loses the account of its container still reports the right money,
  because the account label is the one column that carries it.

The fixture is built so nothing can hide behind a lucky figure: three expenses share one
category and one month at three different amounts, a fourth expense of its own category
falls in the month after a month with no money at all, the income sits between them, and
two budgets cover two different months of the crowded category. Everything is asserted
through the public builder.
"""

import io

import pytest
from openpyxl import load_workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.workbook.workbook import Workbook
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

CARD_ACCOUNT_ID = 1
EUR_ACCOUNT_ID = 2
SHOP_ACCOUNT_ID = 3
UNKNOWN_ACCOUNT_ID = 99
FOOD_GROUP_ID = 10
SALARY_GROUP_ID = 20
SHOP_GROUP_ID = 30
FOOD_CATEGORY_ID = 100
SALARY_CATEGORY_ID = 200
SHOP_CATEGORY_ID = 300
DANGLING_CATEGORY_ID = 777
GHOST_GROUP_ID = 60
SPLIT_CONTAINER_ID = 700
FIRST_SPLIT_PART_ID = 701
CARD_LABEL = "Card"
EUR_LABEL = "Eur"
SHOP_LABEL = "Shop"
GROCERIES_LABEL = "Groceries"
PAY_LABEL = "Pay"
OFFICES_LABEL = "Offices"
SPLIT_COMMENT = "shared grocery run"
RUB = "RUB"
EUR = "EUR"
RUB_SYMBOL = "₽"
EUR_SYMBOL = "€"
FOOD_LABEL = "Food"
SALARY_LABEL = "Salary"
GHOST_LABEL = "Numbered nothing"
SCENARIO_YEAR = 2024
SCENARIO_YEAR_NAME = "2024"
JANUARY = 1
FEBRUARY = 2
MARCH = 3
APRIL = 4
MONTH_STRIDE = 3
FIRST_MONTH_FIRST_COLUMN = 2
TOTAL_COLUMN = 38
AVERAGE_COLUMN = 39
GRID_LAST_COLUMN = 40
WRITTEN_LAST_COLUMN = 39
HEADER_ROW = 1
NO_SHEET_MESSAGE = "workbook has no active worksheet"
SUBLABEL_ROW = 2
SUMMARY_ROW = 3
FOOD_BAND_ROW = 4
FOOD_ROW = 5
BLANK_ROW = 6
SALARY_BAND_ROW = 7
SALARY_ROW = 8
OFFICES_BAND_ROW = 10
OFFICES_ROW = 11
LABEL_COLUMN = 1
MONTHLY_COLUMNS = (2, 3, 4, 5, 6, 7)
TOTALS_COLUMNS = (TOTAL_COLUMN, AVERAGE_COLUMN)
PINNED_COLUMNS = MONTHLY_COLUMNS + TOTALS_COLUMNS
DANGLING_CATEGORY_ROW = 7
UNKNOWN_ACCOUNT_ROW = 8
SPLIT_ROW = 9
EUR_INCOME_ROW = 11
CARD_REFERENCE_ROW = 5
AMOUNT_COLUMN = 6
CURRENCY_COLUMN = 7
DISPLAY_COLUMN = 8
GROUP_COLUMN = 14
CATEGORY_COLUMN = 15
ACCOUNT_COLUMN = 16
COMMENT_COLUMN = 17
EXPECTED_LABEL_WIDTH = 24.0
EXPECTED_MONTH_WIDTH = 11.0
HEADER_RGB = "FF3C464D"
SUMMARY_RGB = "FFEEF5E7"
GROUP_RGB = "FFE6F4FB"
CENTRED = "center"
NO_LABEL = ""
THIN_BORDER = "thin"
MONEY_FORMAT = "0.00"
PLAIN_FORMAT = "General"
FROZEN = "frozen"
MONTH_COLUMNS = tuple(2 + month * MONTH_STRIDE for month in range(len(spec.MONTHS)))
BALANCE_COLUMNS = tuple(column + 2 for column in MONTH_COLUMNS)


def _account(record_id: int, name: str, currency: str) -> AccountResponse:
    """
    Build a card account whose currency is what the ledger prints beside an amount.
    """
    return AccountResponse(
        id=record_id,
        name=name,
        type=AccountType.CARD,
        icon="card",
        color="#5b6472",
        currency=currency,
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
    record_id: int,
    when: str,
    amount: int,
    category_id: int | None,
    account_id: int = CARD_ACCOUNT_ID,
) -> TransactionResponse:
    """
    Build a transaction with no transfer link and, by default, no split parts.
    """
    return TransactionResponse(
        id=record_id,
        date=when,
        amount=amount,
        currency=RUB,
        base_amount=amount,
        account_amount=amount,
        description="coffee",
        mcc="5541",
        comment="walk-in",
        source=TransactionSource.MANUAL,
        hidden=False,
        splits=[],
        bank_category="daily",
        category_id=category_id,
        account_id=account_id,
        transfer_id=None,
        refund_of_id=None,
        refund_ids=[],
        refund_amounts={},
    )


def _snapshot(*, mixed: bool = False) -> SnapshotResponse:
    """
    Build a ledger in which categories, months and accounts each repeat or repeat nothing.

    Three expenses share the food category and January at three different amounts, so a
    January total can only be right by adding and no single figure can stand in for the
    sum; the offices category has no money in February but 222.00 in March, so the row
    holds a gap a shifted column would fill; the salary income sits between the two
    expense months so that all three balances differ; one row carries a category no
    category owns and another an account no account owns, so a blank identity comes from
    a default rather than from data; and the container's only part and the euro income
    that follows it share one account and carry different money, so neither row can stand
    in for the other.
    """
    euro_currency = EUR if mixed else RUB
    euro_income = _transaction(
        9, "2024-02-27", 10000, SALARY_CATEGORY_ID, account_id=EUR_ACCOUNT_ID
    )
    euro_income.currency = euro_currency
    split_amount = -29000 if mixed else -28000
    return SnapshotResponse(
        accounts=[
            _account(CARD_ACCOUNT_ID, CARD_LABEL, RUB),
            _account(EUR_ACCOUNT_ID, EUR_LABEL, euro_currency),
            _account(SHOP_ACCOUNT_ID, SHOP_LABEL, RUB),
        ],
        groups=[
            _group(FOOD_GROUP_ID, FOOD_LABEL, CategoryGroupKind.EXPENSE),
            _group(SALARY_GROUP_ID, SALARY_LABEL, CategoryGroupKind.INCOME),
            _group(SHOP_GROUP_ID, OFFICES_LABEL, CategoryGroupKind.EXPENSE),
        ],
        categories=[
            _category(FOOD_CATEGORY_ID, FOOD_GROUP_ID, GROCERIES_LABEL),
            _category(SALARY_CATEGORY_ID, SALARY_GROUP_ID, PAY_LABEL),
            _category(SHOP_CATEGORY_ID, SHOP_GROUP_ID, OFFICES_LABEL),
        ],
        transactions=[
            _transaction(1, "2024-01-04", -15000, FOOD_CATEGORY_ID),
            _transaction(2, "2024-01-09", -6000, FOOD_CATEGORY_ID),
            _transaction(3, "2024-01-21", -28000, FOOD_CATEGORY_ID),
            _transaction(4, "2024-03-05", -22200, SHOP_CATEGORY_ID),
            _transaction(5, "2024-02-02", 90000, SALARY_CATEGORY_ID),
            _transaction(6, "2024-02-06", -28000, DANGLING_CATEGORY_ID),
            _transaction(7, "2024-01-10", 7000, FOOD_CATEGORY_ID, account_id=UNKNOWN_ACCOUNT_ID),
            TransactionResponse(
                id=SPLIT_CONTAINER_ID,
                date="2024-02-18",
                amount=split_amount,
                currency=euro_currency,
                base_amount=split_amount,
                account_amount=split_amount,
                description="coffee split",
                mcc="5541",
                comment="split container",
                source=TransactionSource.MANUAL,
                hidden=False,
                splits=[
                    SplitResponse(
                        id=FIRST_SPLIT_PART_ID,
                        amount=-28000 if mixed else -27000,
                        comment=SPLIT_COMMENT,
                        category_id=FOOD_CATEGORY_ID,
                    ),
                    SplitResponse(
                        id=FIRST_SPLIT_PART_ID + 1,
                        amount=-1000,
                        comment="",
                        category_id=FOOD_CATEGORY_ID,
                    ),
                ],
                bank_category="daily",
                category_id=None,
                account_id=EUR_ACCOUNT_ID,
                transfer_id=None,
                refund_of_id=None,
                refund_ids=[],
                refund_amounts={},
            ),
            euro_income,
        ],
        transfers=[],
        budgets=[
            BudgetResponse(
                year=SCENARIO_YEAR,
                month=JANUARY,
                amount=30000,
                category_id=FOOD_CATEGORY_ID,
            ),
            BudgetResponse(
                year=SCENARIO_YEAR,
                month=APRIL,
                amount=20000,
                category_id=FOOD_CATEGORY_ID,
            ),
        ],
        connections=[],
        base_currency=RUB,
        rates=[],
        transactions_total=9,
    )


def _empty_snapshot() -> SnapshotResponse:
    """
    Return the same accounts, groups and categories with every record of money removed.

    With no transaction and no budget there is no year to summarise, so no year sheet is built and
    the sheets the exporter creates whatever the ledger holds stand alone in the catalog.
    """
    full = _snapshot()
    return SnapshotResponse(
        accounts=full.accounts,
        groups=full.groups,
        categories=full.categories,
        transactions=[],
        transfers=[],
        budgets=[],
        connections=[],
        base_currency=RUB,
        rates=[],
        transactions_total=0,
    )


def _reload(snap: SnapshotResponse) -> Workbook:
    """
    Return the workbook as a spreadsheet program reads it back from the saved file.

    openpyxl hands the anchor string of a frozen pane back exactly as it was written and
    answers ``cell.font`` with the workbook's default font for a cell that was never
    styled, so neither the spelling of an anchor nor a dropped font assignment shows up in
    the object the builder returned; the saved file is what a reader opens, and reading it
    back turns both into the split and the font that actually reach the screen.
    """
    stream = io.BytesIO()
    export.build_workbook(snap).save(stream)
    stream.seek(0)
    return load_workbook(stream)


def _pane(sheet: Worksheet) -> tuple[str, float | None, float | None]:
    """
    Return the split a frozen header installs, ignoring how its anchor was spelled.

    The anchor string comes back from the saved file exactly as it was written, so
    comparing it cannot tell one spelling of the same cell from another; the pane
    underneath records the rows and columns it splits, which is what decides how much of
    the sheet a reader keeps on screen.
    """
    pane = sheet.sheet_view.pane
    assert pane is not None
    assert pane.state is not None
    return (pane.state, pane.xSplit, pane.ySplit)


def _row(sheet: Worksheet, row: int, last_column: int) -> list[str | float | int | None]:
    """
    Return one row as the whole grid of values a reader scrolling by would see.
    """
    return [sheet.cell(row=row, column=column).value for column in range(1, last_column + 1)]


def _cells(sheet: Worksheet, row: int, columns: tuple[int, ...]) -> list[str | float | int | None]:
    """
    Return the figures of one row at the given columns, in column order.
    """
    return [sheet.cell(row=row, column=column).value for column in columns]


def test_year_sheet_freeze_splits_both_header_rows_from_the_label_column() -> None:
    """
    Freeze the year grid below its two header rows and right of the labels.

    One anchor spelling installs the very same split and only shows up in the anchor
    string, while a freeze that slipped one row down still claims a frozen pane and keeps
    three rows and no column on screen.
    """
    year = export.build_workbook(_snapshot())[SCENARIO_YEAR_NAME]

    assert year.freeze_panes == "B3"
    state, x_split, y_split = _pane(year)
    assert state == FROZEN
    assert x_split == 1.0
    assert y_split == 2.0


def test_every_single_header_sheet_freezes_exactly_that_row() -> None:
    """
    Freeze one header row on each of the three sheets that has a single header.

    All three share the rule, and an anchor on the header row itself would freeze nothing
    while still reporting a pane; an anchor one column right would take the month labels
    off screen along with the figures.
    """
    workbook = export.build_workbook(_snapshot())

    for name in (spec.SHEET_CATEGORIES, spec.SHEET_TRANSACTIONS, spec.SHEET_DASHDATA):
        sheet = workbook[name]
        assert sheet.freeze_panes == "A2"
        state, x_split, y_split = _pane(sheet)
        assert state == FROZEN
        assert x_split is None
        assert y_split == 1.0


def test_month_header_row_holds_nothing_but_the_twelve_names_and_the_two_tallies() -> None:
    """
    Read the month header row as a whole grid rather than twelve labels one by one.

    The sub-label row repeats the word "Outflows" twelve times over, so a month name
    written into it keeps every name the geometry test looks for where it expects them and
    shows up only as a header row short one month and long one label.
    """
    year = export.build_workbook(_snapshot())[SCENARIO_YEAR_NAME]

    header = _row(year, HEADER_ROW, WRITTEN_LAST_COLUMN)
    assert header[0] is None
    assert [header[column - 1] for column in MONTH_COLUMNS] == spec.MONTHS
    assert header[TOTAL_COLUMN - 1] == "Total"
    assert header[AVERAGE_COLUMN - 1] == "Average"
    assert [
        column for column in range(1, WRITTEN_LAST_COLUMN + 1) if header[column - 1] is not None
    ] == [*MONTH_COLUMNS, TOTAL_COLUMN, AVERAGE_COLUMN]


def test_sub_label_row_repeats_the_triple_and_stays_silent_over_the_tallies() -> None:
    """
    Repeat the triple under every month and keep the tally columns unlabelled.

    Dropping the inner counter writes "Budgeted" once per month and leaves the other two
    columns of every month blank, and widening the row over the tallies invents labels for
    columns that only ever hold figures.
    """
    year = export.build_workbook(_snapshot())[SCENARIO_YEAR_NAME]

    sublabels = _row(year, SUBLABEL_ROW, WRITTEN_LAST_COLUMN)
    assert sublabels[0] is None
    assert sublabels[FIRST_MONTH_FIRST_COLUMN - 1 : TOTAL_COLUMN - 1] == list(
        spec.MONTH_COLS
    ) * len(spec.MONTHS)
    assert sublabels[TOTAL_COLUMN - 1] is None
    assert sublabels[AVERAGE_COLUMN - 1] is None


def test_every_month_band_is_centred_and_nothing_else_in_either_header_row_is() -> None:
    """
    Centre the first cell of all twelve merged month bands and nothing else.

    A centring written once per month instead of once per band leaves eleven month names
    flush left; a centring that reaches the sub-label row or the two tally columns shows
    up as a thirteenth centred cell, while every figure of the band stays put.
    """
    year = export.build_workbook(_snapshot())[SCENARIO_YEAR_NAME]

    centred = {
        (row, column)
        for row in (HEADER_ROW, SUBLABEL_ROW)
        for column in range(1, GRID_LAST_COLUMN + 1)
        if year.cell(row=row, column=column).alignment.horizontal is not None
    }
    assert centred == {(HEADER_ROW, column) for column in MONTH_COLUMNS}
    assert (
        year.cell(row=HEADER_ROW, column=FIRST_MONTH_FIRST_COLUMN).alignment.horizontal == CENTRED
    )


def test_both_header_rows_are_banded_and_every_label_under_them_is_plain() -> None:
    """
    Band the two header rows over the whole grid and leave every label under them plain.

    Dropping a font assignment keeps the band colour and every value, and the style table
    then answers with the workbook's default font, so the bands have to be pinned against
    the font objects the module exports cell by cell, and the rows under them pinned as
    plainly as the untouched column beside them.
    """
    year = _reload(_snapshot())[SCENARIO_YEAR_NAME]

    assert year.cell(row=HEADER_ROW, column=LABEL_COLUMN).font == export.HEADER_FONT
    assert year.cell(row=HEADER_ROW, column=AVERAGE_COLUMN).font == export.HEADER_FONT
    assert year.cell(row=SUBLABEL_ROW, column=LABEL_COLUMN).font == export.HEADER_FONT
    assert year.cell(row=SUBLABEL_ROW, column=AVERAGE_COLUMN).font == export.HEADER_FONT
    assert year.cell(row=HEADER_ROW, column=LABEL_COLUMN).fill.fgColor.rgb == HEADER_RGB
    assert year.cell(row=SUBLABEL_ROW, column=AVERAGE_COLUMN).fill.fgColor.rgb == HEADER_RGB
    for band_row in (FOOD_BAND_ROW, SALARY_BAND_ROW):
        assert year.cell(row=band_row, column=LABEL_COLUMN).font != export.HEADER_FONT
    for row in (FOOD_ROW, SALARY_ROW):
        assert year.cell(row=row, column=LABEL_COLUMN).font != export.HEADER_FONT
        assert year.cell(row=row, column=LABEL_COLUMN).font.b is False
    assert year.cell(row=SUBLABEL_ROW, column=GRID_LAST_COLUMN).fill.patternType is None
    assert year.cell(row=HEADER_ROW, column=AVERAGE_COLUMN).fill.fgColor.rgb == HEADER_RGB
    assert year.cell(row=HEADER_ROW, column=GRID_LAST_COLUMN).fill.patternType is None


def test_the_summary_band_paints_the_average_and_stops_one_column_short() -> None:
    """
    Band the summary row over exactly the label plus the money columns.

    The band's width is the one property of that row no figure reflects: one column short
    leaves the average unpainted, and one column wide paints a column no other row of the
    sheet ever touches.
    """
    year = _reload(_snapshot())[SCENARIO_YEAR_NAME]

    assert year.cell(row=SUMMARY_ROW, column=LABEL_COLUMN).fill.fgColor.rgb == SUMMARY_RGB
    assert year.cell(row=SUMMARY_ROW, column=AVERAGE_COLUMN).fill.fgColor.rgb == SUMMARY_RGB
    assert year.cell(row=SUMMARY_ROW, column=GRID_LAST_COLUMN).fill.patternType is None
    assert year.cell(row=SUMMARY_ROW, column=GRID_LAST_COLUMN).font != export.SUMMARY_FONT


def test_every_summary_balance_is_negative_and_no_other_cell_of_the_row_is() -> None:
    """
    Colour the running balances red and leave the budgets, outflows and tallies plain.

    Every month of the scenario ends in the red, so a balance font applied to the whole
    band cannot be told from one applied to the balances alone by reading a colour: the
    budget column, the outflow column and both tallies have to stay the band's own font
    while all twelve balances carry the negative one.
    """
    year = _reload(_snapshot())[SCENARIO_YEAR_NAME]

    assert year.cell(row=SUMMARY_ROW, column=LABEL_COLUMN).font == export.SUMMARY_FONT
    for column in MONTH_COLUMNS:
        assert year.cell(row=SUMMARY_ROW, column=column + 1).font == export.SUMMARY_FONT
    for column in BALANCE_COLUMNS:
        assert year.cell(row=SUMMARY_ROW, column=column).font == export.NEGATIVE_FONT
    assert year.cell(row=SUMMARY_ROW, column=TOTAL_COLUMN).font == export.SUMMARY_FONT
    assert year.cell(row=SUMMARY_ROW, column=AVERAGE_COLUMN).font == export.SUMMARY_FONT


def test_the_money_of_the_summary_row_is_formatted_and_the_labels_are_not() -> None:
    """
    Format every figure of the summary row as money and leave its label alone.

    The figures of that row read the same with or without the format, and only the format
    string itself tells a row of money from a row of free text; a format written beside
    the label instead of beside a figure shows up the same way.
    """
    year = export.build_workbook(_snapshot())[SCENARIO_YEAR_NAME]

    assert year.cell(row=SUMMARY_ROW, column=LABEL_COLUMN).number_format == PLAIN_FORMAT
    for column in range(FIRST_MONTH_FIRST_COLUMN, AVERAGE_COLUMN + 1):
        assert year.cell(row=SUMMARY_ROW, column=column).number_format == MONEY_FORMAT


def test_group_bands_are_bold_over_the_money_and_leave_the_last_column_alone() -> None:
    """
    Bold the group band across the grid without letting it spill one column further.

    A band that loses its font keeps its colour and reads as a heading that is no longer a
    heading; a band that overshoots paints and bolds a column the rows above and below it
    leave bare, and a band one column short stops before the average.
    """
    year = _reload(_snapshot())[SCENARIO_YEAR_NAME]

    for band_row in (FOOD_BAND_ROW, SALARY_BAND_ROW, OFFICES_BAND_ROW):
        assert year.cell(row=band_row, column=LABEL_COLUMN).font == export.BOLD
        assert year.cell(row=band_row, column=AVERAGE_COLUMN).font == export.BOLD
        assert year.cell(row=band_row, column=AVERAGE_COLUMN).fill.fgColor.rgb == GROUP_RGB
        assert year.cell(row=band_row, column=GRID_LAST_COLUMN).fill.patternType is None
        assert year.cell(row=band_row, column=GRID_LAST_COLUMN).font.b is False
    assert year.cell(row=FOOD_BAND_ROW, column=LABEL_COLUMN).value == spec.group_display(
        FOOD_LABEL, CategoryGroupKind.EXPENSE.value
    )


def test_category_rows_are_neither_bold_nor_banded() -> None:
    """
    Keep the category rows plain where the band above them is bold.

    A group band written one row down paints the first category and bolds its name, and
    the only figure that row holds is the category label itself, so the plain rows have to
    be pinned as plain against the band directly above each of them.
    """
    year = _reload(_snapshot())[SCENARIO_YEAR_NAME]

    for row, band_row in (
        (FOOD_ROW, FOOD_BAND_ROW),
        (SALARY_ROW, SALARY_BAND_ROW),
        (OFFICES_ROW, OFFICES_BAND_ROW),
    ):
        assert year.cell(row=row, column=LABEL_COLUMN).fill.patternType is None
        assert year.cell(row=row, column=LABEL_COLUMN).font.b is False
        assert year.cell(row=band_row, column=LABEL_COLUMN).font == export.BOLD
    assert year.cell(row=FOOD_ROW, column=LABEL_COLUMN).value == GROCERIES_LABEL


def test_label_and_every_money_column_up_to_the_average_are_sized() -> None:
    """
    Size the label column and all thirty-eight money columns, and stop at the average.

    The width table is the one part of the sheet a reader cannot rebuild from the figures:
    a label key under a different spelling sizes a column the sheet never uses, a shifted
    range leaves the average column at its default width, and a widened range sizes a
    column the sheet never writes to.
    """
    year = export.build_workbook(_snapshot())[SCENARIO_YEAR_NAME]

    widths = {letter: dimension.width for letter, dimension in year.column_dimensions.items()}
    assert widths["A"] == EXPECTED_LABEL_WIDTH
    money = [
        get_column_letter(column) for column in range(FIRST_MONTH_FIRST_COLUMN, AVERAGE_COLUMN + 1)
    ]
    assert [widths[letter] for letter in money] == [EXPECTED_MONTH_WIDTH] * len(money)
    assert len(widths) == AVERAGE_COLUMN
    assert get_column_letter(GRID_LAST_COLUMN) not in widths


def test_month_bands_merge_exactly_their_own_triple_in_the_order_of_the_year() -> None:
    """
    Merge each month's three columns, from January to December, and nothing wider.

    The merged ranges come back in the order they were installed rather than in column
    order, so a band built from a shifted column triple or from a month loop that stops
    early shows up here first; a band that swallowed the tally columns would merge a
    range no month owns.
    """
    year = export.build_workbook(_snapshot())[SCENARIO_YEAR_NAME]

    expected = [
        f"{get_column_letter(column)}1:{get_column_letter(column + 2)}1" for column in MONTH_COLUMNS
    ]
    assert sorted(str(region) for region in year.merged_cells.ranges) == sorted(expected)
    assert len(year.merged_cells.ranges) == len(spec.MONTHS)


def test_both_split_part_rows_keep_the_account_the_container_was_paid_on() -> None:
    """
    Carry the container's account onto the row its only part became.

    The part shares the food category with three card expenses, so the euro row can only
    be pinned by its currency, its account and its money together: a part that loses the
    account of its container prints no account, and one that picks up the transaction
    default prints the card instead.
    """
    sheet = export.build_workbook(_snapshot(mixed=True))[spec.SHEET_TRANSACTIONS]

    assert _cells(sheet, SPLIT_ROW, (AMOUNT_COLUMN, CURRENCY_COLUMN, DISPLAY_COLUMN)) == [
        -280.0,
        EUR,
        f"-280.00 {EUR_SYMBOL}",
    ]
    assert sheet.cell(row=SPLIT_ROW, column=ACCOUNT_COLUMN).value == EUR_LABEL
    assert sheet.cell(row=SPLIT_ROW, column=CATEGORY_COLUMN).value == GROCERIES_LABEL
    assert sheet.cell(row=SPLIT_ROW, column=COMMENT_COLUMN).value == SPLIT_COMMENT
    assert _cells(sheet, EUR_INCOME_ROW, (AMOUNT_COLUMN, CURRENCY_COLUMN, DISPLAY_COLUMN)) == [
        100.0,
        EUR,
        f"100.00 {EUR_SYMBOL}",
    ]
    assert sheet.cell(row=EUR_INCOME_ROW, column=ACCOUNT_COLUMN).value == EUR_LABEL
    assert _cells(sheet, CARD_REFERENCE_ROW, (AMOUNT_COLUMN, CURRENCY_COLUMN, DISPLAY_COLUMN)) == [
        -222.0,
        RUB,
        f"-222.00 {RUB_SYMBOL}",
    ]
    assert sheet.cell(row=CARD_REFERENCE_ROW, column=ACCOUNT_COLUMN).value == CARD_LABEL


def test_rows_with_nothing_to_name_print_nothing_rather_than_a_placeholder() -> None:
    """
    Leave the identity of an unknown category or account empty rather than filled in.

    One row carries a category id no category owns and another an account id no account
    owns, so both blanks come from a lookup default and not from data, and each can only
    be pinned against the same column of a row whose identity really was looked up.
    """
    sheet = export.build_workbook(_snapshot(mixed=True))[spec.SHEET_TRANSACTIONS]

    assert _cells(sheet, DANGLING_CATEGORY_ROW, (GROUP_COLUMN, CATEGORY_COLUMN)) == [
        NO_LABEL,
        NO_LABEL,
    ]
    assert sheet.cell(row=DANGLING_CATEGORY_ROW, column=ACCOUNT_COLUMN).value == CARD_LABEL
    assert _cells(sheet, UNKNOWN_ACCOUNT_ROW, (GROUP_COLUMN, CATEGORY_COLUMN)) == [
        FOOD_LABEL,
        GROCERIES_LABEL,
    ]
    assert sheet.cell(row=UNKNOWN_ACCOUNT_ROW, column=ACCOUNT_COLUMN).value == NO_LABEL
    assert sheet.cell(row=SPLIT_ROW, column=ACCOUNT_COLUMN).value == EUR_LABEL


def test_only_the_money_columns_of_the_ledger_carry_its_format_and_grid() -> None:
    """
    Format and rule the amount column alone, leaving currency and text columns plain.

    Every row of the ledger holds money, a currency code, a printed amount and three
    labels, so a format or a border that spread from the figures across the row would
    still leave the figures untouched; the amount column has to be pinned against the
    columns on either side of it.
    """
    sheet = _reload(_snapshot())[spec.SHEET_TRANSACTIONS]

    amount = sheet.cell(row=FOOD_ROW, column=AMOUNT_COLUMN)
    assert amount.number_format == MONEY_FORMAT
    assert amount.border.top.style == THIN_BORDER
    assert amount.border.bottom.style == THIN_BORDER
    assert sheet.cell(row=FOOD_ROW, column=AMOUNT_COLUMN).font == export.NUMBER_FONT
    for column in (CURRENCY_COLUMN, DISPLAY_COLUMN, GROUP_COLUMN, ACCOUNT_COLUMN, COMMENT_COLUMN):
        plain = sheet.cell(row=FOOD_ROW, column=column)
        assert plain.number_format == PLAIN_FORMAT
        assert plain.border.top.style is None
        assert sheet.cell(row=FOOD_ROW, column=column).font != export.NUMBER_FONT


def test_every_header_row_of_the_three_plain_sheets_is_banded_end_to_end() -> None:
    """
    Band all three header rows across every column they write and no further.

    The three sheets share one styling helper whose loop bounds differ with their headers,
    so a band that stops a column short or reaches a column the header never names keeps
    every label and only shows up as the last header cell left unpainted.
    """
    workbook = _reload(_snapshot())
    last_columns = {
        spec.SHEET_CATEGORIES: len(spec.CATEGORY_HEADERS),
        spec.SHEET_TRANSACTIONS: len(spec.TRANSACTION_HEADERS),
        spec.SHEET_DASHDATA: len(spec.DASH_HEADERS),
    }

    for name, last_column in last_columns.items():
        sheet = workbook[name]
        assert sheet.cell(row=HEADER_ROW, column=LABEL_COLUMN).font == export.HEADER_FONT
        assert sheet.cell(row=HEADER_ROW, column=last_column).font == export.HEADER_FONT
        assert sheet.cell(row=HEADER_ROW, column=last_column).fill.fgColor.rgb == HEADER_RGB
        assert sheet.cell(row=SUBLABEL_ROW, column=LABEL_COLUMN).font.b is False
        assert sheet.cell(row=SUBLABEL_ROW, column=last_column).fill.patternType is None


def test_the_sheet_that_cannot_be_made_says_so_in_the_words_the_caller_sees(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Report a workbook that hands back no first sheet in the sentence the caller reads.

    The workbook is built on openpyxl's own guarantee that a fresh one has an active sheet, so
    the guard runs on a path no snapshot reaches and can only be exercised by handing the builder
    a workbook whose first sheet was stripped away -- the seam is the builder's own import of the
    workbook class. What the guard contributes is the sentence it raises with, and both halves of
    it are pinned: that a runtime error arrives at all, and that it arrives carrying the words
    rather than a blank, a decorated or a shouted copy of them.
    """
    stripped = Workbook()
    del stripped[stripped.sheetnames[0]]
    monkeypatch.setattr(export, "Workbook", lambda: stripped)
    assert export.Workbook is not Workbook

    with pytest.raises(RuntimeError) as raised:
        export.build_workbook(_empty_snapshot())

    assert raised.value.args == (NO_SHEET_MESSAGE,)
    assert raised.value.args[0] == NO_SHEET_MESSAGE
    assert NO_SHEET_MESSAGE not in ("", "XXworkbook has no active worksheetXX")


def test_a_ledger_with_no_money_still_ships_the_ledger_and_the_dashboard() -> None:
    """
    Name the sheets the workbook ships whatever the ledger holds, even with no money in it.

    A sheet is created by one call that both names it and fills it, so a mutation that drops the
    call drops the whole sheet -- and a test that reads a sheet by name cannot notice a workbook in
    which it was never made, because it fails for the wrong reason or passes on the wrong sheet.
    The ledger and the dashboard are therefore pinned by name in the catalog of the one snapshot for
    which they are the only sheets there are, and their first and last header cells are pinned with
    them so a sheet cannot be created under the right name and left unwritten.
    """
    workbook = _reload(_empty_snapshot())

    assert workbook.sheetnames == [
        spec.SHEET_CATEGORIES,
        spec.SHEET_TRANSACTIONS,
        spec.SHEET_DASHDATA,
    ]
    ledger = workbook[spec.SHEET_TRANSACTIONS]
    dashboard = workbook[spec.SHEET_DASHDATA]
    ledger_last = len(spec.TRANSACTION_HEADERS)
    assert ledger.cell(row=HEADER_ROW, column=LABEL_COLUMN).value == spec.TRANSACTION_HEADERS[0]
    assert ledger.cell(row=HEADER_ROW, column=ledger_last).value == spec.TRANSACTION_HEADERS[-1]
    assert dashboard.cell(row=HEADER_ROW, column=LABEL_COLUMN).value == spec.DASH_HEADERS[0]
    assert ledger.cell(row=SUBLABEL_ROW, column=LABEL_COLUMN).value is None
    assert dashboard.cell(row=SUBLABEL_ROW, column=LABEL_COLUMN).value is None
    assert ledger.cell(row=SUBLABEL_ROW, column=ledger_last).value is None


def test_the_crowded_category_spreads_three_expenses_and_two_budgets_over_the_year() -> None:
    """
    Add the three January expenses into one month and keep the empty months empty.

    The three figures are all different and only two of them are covered by the January
    budget, while the April budget has no expense of its own, so the row can only be right
    if the month loop visits every month, reads the budget for that month and adds the
    month's outflow instead of replacing it.
    """
    year = export.build_workbook(_snapshot())[SCENARIO_YEAR_NAME]

    assert year.cell(row=FOOD_ROW, column=LABEL_COLUMN).value == GROCERIES_LABEL
    assert _cells(year, FOOD_ROW, (2, 3, 4)) == [300.0, 420.0, -120.0]
    assert _cells(year, FOOD_ROW, (5, 6, 7)) == [0.0, 280.0, -400.0]
    assert _cells(year, FOOD_ROW, (8, 9, 10)) == [0.0, 0.0, -400.0]
    assert _cells(year, FOOD_ROW, (11, 12, 13)) == [200.0, 0.0, -200.0]
    assert _cells(year, FOOD_ROW, PINNED_COLUMNS) == [
        300.0,
        420.0,
        -120.0,
        0.0,
        280.0,
        -400.0,
        700.0,
        58.33,
    ]


def test_the_gap_month_keeps_the_running_balance_of_the_month_before_it() -> None:
    """
    Carry the balance across a month whose category holds neither budget nor money.

    The offices category has no money in February and 222.00 in March, so its balance
    column repeats the same figure twice and the only way to tell the two months apart is
    that one of them sits on a zero outflow and the other does not.
    """
    year = export.build_workbook(_snapshot())[SCENARIO_YEAR_NAME]

    assert year.cell(row=OFFICES_ROW, column=LABEL_COLUMN).value == OFFICES_LABEL
    assert _cells(year, OFFICES_ROW, (2, 3, 4)) == [0.0, 0.0, 0.0]
    assert _cells(year, OFFICES_ROW, (5, 6, 7)) == [0.0, 0.0, 0.0]
    assert _cells(year, OFFICES_ROW, (8, 9, 10)) == [0.0, 222.0, -222.0]
    assert _cells(year, OFFICES_ROW, PINNED_COLUMNS) == [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 222.0, 18.5]
    assert _cells(year, SALARY_ROW, PINNED_COLUMNS) == [
        0.0,
        0.0,
        0.0,
        0.0,
        1000.0,
        -1000.0,
        1000.0,
        83.33,
    ]


def test_the_summary_row_adds_the_budgets_of_every_category_into_the_hero_row() -> None:
    """
    Roll the categories' months up into the summary row instead of overwriting them.

    Only the food category is budgeted, in January and April, so the hero's January and
    April budget cells are the same figure only by coincidence of the fixture, and its
    outflow column holds the month's expenses added together; a hero that stopped at the
    first category would leave the later months at zero.
    """
    year = export.build_workbook(_snapshot())[SCENARIO_YEAR_NAME]

    assert year.cell(row=SUMMARY_ROW, column=LABEL_COLUMN).value == "Month Summary"
    assert _cells(year, SUMMARY_ROW, MONTHLY_COLUMNS) == [
        300.0,
        420.0,
        -120.0,
        0.0,
        280.0,
        -400.0,
    ]
    assert _cells(year, SUMMARY_ROW, TOTALS_COLUMNS) == [922.0, 76.83]
    assert _cells(year, SUMMARY_ROW, (11, 12, 13)) == [200.0, 0.0, -422.0]


def test_a_group_without_categories_prints_no_band_before_the_summary() -> None:
    """
    Leave a group that owns no category without a band on the year sheet.

    The fixture prints the food band and its category, then the salary band, then the
    offices band, and the year sheet ends with the summary row. A group with no category
    of its own is listed before them all, so a band written for a group with nothing under
    it would push every band below it one row down and end the sheet with a heading no
    category of the year sits under; pinning each band at its own row is what reads that
    stray heading back.
    """
    full = _snapshot()
    orphaned = SnapshotResponse(
        accounts=full.accounts,
        groups=[
            _group(GHOST_GROUP_ID, GHOST_LABEL, CategoryGroupKind.EXPENSE),
            _group(FOOD_GROUP_ID, FOOD_LABEL, CategoryGroupKind.EXPENSE),
            _group(SALARY_GROUP_ID, SALARY_LABEL, CategoryGroupKind.INCOME),
            _group(SHOP_GROUP_ID, OFFICES_LABEL, CategoryGroupKind.EXPENSE),
        ],
        categories=full.categories,
        transactions=full.transactions,
        transfers=full.transfers,
        budgets=full.budgets,
        connections=full.connections,
        base_currency=RUB,
        rates=[],
        transactions_total=full.transactions_total,
    )

    year = export.build_workbook(orphaned)[SCENARIO_YEAR_NAME]

    assert year.cell(row=FOOD_BAND_ROW, column=LABEL_COLUMN).value == spec.group_display(
        FOOD_LABEL, CategoryGroupKind.EXPENSE
    )
    assert year.cell(row=FOOD_ROW, column=LABEL_COLUMN).value == GROCERIES_LABEL
    assert year.cell(row=BLANK_ROW, column=LABEL_COLUMN).value is None
    assert year.cell(row=SUMMARY_ROW, column=LABEL_COLUMN).value == "Month Summary"
    assert year.max_row == OFFICES_ROW
