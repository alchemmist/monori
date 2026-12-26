# Copyright (c) 2026
"""
Kill the workbook-export mutants which change only the two blocks stacked on the DashData sheet.

``DashData`` is the one sheet the exporter writes twice: a monthly table at the top, then a
per-category yearly block some rows below it whose position is not known until the first block has
been written. Both blocks read the ledger through a filter of their own, and the two filters do not
agree with each other, which is what the scenario below is built out of:

* the monthly table drops the row it does not want and moves on to the next one, so only a snapshot
  whose dropped rows sit between months which are still reported can tell dropping from stopping: a
  loop which stopped early would write the months above correctly, leave the ones below missing, and
  every figure it did write would stay right. The month labels are therefore pinned as a list, in
  order, together with the running net beside them, and the months which lose all their money to the
  filter are pinned as absent rather than as zero, the only way to tell a refused month from an
  empty one;
* a container carries the sum of its parts and is not a row of the month table at all, so keeping it
  beside its parts reports the month twice over and dropping one part reports it short: both
  containers of the scenario hold one part the table reads and one it refuses, each paid in a month
  of its own alongside money which is not in a part at all, so neither half can be lost without
  moving a figure which nothing else in the sheet fits;
* the yearly block is laid out from the bottom of whatever was written above it, so a block opened
  one row early or late leaves every number inside it exactly right and is only legible through the
  empty rows of the gap and the row its header lands on, and it is driven by the list of categories
  rather than by the money the month table counted, so a category the month table refuses is listed
  first of all and a category it counts on one side only is listed after one it never counts.

Every claim is made through the public builder. The scenario is written once, as rows rather than as
months, and both expectations are added up out of it by asking the same questions the exporter asks,
so a row which moved, doubled, vanished or stopped being refused moves a figure in the test as well,
and no expectation can quietly drift into agreeing with a broken exporter.
"""

import datetime as dt
from collections import defaultdict
from dataclasses import dataclass

from openpyxl.worksheet.worksheet import Worksheet

from monori.server.app.deps import (
    AccountResponse,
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
IDENTITY_AMOUNT_COLUMN = 6
DATE_COLUMN = 2
CARD_LABEL = "Card"
SPEND_GROUP_ID = 10
FUEL_GROUP_ID = 15
EARN_GROUP_ID = 20
SAVED_GROUP_ID = 30
STRAY_GROUP_ID = 40
SPEND_CATEGORY_ID = 100
FUEL_CATEGORY_ID = 110
EARN_CATEGORY_ID = 200
SAVED_CATEGORY_ID = 300
STRAY_CATEGORY_ID = 400
UNLISTED_CATEGORY_ID = 777
GHOST_CONTAINER_ID = 700
SPLIT_CONTAINER_ID = 701
PAID_CONTAINER_ID = 702
TRANSFER_ID = "900"
CARD_LABEL_TEXT = "Card"
SPEND_LABEL = "Groceries"
FUEL_LABEL = "Fuel"
EARN_LABEL = "Pay"
SAVED_LABEL = "Holiday fund"
STRAY_LABEL = "Odd job"
CONTAINER_COMMENT = "split market run"
RUB = "RUB"
FIRST_YEAR = 2025
SECOND_YEAR = 2026
FIRST_YEAR_NAME = "2025"
SECOND_YEAR_NAME = "2026"
DAY_OF_MONTH = 6
MONTH_FIRST_ROW = 2
MONTH_LABEL_COLUMN = 1
MONTH_INCOME_COLUMN = 2
MONTH_EXPENSE_COLUMN = 3
MONTH_RATIO_COLUMN = 4
MONTH_NET_COLUMN = 5
CATEGORY_LABEL_COLUMN = 1
CATEGORY_YEAR_COLUMN = 2
CATEGORY_GAP_ROWS = 2
CATEGORY_LABEL = "Category"
ZERO_RUB = 0.0
NO_RATIO = ""
RATIO_DECIMALS = 2
DAY_COLUMN = 1

FIRST_SPEND_KOP = -100000
FUEL_KOP = -110000
LATE_SPEND_KOP = -130000
EARN_KOP = 1000000
SECOND_EARN_KOP = 1100000
GOAL_KOP = 250000
STRAY_KOP = 123400
UNCATEGORISED_KOP = -45000
GHOST_KEPT_PART_KOP = -150000
GHOST_LOST_PART_KOP = -100000
PAID_EXPENSE_PART_KOP = -2497800
PAID_INCOME_PART_KOP = 100000
PAID_RATIO = 24.98
TRANSFER_OUT_KOP = -400000
TRANSFER_IN_KOP = 410000
LATE_FUEL_KOP = -210000
LATE_GOAL_KOP = 170000
UNLISTED_INCOME_KOP = 600000
FIRST_SPEND_BUDGET_KOP = 200000
EARN_BUDGET_KOP = 900000

SPEND_MONTH = 2
GHOST_MONTH = 4
PAID_MONTH = 6
TRANSFER_MONTH = 8
EARN_MONTH = 9
UNLISTED_MONTH = 10
BLANK_MONTH = 7
SAVED_MONTH = 11


@dataclass(frozen=True, slots=True)
class _Row:
    """
    State one row of the scenario as the four facts the two tables ask about it.

    A plain row and a part of a container are written the same way here, because both tables take a
    container apart and ask its parts: a part inherits the date and the transfer link of the
    container it came out of and carries its own money and its own category. Listing the ledger as
    rows rather than as months means every expectation below is added up out of the same facts the
    exporter reads, so a row which moved, doubled or vanished moves a figure in the test as well.
    """

    record_id: int
    year: int
    month: int
    amount: int
    category_id: int | None
    transfer_id: str | None = None
    parts: tuple["_Row", ...] = ()


_SCENARIO_ROWS = (
    _Row(1, FIRST_YEAR, SPEND_MONTH, FIRST_SPEND_KOP, SPEND_CATEGORY_ID),
    _Row(2, FIRST_YEAR, SPEND_MONTH, FUEL_KOP, FUEL_CATEGORY_ID),
    _Row(
        GHOST_CONTAINER_ID,
        FIRST_YEAR,
        GHOST_MONTH,
        GHOST_KEPT_PART_KOP + GHOST_LOST_PART_KOP,
        None,
        parts=(
            _Row(11, FIRST_YEAR, GHOST_MONTH, GHOST_KEPT_PART_KOP, SPEND_CATEGORY_ID),
            _Row(12, FIRST_YEAR, GHOST_MONTH, GHOST_LOST_PART_KOP, STRAY_CATEGORY_ID),
        ),
    ),
    _Row(
        PAID_CONTAINER_ID,
        FIRST_YEAR,
        PAID_MONTH,
        PAID_EXPENSE_PART_KOP,
        None,
        parts=(
            _Row(21, FIRST_YEAR, PAID_MONTH, PAID_EXPENSE_PART_KOP + 100, SPEND_CATEGORY_ID),
            _Row(23, FIRST_YEAR, PAID_MONTH, -100, SPEND_CATEGORY_ID),
        ),
    ),
    _Row(22, FIRST_YEAR, PAID_MONTH, PAID_INCOME_PART_KOP, EARN_CATEGORY_ID),
    _Row(5, FIRST_YEAR, EARN_MONTH, EARN_KOP, EARN_CATEGORY_ID),
    _Row(6, FIRST_YEAR, SAVED_MONTH, GOAL_KOP, SAVED_CATEGORY_ID),
    _Row(3, FIRST_YEAR, TRANSFER_MONTH, TRANSFER_OUT_KOP, SPEND_CATEGORY_ID, TRANSFER_ID),
    _Row(4, FIRST_YEAR, TRANSFER_MONTH, TRANSFER_IN_KOP, EARN_CATEGORY_ID, TRANSFER_ID),
    _Row(15, FIRST_YEAR, UNLISTED_MONTH, UNLISTED_INCOME_KOP, UNLISTED_CATEGORY_ID),
    _Row(7, SECOND_YEAR, SPEND_MONTH, LATE_SPEND_KOP, SPEND_CATEGORY_ID),
    _Row(13, SECOND_YEAR, SPEND_MONTH, LATE_FUEL_KOP, FUEL_CATEGORY_ID),
    _Row(8, SECOND_YEAR, BLANK_MONTH, UNCATEGORISED_KOP, None),
    _Row(9, SECOND_YEAR, EARN_MONTH, SECOND_EARN_KOP, EARN_CATEGORY_ID),
    _Row(10, SECOND_YEAR, SAVED_MONTH, STRAY_KOP, STRAY_CATEGORY_ID),
    _Row(14, SECOND_YEAR, SAVED_MONTH, LATE_GOAL_KOP, SAVED_CATEGORY_ID),
)

_MONTH_KIND_BY_CATEGORY: dict[int, str] = {
    SPEND_CATEGORY_ID: CategoryGroupKind.EXPENSE.value,
    FUEL_CATEGORY_ID: CategoryGroupKind.EXPENSE.value,
    EARN_CATEGORY_ID: CategoryGroupKind.INCOME.value,
    SAVED_CATEGORY_ID: CategoryGroupKind.GOAL.value,
    STRAY_CATEGORY_ID: CategoryGroupKind.GOAL.value,
}

LISTED_CATEGORY_NAMES = (
    SPEND_LABEL,
    EARN_LABEL,
    SAVED_LABEL,
    STRAY_LABEL,
    FUEL_LABEL,
)


def _effective_rows() -> list[_Row]:
    """
    Replace each container by its parts, the way both tables do before asking anything.

    A part inherits the date and the transfer link of the container it came out of and carries
    its own money and its own category, which is why both tables answer for parts and never for
    the container they came out of.
    """
    rows: list[_Row] = []
    for row in _SCENARIO_ROWS:
        rows.extend(row.parts or [row])
    return rows


def _kind_of(row: _Row) -> str | None:
    """
    Name the group kind the exporter would read for a row's category, or nothing at all.

    The kind of group a category hangs under is the only thing the month table cares about once a
    row has survived the two questions asked before it. The exporter builds its category-to-kind
    map out of the snapshot's own category list, so a row naming a category that list left out has
    no kind to read and the month table refuses it.
    """
    if row.category_id is None:
        return None
    return _MONTH_KIND_BY_CATEGORY.get(row.category_id)


def _month_side(row: _Row) -> str | None:
    """
    Name the column the month table puts a row in, or nothing when it puts it in neither.

    The three questions are the exporter's own: a leg of a transfer is not money that came in or
    went out, a row naming no category belongs to nobody, and a category the snapshot does not list
    at all -- one whose group the exporter therefore never learned the kind of -- has nowhere to go.
    Everything the exporter can place at all is treated as spending unless its group is an income
    one, a savings goal included, so a positive goal row leaves the outflow column negative.
    """
    if row.transfer_id:
        return None
    kind = _kind_of(row)
    if row.category_id is None or kind is None:
        return None
    return "income" if kind == CategoryGroupKind.INCOME.value else "expense"


def _monthly_rub() -> list[tuple[str, float, float, float | str, float]]:
    """
    Rebuild the month table exactly as the sheet shows it: roubles, ratio, net run forward.

    The months which lose every row to the three questions leave no entry behind at all, which is
    what makes them provable: a month added from an empty pair of figures looks the same as an empty
    month of the ledger, and only the absence of the label tells the two apart.
    """
    income: defaultdict[tuple[int, int], int] = defaultdict(int)
    expense: defaultdict[tuple[int, int], int] = defaultdict(int)
    for row in _effective_rows():
        side = _month_side(row)
        if side is None:
            continue
        key = (row.year, row.month)
        if side == "income":
            income[key] += row.amount
        else:
            expense[key] -= row.amount
    net = 0
    figures: list[tuple[str, float, float, float | str, float]] = []
    for key in sorted(set(income) | set(expense)):
        net += income[key] - expense[key]
        ratio = round(expense[key] / income[key], RATIO_DECIMALS) if income[key] else NO_RATIO
        figures.append(
            (
                f"{key[0]:04d}-{key[1]:02d}",
                spec.kop_to_rub(income[key]),
                spec.kop_to_rub(expense[key]),
                ratio,
                spec.kop_to_rub(net),
            ),
        )
    return figures


def _category_year_rub(category_id: int) -> tuple[float, float]:
    """
    Add one category up per year, out of every row and every part which names it.

    This is the second filter, and it is deliberately wider than the month table's: it asks nothing
    about transfers and nothing about the kind of group a category hangs under, and a container is
    already taken apart by then, so the container itself never answers for its parts.
    """
    totals = {FIRST_YEAR: 0, SECOND_YEAR: 0}
    for row in _effective_rows():
        if row.category_id == category_id:
            totals[row.year] += row.amount
    return spec.kop_to_rub(totals[FIRST_YEAR]), spec.kop_to_rub(totals[SECOND_YEAR])


def _account(record_id: int, name: str) -> AccountResponse:
    """
    Build the one card account every row of the scenario is paid on.
    """
    return AccountResponse(
        id=record_id,
        name=name,
        type=AccountType.CARD,
        icon="card",
        color="#5b6472",
        currency=RUB,
        sort=1,
        archived=False,
        icon_image=None,
        opening_balance=0,
        opening_base_amount=0,
        opening_date=None,
        connection_id=None,
        bank_ref="",
        card_tails=["5411"],
    )


def _group(record_id: int, name: str, kind: CategoryGroupKind, sort: int) -> GroupResponse:
    """
    Build one category group of the kind the two tables disagree about.
    """
    return GroupResponse(id=record_id, name=name, kind=kind, sort=sort)


def _category(record_id: int, group_id: int, name: str) -> CategoryResponse:
    """
    Build one category hanging under one group, with no goal metadata attached.
    """
    return CategoryResponse(
        id=record_id,
        name=name,
        keywords="",
        sort=record_id,
        archived=False,
        group_id=group_id,
        goal_target=None,
        goal_status=None,
        goal_target_date=None,
    )


def _transaction(row: _Row) -> TransactionResponse:
    """
    Turn one row of the scenario into a ledger record, container and all.

    Every amount is a whole number of hundreds of kopecks, so each figure stays exact once the
    exporter divides it into roubles and no rounding step can hide a row that was dropped, kept or
    counted twice. A container carries the sum of its parts, so a table which kept the container
    beside its parts would report the month as holding that sum twice over.
    """
    amount = sum(part.amount for part in row.parts) if row.parts else row.amount
    return TransactionResponse(
        id=row.record_id,
        date=f"{row.year:04d}-{row.month:02d}-{DAY_OF_MONTH:02d}",
        amount=amount,
        currency=RUB,
        base_amount=amount,
        account_amount=amount,
        description=f"tx {row.record_id}",
        mcc="5541",
        comment=CONTAINER_COMMENT if row.parts else "",
        source=TransactionSource.MANUAL,
        hidden=False,
        splits=[
            SplitResponse(
                id=part.record_id,
                amount=part.amount,
                comment="",
                category_id=part.category_id if part.category_id is not None else 0,
            )
            for part in row.parts
        ],
        bank_category="",
        category_id=row.category_id,
        account_id=CARD_ACCOUNT_ID,
        transfer_id=row.transfer_id,
        refund_of_id=None,
        refund_ids=[],
        refund_amounts={},
    )


def _snapshot() -> SnapshotResponse:
    """
    Build the ledger the two tables are asked about, with the categories they read it through.

    Two years are reported so a month of the first cannot stand in for a month of the second, and no
    two months of the scenario hold the same money, so a figure which drifted into a neighbour's row
    cannot land somewhere it already fits. The group the last category hangs under is of a kind the
    month table counts as spending while the block under it still prints the category, and one
    category the ledger uses is left out of the snapshot's list altogether, so being listed, being
    countable and being counted as money in are three different questions.
    """
    rows = [_transaction(row) for row in _SCENARIO_ROWS]
    return SnapshotResponse(
        accounts=[_account(CARD_ACCOUNT_ID, CARD_LABEL)],
        groups=[
            _group(SPEND_GROUP_ID, SPEND_LABEL, CategoryGroupKind.EXPENSE, 1),
            _group(EARN_GROUP_ID, EARN_LABEL, CategoryGroupKind.INCOME, 2),
            _group(SAVED_GROUP_ID, SAVED_LABEL, CategoryGroupKind.GOAL, 3),
            _group(STRAY_GROUP_ID, STRAY_LABEL, CategoryGroupKind.GOAL, 4),
            _group(FUEL_GROUP_ID, FUEL_LABEL, CategoryGroupKind.EXPENSE, 5),
        ],
        categories=[
            _category(SPEND_CATEGORY_ID, SPEND_GROUP_ID, SPEND_LABEL),
            _category(EARN_CATEGORY_ID, EARN_GROUP_ID, EARN_LABEL),
            _category(SAVED_CATEGORY_ID, SAVED_GROUP_ID, SAVED_LABEL),
            _category(STRAY_CATEGORY_ID, STRAY_GROUP_ID, STRAY_LABEL),
            _category(FUEL_CATEGORY_ID, FUEL_GROUP_ID, FUEL_LABEL),
        ],
        transactions=rows,
        transfers=[],
        budgets=[],
        connections=[],
        base_currency=RUB,
        rates=[],
        transactions_total=len(rows),
    )


def _sheet(name: str) -> Worksheet:
    """
    Return one sheet of the workbook the public builder produced for the scenario.
    """
    return export.build_workbook(_snapshot())[name]


def _value(sheet: Worksheet, row: int, column: int) -> str | float | int | None:
    """
    Read one cell exactly as the sheet holds it, blank included.
    """
    return sheet.cell(row=row, column=column).value


def _money(sheet: Worksheet, row: int, column: int) -> float:
    """
    Read one cell the exporter wrote as money.
    """
    value = _value(sheet, row, column)
    assert isinstance(value, (int, float)), (row, column, value)
    return float(value)


def _text(sheet: Worksheet, row: int, column: int) -> str:
    """
    Read one cell the exporter wrote as text.
    """
    value = _value(sheet, row, column)
    assert isinstance(value, str), (row, column, value)
    return value


def _bold(sheet: Worksheet, row: int, column: int) -> bool:
    """
    Report whether one cell carries the bold font the exporter gives a heading.
    """
    return bool(sheet.cell(row=row, column=column).font.bold)


def _month_row(index: int) -> int:
    """
    Name the sheet row the index-th month of the table occupies.
    """
    return MONTH_FIRST_ROW + index


def _category_header_row() -> int:
    """
    Work out where the yearly block has to start, from the months written above it.
    """
    return MONTH_FIRST_ROW + len(_monthly_rub()) - 1 + CATEGORY_GAP_ROWS


def _scenario_is_a_scenario() -> None:
    """
    Prove the ledger can still answer the questions the tests ask of it.

    A month whose two figures came out the same as another month's, a year which held nothing for
    some category, or a refused row which refused for two reasons at once would each quietly let a
    month move into another's place, so the shape the whole argument rests on is checked first.

    The ledger is listed in the order the exporter walks it, deliberately not in the order either
    table reports it in, so a table which stopped early cannot hide behind the sort. The month
    which opens the scenario holds two counted rows under two different expense categories, so its
    column is a sum and a table which read one of the two cannot pass for one which read both. The
    next month holds a container beside a plain row naming no category: one part of it is counted,
    the other belongs to a group of a kind the month table cannot place, and the container itself
    is worth the sum of both, so keeping it as well would report the month twice over. Each of the
    three reasons the month table has for refusing a row -- a leg of a transfer, a row naming no
    category, a category the snapshot does not list -- holds a month of the ledger to itself, and a
    month holding only refused money must not appear at all, so the month below each of them can
    only have been reached by walking past the refusal. The two legs of the transfer are of
    different sizes, so a leg which stopped being refused would move money rather than cancel out,
    and the month whose figures all arrive as parts of a container is the only month with income
    and outflow at once, so its ratio can only be a quotient of that month's own two columns.

    Every category the yearly block prints is additionally held by a plain row of each of the two
    years, so a block which followed the money instead of the list of categories would notice the
    difference, and a category the month table refuses stays listed even though it is never
    counted.
    """
    figures = _monthly_rub()
    labels = [label for label, _income, _expense, _ratio, _net in figures]
    assert labels == sorted(labels), labels
    assert len(labels) == len(set(labels)), labels
    assert len({(income, expense) for _label, income, expense, _ratio, _net in figures}) == len(
        figures
    ), figures
    assert len({net for _label, _income, _expense, _ratio, net in figures}) == len(figures), figures
    months = {(row.year, row.month) for row in _effective_rows()}
    reported = {(int(label[:4]), int(label[5:7])) for label in labels}
    assert reported < months, months - reported
    for label, income, expense, _ratio, _net in figures:
        assert income or expense, label
    for year in (FIRST_YEAR, SECOND_YEAR):
        for category_id in _MONTH_KIND_BY_CATEGORY:
            assert any(
                row.year == year and row.category_id == category_id
                for row in _effective_rows()
                if row.category_id is not None
            ), (year, category_id)


def test_only_the_months_left_by_the_three_questions_are_named() -> None:
    """
    Name exactly the months the ledger leaves behind, in the order the table writes them.

    A question which stopped refusing and started stopping would write the months above the refused
    row and none below it, so every figure it did write stays correct and only the list is wrong.
    The list is therefore pinned as a whole: its length, every label in it, and the empty row after
    the last one. Months which lose all their money are pinned as absent rather than as zero, the
    only way to tell a refused month from an empty one.
    """
    _scenario_is_a_scenario()
    figures = _monthly_rub()
    dash = _sheet(spec.SHEET_DASHDATA)
    assert [_text(dash, _month_row(i), MONTH_LABEL_COLUMN) for i in range(len(figures))] == [
        label for label, _income, _expense, _ratio, _net in figures
    ]
    assert _value(dash, MONTH_FIRST_ROW + len(figures), MONTH_LABEL_COLUMN) is None
    labels = [_text(dash, row, MONTH_LABEL_COLUMN) for row in range(2, 2 + len(figures))]
    for month in {(row.year, row.month) for row in _effective_rows()} - {
        (int(label[:4]), int(label[5:7])) for label, *_rest in figures
    }:
        assert f"{month[0]:04d}-{month[1]:02d}" not in labels, month


def test_each_month_reports_only_the_money_its_own_rows_hold() -> None:
    """
    Add each month up out of its own rows, and prove the money never moved sideways.

    A row read under the wrong month still reports money the ledger booked, and a row dropped from
    one month and added to another can leave both totals looking plausible, so every month is pinned
    with both of its columns and with the running net beside them. No two months of the scenario
    hold the same pair of figures and no two nets repeat, so a figure which drifted cannot land
    somewhere it already fits.
    """
    figures = _monthly_rub()
    dash = _sheet(spec.SHEET_DASHDATA)
    for index, (label, income, expense, _ratio, net) in enumerate(figures):
        row = _month_row(index)
        assert _money(dash, row, MONTH_INCOME_COLUMN) == income, label
        assert _money(dash, row, MONTH_EXPENSE_COLUMN) == expense, label
        assert _money(dash, row, MONTH_NET_COLUMN) == net, label
    assert [_money(dash, _month_row(i), MONTH_NET_COLUMN) for i in range(len(figures))] == [
        net for _label, _income, _expense, _ratio, net in figures
    ]


def test_a_container_contributes_its_parts_and_never_itself() -> None:
    """
    Count a container once per part, in the months its parts belong to, and never as a row.

    A container carries the sum of its parts, so keeping it beside them reports the month twice over
    and dropping a part reports it short. Both containers which reach the table hold one counted and
    one refused part, and each sits in a month of its own beside money no part holds, so neither a
    doubled month nor a lost part can be mistaken for the other, and neither container can be
    mistaken for its own sum.
    """
    figures = _monthly_rub()
    index_of = {label: index for index, (label, *_rest) in enumerate(figures)}
    dash = _sheet(spec.SHEET_DASHDATA)
    for container in (row for row in _SCENARIO_ROWS if row.parts):
        label = f"{container.year:04d}-{container.month:02d}"
        if label not in index_of:
            continue
        row = _month_row(index_of[label])
        assert spec.kop_to_rub(container.amount) not in {
            _money(dash, row, MONTH_INCOME_COLUMN),
            _money(dash, row, MONTH_EXPENSE_COLUMN),
        }, container.record_id
    ghost = f"{FIRST_YEAR:04d}-{GHOST_MONTH:02d}"
    paid = f"{FIRST_YEAR:04d}-{PAID_MONTH:02d}"
    for label, income, expense, _ratio, _net in figures:
        if label in (ghost, paid):
            row = _month_row(index_of[label])
            assert _money(dash, row, MONTH_INCOME_COLUMN) == income, label
            assert _money(dash, row, MONTH_EXPENSE_COLUMN) == expense, label
    assert _money(dash, _month_row(index_of[ghost]), MONTH_INCOME_COLUMN) == ZERO_RUB
    assert _money(dash, _month_row(index_of[paid]), MONTH_INCOME_COLUMN) != ZERO_RUB


def test_the_ratio_is_a_quotient_where_money_came_in_and_nothing_where_it_did_not() -> None:
    """
    Report the share of outflow against income, and nothing at all where nothing came in.

    The ratio is the one figure of the month table which is not money, and it is written either as a
    quotient or as an empty string, so a fallback which wrote a number instead of a blank would be
    indistinguishable from a real ratio unless both cases were pinned. The one month paid for by
    container parts alone holds income and outflow that differ, so its quotient is neither one nor
    zero and can only come from dividing that row's own two columns. The expected quotient is
    stated outright rather than divided out of the scenario a second time: that month is built from
    parts of 1 000 and 24 978 kop, so its quotient runs to a third decimal of 24.978 and settles
    how far the quotient was carried, a figure no reading of the two columns as they stand gives.
    """
    figures = _monthly_rub()
    dash = _sheet(spec.SHEET_DASHDATA)
    for index, (label, income, _expense, ratio, _net) in enumerate(figures):
        value = _value(dash, _month_row(index), MONTH_RATIO_COLUMN)
        if income == ZERO_RUB:
            assert value == NO_RATIO, label
        else:
            assert isinstance(value, (int, float)), label
            assert value == ratio, label
    paid = f"{FIRST_YEAR:04d}-{PAID_MONTH:02d}"
    index_of = {entry[0]: index for index, entry in enumerate(figures)}
    assert _value(dash, _month_row(index_of[paid]), MONTH_RATIO_COLUMN) == PAID_RATIO
    assert _value(dash, _month_row(index_of[paid]), MONTH_RATIO_COLUMN) != 1.0


def test_the_yearly_block_starts_where_the_months_left_off() -> None:
    """
    Hang the yearly block under the months, and prove the months were all written first.

    The block's position is read from the sheet rather than counted, so a month table which stopped
    early still writes a block that is correct inside and simply sits too high. The gap between the
    two is therefore pinned as empty rows and the block's header as the row the gap lands on, which
    proves the length of the month table a second time, from underneath.
    """
    header_row = _category_header_row()
    dash = _sheet(spec.SHEET_DASHDATA)
    last_month_row = MONTH_FIRST_ROW + len(_monthly_rub()) - 1
    assert _value(dash, last_month_row + 1, CATEGORY_LABEL_COLUMN) is None
    assert _value(dash, last_month_row + 1, CATEGORY_YEAR_COLUMN) is None
    assert _text(dash, header_row, CATEGORY_LABEL_COLUMN) == CATEGORY_LABEL
    assert _bold(dash, header_row, CATEGORY_LABEL_COLUMN)
    assert _money(dash, header_row, CATEGORY_YEAR_COLUMN) == float(FIRST_YEAR)
    assert _money(dash, header_row, CATEGORY_YEAR_COLUMN + 1) == float(SECOND_YEAR)
    assert _bold(dash, header_row, CATEGORY_YEAR_COLUMN + 1)
    assert _value(dash, header_row, CATEGORY_YEAR_COLUMN + 2) is None
    assert _bold(dash, header_row + 1, CATEGORY_LABEL_COLUMN) is False


def test_the_yearly_block_follows_the_category_list_and_not_the_money() -> None:
    """
    Print one line per listed category, in the order the snapshot lists them, whatever they hold.

    The block is driven by the list of categories and asks nothing about the kind of group they hang
    under, while the month table above asks exactly that, and the two agree here only by accident
    unless both are pinned: a category the month table treats as savings is listed between two it
    counts as money in and out, every category holds money of its own in both years, and one of them
    is held by a container part as well as by a plain row, so a block driven by the month table's
    money instead would drop or reorder rows rather than leave a figure wrong.
    """
    header_row = _category_header_row()
    dash = _sheet(spec.SHEET_DASHDATA)
    rows = {
        name: header_row + 1 + index
        for index, name in enumerate(
            [SPEND_LABEL, EARN_LABEL, SAVED_LABEL, STRAY_LABEL, FUEL_LABEL]
        )
    }
    assert [_text(dash, row, CATEGORY_LABEL_COLUMN) for row in rows.values()] == [
        SPEND_LABEL,
        EARN_LABEL,
        SAVED_LABEL,
        STRAY_LABEL,
        FUEL_LABEL,
    ]
    listed = (
        (SPEND_CATEGORY_ID, SPEND_LABEL),
        (EARN_CATEGORY_ID, EARN_LABEL),
        (SAVED_CATEGORY_ID, SAVED_LABEL),
        (STRAY_CATEGORY_ID, STRAY_LABEL),
        (FUEL_CATEGORY_ID, FUEL_LABEL),
    )
    for category_id, name in listed:
        first, second = _category_year_rub(category_id)
        assert _money(dash, rows[name], CATEGORY_YEAR_COLUMN) == first, name
        assert _money(dash, rows[name], CATEGORY_YEAR_COLUMN + 1) == second, name
    assert _money(dash, rows[FUEL_LABEL], CATEGORY_YEAR_COLUMN + 1) == spec.kop_to_rub(
        LATE_FUEL_KOP
    )
    assert _money(dash, rows[STRAY_LABEL], CATEGORY_YEAR_COLUMN) == spec.kop_to_rub(
        GHOST_LOST_PART_KOP
    )
    assert _money(dash, rows[SPEND_LABEL], CATEGORY_YEAR_COLUMN) < ZERO_RUB
    assert _money(dash, rows[EARN_LABEL], CATEGORY_YEAR_COLUMN) > ZERO_RUB


def test_a_refusal_leaves_the_months_below_it_standing() -> None:
    """
    Refuse a row the month table cannot place, and go on writing the months under it.

    Each of the three questions holds one row's money out of the table, and a table which answered
    any of them by stopping instead of by passing would write every month above the refused row
    exactly right and never reach the ones below it. The yearly block hangs from the number of
    months above it, so such a table would move the block up with them and read as a clean workbook
    holding a shorter ledger. Every month the scenario refuses to itself therefore has a reported
    month beneath it, and the two legs of the one transfer sit alone in a month of their own, which
    is the only way to tell a table which passed that month by from one which stopped at it.
    """
    _scenario_is_a_scenario()
    figures = _monthly_rub()
    labels = [label for label, _income, _expense, _ratio, _net in figures]
    reported = {(int(label[:4]), int(label[5:7])) for label in labels}
    refused_months = {
        (row.year, row.month) for row in _effective_rows() if _month_side(row) is None
    } - reported
    assert refused_months, "the scenario refuses nothing which has a month to itself"
    for month in refused_months:
        assert any(other > month for other in reported), month
    dash = _sheet(spec.SHEET_DASHDATA)
    assert [_text(dash, _month_row(i), MONTH_LABEL_COLUMN) for i in range(len(figures))] == labels
    for index, (_label, income, expense, _ratio, _net) in enumerate(figures):
        row = _month_row(index)
        assert _money(dash, row, MONTH_INCOME_COLUMN) == income, index
        assert _money(dash, row, MONTH_EXPENSE_COLUMN) == expense, index


def test_the_ledger_writes_one_line_for_every_part_and_none_for_the_container() -> None:
    """
    Write the ledger line by line out of the parts the two tables were built from.

    Both tables ask a row only about its month, its money and its category, and the parts of
    one container share its month, so the tables cannot see a wrapper which kept the
    container beside its parts, dropped a part, or invented a row of its own: every month
    figure would stay right while the ledger grew or shrank by a line. The sheet is therefore
    pinned against the very list of rows the tables add up, line for line in the order the
    ledger was given, with the two legs of the one transfer sharing a month and the parts of
    a container sharing theirs, which only one line per part and none for the container satisfies.
    """
    rows = _sheet(spec.SHEET_TRANSACTIONS)
    written = [
        (
            _text(rows, index, DATE_COLUMN),
            _money(rows, index, IDENTITY_AMOUNT_COLUMN),
        )
        for index in range(2, rows.max_row + 1)
    ]
    expected = [
        (
            dt.date(row.year, row.month, DAY_OF_MONTH).strftime("%d.%m.%Y"),
            spec.kop_to_rub(row.amount),
        )
        for row in _effective_rows()
    ]
    assert written == expected
