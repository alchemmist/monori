# Copyright (c) 2026
"""
Kill the workbook-export mutants that change only what the exporter reads back.

The value, geometry and style tests pin the figures, the offsets and the fonts, so what walks
through all three is a mutation that leaves every cell a spreadsheet program reads intact and
alters only something the exporter itself reads. Four families do, and each needs the exporter
put in the position of a reader of its own work:

* the hero accumulator is seeded once per year sheet, its two filled slots are written only for
  groups the snapshot calls expense, and the month-summary row is its only reader. A seed whose
  spend slot starts at one, a seed spread over a range that begins at zero or runs into a
  thirteenth month, and a summary that leans on the third, never-filled slot all leave a summary
  row of plausible-looking numbers, because nothing in the workbook records which slot a figure
  came from. The row is therefore pinned against the money the snapshot holds: the months nobody
  spent anything in have to read as zeroes rather than as a seed, and the months somebody did
  spend in have to read as the money the expense group spent rather than as the money it
  budgeted -- which is why every month that holds money holds a budget and a spend that differ,
  in both directions;
* the summary loop folds budget minus spend into a running balance and paints each month's
  balance with a colour chosen by two comparisons against zero. A threshold moved to one kopeck
  still colours every larger surplus correctly and fails only on the smallest surplus there is,
  so the fixture walks the running balance through exactly one kopeck of deficit, through exactly
  nothing, into exactly one kopeck of surplus and back down to nothing again, and pins each of the
  four months against the colour it has to carry. Because the balance is running, the same months
  also pin the slot the accumulator was read from: reading it one place too far moves a figure onto
  a neighbour, where the fixture has a different figure waiting;
* a running balance has to be complete, so the twelve monthly figures are pinned against the yearly
  total as their sum, and against the average as the twelfth of the same money under the exporter's
  rounding -- a quotient the fixture parks so that rounding and truncating disagree;
* a group row writes its name with a mark chosen from the group's own kind, and handing the kind
  over as nothing still writes a name of exactly the right length and shape. The two marks are
  pinned as two different characters, each attached to the group whose kind earned it, in the
  category table, in the group table and on the year sheet, together with the type word the same
  kind chooses, so a name and a type that both default to the expense side cannot pass for the
  income group anywhere in the workbook.

The fixture refuses luck: money lands in six of the twelve months and the other six hold nothing,
the balance crosses both thresholds and returns through zero inside one year, the income group's
income arrives as the parts of a split container as well as whole, so the accumulator can only see
it once the parts have replaced their container, and the third group is neither income nor expense,
so it is written with the expense mark while contributing nothing to the hero row at all. Every
claim is made through the public builder.
"""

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
CARD_NAME = "Card"
CURRENCY = "RUB"
DESCRIPTION = "coffee"
MCC = "5541"
BANK_CATEGORY = "daily"
COMMENT = "walk-in"
SPLIT_COMMENT = "part"
KEYWORDS = "groceries"
DAY_OF_MONTH = 6
TIMESTAMP = "09:30:00"

EXPENSE_GROUP_ID = 10
EXPENSE_GROUP_NAME = "Food"
EXPENSE_CATEGORY_ID = 100
EXPENSE_CATEGORY_NAME = "Groceries"
INCOME_GROUP_ID = 20
INCOME_GROUP_NAME = "Salary"
INCOME_CATEGORY_ID = 200
INCOME_CATEGORY_NAME = "Pay"
OTHER_GROUP_ID = 30
OTHER_GROUP_NAME = "Goal"
OTHER_CATEGORY_ID = 300
OTHER_CATEGORY_NAME = "Saved"
OTHER_GROUP_SORT = 3

EXPENSE_GROUP_SORT = 1
INCOME_GROUP_SORT = 2
YEAR = 2024
YEAR_SHEET = str(YEAR)
SHEET_CATEGORIES = "Categories"
MONTH_COUNT = 12
FIRST_MONTH = 1
MONTH_WIDTH = 3
SUMMARY_FIRST_COLUMN = 2
SUMMARY_ROW = 3
BUDGETED_SLOT = 0
SPENT_SLOT = 1
BALANCE_SLOT = 2
ACCUMULATOR_SLOTS = 3
TOTAL_COLUMN = 38
AVERAGE_COLUMN = 39
NAME_COLUMN = 1
TABLE_SORT_COLUMN = 1
TABLE_GROUP_COLUMN = 2
TABLE_NAME_COLUMN = 3
TABLE_TYPE_COLUMN = 3
GROUP_TABLE_NAME_COLUMN = 1
GROUP_TABLE_SORT_COLUMN = 2
TABLE_FIRST_ROW = 2
GROUP_TABLE_HEADER_ROW = 6
GROUP_TABLE_FIRST_ROW = 7
GROUP_TABLE_ROW_STEP = 1
OTHER_TABLE_ROW_OFFSET = 2
EXPENSE_GROUP_ROW = 4
EXPENSE_CATEGORY_ROW = 5
INCOME_GROUP_ROW = 7
INCOME_CATEGORY_ROW = 8
OTHER_GROUP_ROW = 10
OTHER_CATEGORY_ROW = 11
YEAR_ROW_STEP = 3
CATEGORY_NAME_COLUMN = 1
CATEGORY_TABLE_BLANK_ROW = 5

EXPENSE_BUDGET_KOP = {1: 1, 2: 2, 3: 100, 4: 101, 5: 7, 6: 11, 7: 12}
EXPENSE_SPEND_KOP = {1: 2, 2: 1, 3: 99, 4: 100, 5: 8, 6: 13, 7: 11}
INCOME_EARNED_KOP = {1: 30000, 2: 300, 6: 100000}
OTHER_SAVED_KOP = 30000
OTHER_SAVED_RUB = -300.0
OTHER_SAVED_MONTH = 9
MONTHS_WITH_MONEY = (1, 2, 3, 4, 5, 6, 7)
EMPTY_MONTHS = tuple(m for m in range(FIRST_MONTH, MONTH_COUNT + 1) if m not in MONTHS_WITH_MONEY)
BALANCES_KOP = {1: -1, 2: 0, 3: 1, 4: 2, 5: 1, 6: -1, 7: 0, 8: 0, 9: 0, 10: 0, 11: 0, 12: 0}
EXPENSE_SPEND_KOP_TOTAL = sum(EXPENSE_SPEND_KOP.values())
EXPENSE_SPEND_RUB = 2.34
ZERO_RUB = 0.0
DEFICIT_KOP = -1
ZERO_BALANCE_KOP = 0
SURPLUS_KOP = 1
DEFICIT_RUB = -0.01
SURPLUS_RUB = 0.01
DEFICIT_MONTH = 1
ZERO_BALANCE_MONTH = 2
SURPLUS_MONTH = 3
DEEPEST_DEFICIT_MONTH = 6
RETURN_TO_ZERO_MONTH = 7
MONTH_THREE_SPEND_RUB = 0.99
MONTH_THREE_BUDGET_RUB = 1.0
MONTH_FOUR_SPEND_RUB = 1.0
MONTH_FOUR_BUDGET_RUB = 1.01
SPLIT_FIRST_MONTH = 1
SPLIT_SECOND_MONTH = 2
UNSPLIT_MONTH = 6
INCOME_TOTAL_RUB = 1303.0
INCOME_TOTAL_KOP = 130300

DEFICIT_COLOUR = "FFC0392B"
SURPLUS_COLOUR = "FF4F7A00"
NEUTRAL_COLOUR = "FF434343"
EXPENSE_MARK = "\u25bc"
INCOME_MARK = "\u25b2"
DEFAULT_KIND = ""
GROUP_TYPE_OUT = "OUT"
GROUP_TYPE_IN = "IN"
SPLIT_INCOME_MONTH_LABEL = f"{YEAR}-01"
DASHBOARD_SHEET = "DashData"
DASHBOARD_HEADER_ROW = 1
DASHBOARD_FIRST_MONTH_ROW = 2
DASHBOARD_INCOME_COLUMN = 2
DASHBOARD_EXPENSE_COLUMN = 3
DASHBOARD_MONTH_COLUMN = 1
DASHBOARD_ROW_STEP = 1
OTHER_CATEGORY_DASHBOARD_ROW = 10


def _account() -> AccountResponse:
    return AccountResponse(
        id=CARD_ACCOUNT_ID,
        name=CARD_NAME,
        type=AccountType.CARD,
        icon="card",
        color="#5b6472",
        currency=CURRENCY,
        sort=EXPENSE_GROUP_SORT,
        archived=False,
        icon_image=None,
        opening_balance=0,
        opening_base_amount=0,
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
        sort=EXPENSE_GROUP_SORT,
        archived=False,
        group_id=group_id,
        goal_target=None,
        goal_status=None,
        goal_target_date=None,
    )


def _transaction(
    record_id: int,
    month: int,
    amount: int,
    category_id: int | None,
    splits: tuple[SplitResponse, ...] = (),
) -> TransactionResponse:
    return TransactionResponse(
        id=record_id,
        date=f"{YEAR}-{month:02d}-{DAY_OF_MONTH:02d}T{TIMESTAMP}",
        amount=amount,
        currency=CURRENCY,
        base_amount=amount,
        account_amount=amount,
        description=DESCRIPTION,
        mcc=MCC,
        comment=COMMENT,
        source=TransactionSource.MANUAL,
        hidden=False,
        splits=list(splits),
        bank_category=BANK_CATEGORY,
        category_id=category_id,
        account_id=CARD_ACCOUNT_ID,
        transfer_id=None,
        refund_of_id=None,
        refund_ids=[],
        refund_amounts={},
    )


def _budget(month: int, amount: int) -> BudgetResponse:
    return BudgetResponse(
        category_id=EXPENSE_CATEGORY_ID,
        year=YEAR,
        month=month,
        amount=amount,
    )


def _split_income() -> list[TransactionResponse]:
    """
    Return the income of two months as the parts of containers that carry none of it.

    The hero row can only see money that survived the walk from a container to its parts, so one
    month arrives as parts and the other as a single row of the same shape, and an export that
    looked at containers rather than parts loses a whole month's income from the ledger.
    """
    parts = (
        SplitResponse(id=909, amount=1, comment="", category_id=INCOME_CATEGORY_ID),
        SplitResponse(
            id=900 + SPLIT_FIRST_MONTH,
            amount=INCOME_EARNED_KOP[SPLIT_FIRST_MONTH] - 1,
            comment=SPLIT_COMMENT,
            category_id=INCOME_CATEGORY_ID,
        ),
    )
    return [
        _transaction(20, SPLIT_FIRST_MONTH, INCOME_EARNED_KOP[SPLIT_FIRST_MONTH], None, parts),
        _transaction(
            21,
            SPLIT_SECOND_MONTH,
            INCOME_EARNED_KOP[SPLIT_SECOND_MONTH],
            INCOME_CATEGORY_ID,
        ),
    ]


def _snapshot() -> SnapshotResponse:
    """
    Build a year whose hero row only an honest accumulator can produce.

    Six scattered months carry money and the other six carry none, so a seed that starts the spend
    slot above zero puts a figure in a month nothing was spent, and a seed spread over the wrong
    month range puts one where no accumulator exists to read. In every month that holds money the
    budget and the spend differ, and they differ in opposite directions in the two months either
    way round zero, so a summary that reads the budget slot instead of the spend slot cannot be
    talked into agreeing with itself. The third group is neither income nor expense, so it is
    written with the expense mark and still contributes nothing to the hero row.
    """
    spends = [
        _transaction(record_id, month, -amount, EXPENSE_CATEGORY_ID)
        for record_id, (month, amount) in enumerate(EXPENSE_SPEND_KOP.items(), start=1)
    ]
    income = [_transaction(22, UNSPLIT_MONTH, INCOME_EARNED_KOP[UNSPLIT_MONTH], INCOME_CATEGORY_ID)]
    saved = [_transaction(30, OTHER_SAVED_MONTH, -OTHER_SAVED_KOP, OTHER_CATEGORY_ID)]
    return SnapshotResponse(
        accounts=[_account()],
        groups=[
            _group(
                EXPENSE_GROUP_ID,
                EXPENSE_GROUP_NAME,
                CategoryGroupKind.EXPENSE,
                EXPENSE_GROUP_SORT,
            ),
            _group(INCOME_GROUP_ID, INCOME_GROUP_NAME, CategoryGroupKind.INCOME, INCOME_GROUP_SORT),
            _group(OTHER_GROUP_ID, OTHER_GROUP_NAME, CategoryGroupKind.GOAL, OTHER_GROUP_SORT),
        ],
        categories=[
            _category(EXPENSE_CATEGORY_ID, EXPENSE_GROUP_ID, EXPENSE_CATEGORY_NAME),
            _category(INCOME_CATEGORY_ID, INCOME_GROUP_ID, INCOME_CATEGORY_NAME),
            _category(OTHER_CATEGORY_ID, OTHER_GROUP_ID, OTHER_CATEGORY_NAME),
        ],
        transactions=spends + _split_income() + income + saved,
        transfers=[],
        budgets=[_budget(month, amount) for month, amount in EXPENSE_BUDGET_KOP.items()],
        connections=[],
        base_currency=CURRENCY,
        rates=[],
        transactions_total=len(spends) + 4,
    )


def _sheets() -> dict[str, Worksheet]:
    workbook = export.build_workbook(_snapshot())
    return {title: workbook[title] for title in workbook.sheetnames}


def _sheet(name: str) -> Worksheet:
    return _sheets()[name]


def _column(month: int, slot: int) -> int:
    return SUMMARY_FIRST_COLUMN + (month - 1) * MONTH_WIDTH + slot


def _summary(sheet: Worksheet, month: int, slot: int) -> float:
    value = sheet.cell(row=SUMMARY_ROW, column=_column(month, slot)).value
    return float(value) if isinstance(value, (int, float)) else 0.0


def _balance_colour(sheet: Worksheet, month: int) -> str:
    cell = sheet.cell(row=SUMMARY_ROW, column=_column(month, BALANCE_SLOT))
    return str(cell.font.color.rgb) if cell.font.color is not None else ""


def _text_at(sheet: Worksheet, row: int, column: int) -> str:
    return str(sheet.cell(row=row, column=column).value)


def _display(mark: str, name: str) -> str:
    return f"{mark}{name}"


def _fixture_leaves_the_slots_no_room() -> None:
    """
    Refuse a fixture in which two accumulator slots, or two months, could stand in.
    """
    assert BUDGETED_SLOT != SPENT_SLOT != BALANCE_SLOT
    assert ACCUMULATOR_SLOTS == 3
    assert len(EXPENSE_BUDGET_KOP) == len(EXPENSE_SPEND_KOP) == len(MONTHS_WITH_MONEY)
    assert EMPTY_MONTHS
    assert sorted(MONTHS_WITH_MONEY + EMPTY_MONTHS) == list(range(FIRST_MONTH, MONTH_COUNT + 1))
    for month in MONTHS_WITH_MONEY:
        assert EXPENSE_BUDGET_KOP[month] != EXPENSE_SPEND_KOP[month]
    assert spec.kop_to_rub(DEFICIT_KOP) == DEFICIT_RUB
    assert spec.kop_to_rub(ZERO_BALANCE_KOP) == ZERO_RUB
    assert spec.kop_to_rub(SURPLUS_KOP) == SURPLUS_RUB
    assert DEFICIT_COLOUR != SURPLUS_COLOUR != NEUTRAL_COLOUR
    assert DEFICIT_RUB != SURPLUS_RUB
    running = 0
    for month in range(FIRST_MONTH, MONTH_COUNT + 1):
        running += EXPENSE_BUDGET_KOP.get(month, 0) - EXPENSE_SPEND_KOP.get(month, 0)
        assert running == BALANCES_KOP[month], month
    assert BALANCES_KOP[DEFICIT_MONTH] == DEFICIT_KOP
    assert BALANCES_KOP[ZERO_BALANCE_MONTH] == ZERO_BALANCE_KOP
    assert BALANCES_KOP[SURPLUS_MONTH] == SURPLUS_KOP
    assert BALANCES_KOP[RETURN_TO_ZERO_MONTH] == ZERO_BALANCE_KOP


def test_the_hero_row_reports_the_money_and_never_the_seed() -> None:
    """
    Read the hero row as the snapshot's own money rather than as whatever seeded it.

    The accumulator is written once and read twelve times by nothing but this row, so the seed is
    only ever visible in the months the fixture left alone: a spend slot that starts at one leaves a
    figure where the honest answer is a zero, and a seed spread over a range that begins at zero or
    runs into a thirteenth month leaves the row short of figures it was handed. The months that do
    hold money are tied to the spend slot by budgets that differ from spends in each one.
    """
    _fixture_leaves_the_slots_no_room()
    year = _sheet(YEAR_SHEET)
    for month in EMPTY_MONTHS:
        for slot in range(ACCUMULATOR_SLOTS):
            assert _summary(year, month, slot) == ZERO_RUB, (month, slot)
    for month in MONTHS_WITH_MONEY:
        assert _summary(year, month, BUDGETED_SLOT) == spec.kop_to_rub(EXPENSE_BUDGET_KOP[month])
        assert _summary(year, month, SPENT_SLOT) == spec.kop_to_rub(EXPENSE_SPEND_KOP[month])
    assert _summary(year, SURPLUS_MONTH, SPENT_SLOT) == MONTH_THREE_SPEND_RUB
    assert _summary(year, SURPLUS_MONTH, BUDGETED_SLOT) == MONTH_THREE_BUDGET_RUB
    assert _summary(year, SURPLUS_MONTH + 1, SPENT_SLOT) == MONTH_FOUR_SPEND_RUB
    assert _summary(year, SURPLUS_MONTH + 1, BUDGETED_SLOT) == MONTH_FOUR_BUDGET_RUB


def test_the_balance_row_crosses_zero_one_kopeck_at_a_time() -> None:
    """
    Paint one balance at a kopeck of deficit, one at nothing, one at a kopeck of surplus.

    The colour of a balance comes from two comparisons against zero, so a threshold moved by one
    kopeck still colours every larger surplus correctly and fails on the smallest surplus there is.
    Because the balance is running, all four cases -- deficit, nothing, the smallest surplus, and a
    return to nothing from above -- arrive in one row of one year, each next to the others, so a
    comparison leaning either way is caught by a neighbour rather than by an expectation of colour.
    """
    year = _sheet(YEAR_SHEET)
    painted = (
        (DEFICIT_MONTH, DEFICIT_RUB, DEFICIT_COLOUR),
        (ZERO_BALANCE_MONTH, ZERO_RUB, NEUTRAL_COLOUR),
        (SURPLUS_MONTH, SURPLUS_RUB, SURPLUS_COLOUR),
        (SURPLUS_MONTH + 1, spec.kop_to_rub(BALANCES_KOP[SURPLUS_MONTH + 1]), SURPLUS_COLOUR),
        (DEEPEST_DEFICIT_MONTH, DEFICIT_RUB, DEFICIT_COLOUR),
        (RETURN_TO_ZERO_MONTH, ZERO_RUB, NEUTRAL_COLOUR),
    )
    for month, balance, colour in painted:
        assert _summary(year, month, BALANCE_SLOT) == balance, month
        assert _balance_colour(year, month) == colour, month
    assert _balance_colour(year, RETURN_TO_ZERO_MONTH + 1) == NEUTRAL_COLOUR


def test_each_group_owns_the_rows_it_was_given() -> None:
    """
    Keep a whole empty row between the groups a year sheet writes one after another.

    A group hands back the row its successor starts on, and the only thing a shifted hand-back
    disturbs is the blank band that separates one group from the next: nothing moves inside a
    group, so the money is identical either way, while the names slide by a row and the gap
    disappears. Both the gap and the names are therefore pinned, and the per-category totals are
    pinned next to them so that a layout which merely shuffled which figures sat where would be
    caught by the figures rather than by their position alone.
    """
    year = _sheet(YEAR_SHEET)
    sections = (
        (
            EXPENSE_GROUP_ROW,
            EXPENSE_CATEGORY_ROW,
            EXPENSE_MARK,
            EXPENSE_GROUP_NAME,
            EXPENSE_CATEGORY_NAME,
        ),
        (
            INCOME_GROUP_ROW,
            INCOME_CATEGORY_ROW,
            INCOME_MARK,
            INCOME_GROUP_NAME,
            INCOME_CATEGORY_NAME,
        ),
        (OTHER_GROUP_ROW, OTHER_CATEGORY_ROW, EXPENSE_MARK, OTHER_GROUP_NAME, OTHER_CATEGORY_NAME),
    )
    for group_row, category_row, mark, group_name, category_name in sections:
        assert _text_at(year, group_row, NAME_COLUMN) == _display(mark, group_name)
        assert _text_at(year, category_row, CATEGORY_NAME_COLUMN) == category_name
        assert year.cell(row=category_row + 1, column=CATEGORY_NAME_COLUMN).value is None
        assert _text_at(year, group_row + YEAR_ROW_STEP, NAME_COLUMN) != _display(mark, group_name)
    assert _text_at(year, INCOME_GROUP_ROW, NAME_COLUMN) != _text_at(
        year, EXPENSE_GROUP_ROW, NAME_COLUMN
    )
    assert year.cell(row=OTHER_CATEGORY_ROW + 1, column=CATEGORY_NAME_COLUMN).value is None
    totals = (
        (EXPENSE_CATEGORY_ROW, EXPENSE_SPEND_RUB, sum(EXPENSE_SPEND_KOP.values())),
        (INCOME_CATEGORY_ROW, INCOME_TOTAL_RUB, INCOME_TOTAL_KOP),
        (OTHER_CATEGORY_ROW, OTHER_SAVED_RUB, -OTHER_SAVED_KOP),
    )
    for row, total, kop in totals:
        assert year.cell(row=row, column=TOTAL_COLUMN).value == total, row
        assert total == spec.kop_to_rub(kop), row


def test_the_year_total_and_average_answer_for_every_month() -> None:
    """
    Hold the yearly total to the twelve monthly figures it claims to summarize.

    A summary loop that stops a month early leaves all twelve balances standing and shortens only
    the total, so the total is pinned as the twelve spends added up and the average as the twelfth
    of the same money under the exporter's rounding. The year's spend is chosen so that quotient
    is neither whole nor already rounded, which is what separates rounding from truncating.
    """
    year = _sheet(YEAR_SHEET)
    monthly = [_summary(year, month, SPENT_SLOT) for month in range(FIRST_MONTH, MONTH_COUNT + 1)]
    assert sum(monthly) == EXPENSE_SPEND_RUB
    assert year.cell(row=SUMMARY_ROW, column=TOTAL_COLUMN).value == EXPENSE_SPEND_RUB
    average = year.cell(row=SUMMARY_ROW, column=AVERAGE_COLUMN).value
    assert average == spec.kop_to_rub(round(EXPENSE_SPEND_KOP_TOTAL / MONTH_COUNT))
    assert average != spec.kop_to_rub(EXPENSE_SPEND_KOP_TOTAL // MONTH_COUNT)


def test_the_income_group_keeps_its_own_mark_in_every_place_it_is_written() -> None:
    """
    Attach each mark to the group whose kind earned it, in all three places it is written.

    A name built from a kind handed over as nothing keeps its length and its shape, so what has to
    hold is that the two marks differ and that each sits on its own group: in the category table, in
    the group table and on the year sheet, together with the type word the same kind chooses. The
    third group is neither income nor expense, so it stands beside the income group everywhere and
    wears the expense mark, which is what stops an income name that defaulted being excused as a
    mark nobody else could have produced.
    """
    assert EXPENSE_MARK != INCOME_MARK
    assert spec.group_display(EXPENSE_GROUP_NAME, CategoryGroupKind.EXPENSE.value) == _display(
        EXPENSE_MARK, EXPENSE_GROUP_NAME
    )
    assert spec.group_display(INCOME_GROUP_NAME, CategoryGroupKind.INCOME.value) == _display(
        INCOME_MARK, INCOME_GROUP_NAME
    )
    assert spec.group_display(INCOME_GROUP_NAME, DEFAULT_KIND) == _display(
        EXPENSE_MARK, INCOME_GROUP_NAME
    )
    categories = _sheet(SHEET_CATEGORIES)
    rows = (
        (
            TABLE_FIRST_ROW,
            EXPENSE_GROUP_SORT,
            EXPENSE_MARK,
            EXPENSE_CATEGORY_NAME,
            EXPENSE_GROUP_NAME,
        ),
        (
            TABLE_FIRST_ROW + 1,
            INCOME_GROUP_SORT,
            INCOME_MARK,
            INCOME_CATEGORY_NAME,
            INCOME_GROUP_NAME,
        ),
        (
            TABLE_FIRST_ROW + 2,
            OTHER_GROUP_SORT,
            EXPENSE_MARK,
            OTHER_CATEGORY_NAME,
            OTHER_GROUP_NAME,
        ),
    )
    assert _text_at(categories, TABLE_FIRST_ROW - 1, TABLE_SORT_COLUMN) == "Sort Order"
    assert _text_at(categories, TABLE_FIRST_ROW - 1, TABLE_GROUP_COLUMN) == "Category Group"
    assert _text_at(categories, TABLE_FIRST_ROW - 1, TABLE_NAME_COLUMN) == "Category"
    for row, sort, mark, category, group_name in rows:
        assert _text_at(categories, row, TABLE_SORT_COLUMN) == str(sort)
        assert _text_at(categories, row, TABLE_GROUP_COLUMN) == _display(mark, group_name)
        assert _text_at(categories, row, TABLE_NAME_COLUMN) == category
    table = (
        (GROUP_TABLE_FIRST_ROW, EXPENSE_GROUP_NAME, GROUP_TYPE_OUT),
        (GROUP_TABLE_FIRST_ROW + GROUP_TABLE_ROW_STEP, INCOME_GROUP_NAME, GROUP_TYPE_IN),
        (GROUP_TABLE_FIRST_ROW + OTHER_TABLE_ROW_OFFSET, OTHER_GROUP_NAME, GROUP_TYPE_OUT),
    )
    assert _text_at(categories, GROUP_TABLE_HEADER_ROW, GROUP_TABLE_NAME_COLUMN) == "Category Group"
    assert _text_at(categories, GROUP_TABLE_HEADER_ROW, GROUP_TABLE_SORT_COLUMN) == "Sort Order"
    assert _text_at(categories, GROUP_TABLE_HEADER_ROW, TABLE_TYPE_COLUMN) == "Type"
    for column in (TABLE_SORT_COLUMN, TABLE_GROUP_COLUMN, TABLE_NAME_COLUMN):
        assert categories.cell(row=GROUP_TABLE_HEADER_ROW - 1, column=column).value is None
    for row, name, type_word in table:
        mark = INCOME_MARK if name == INCOME_GROUP_NAME else EXPENSE_MARK
        assert _text_at(categories, row, GROUP_TABLE_NAME_COLUMN) == _display(
            mark, _table_group_name(row)
        )
        expected_sort = str(row - GROUP_TABLE_FIRST_ROW + 1)
        assert _text_at(categories, row, GROUP_TABLE_SORT_COLUMN) == expected_sort
        assert _text_at(categories, row, TABLE_TYPE_COLUMN) == type_word
        assert mark == GROUP_BY_MARK_KEY[name]
    year = _sheet(YEAR_SHEET)
    assert _text_at(year, EXPENSE_GROUP_ROW, NAME_COLUMN) == _display(
        EXPENSE_MARK, EXPENSE_GROUP_NAME
    )
    assert _text_at(year, INCOME_GROUP_ROW, NAME_COLUMN) == _display(INCOME_MARK, INCOME_GROUP_NAME)
    assert _text_at(year, OTHER_GROUP_ROW, NAME_COLUMN) == _display(EXPENSE_MARK, OTHER_GROUP_NAME)


GROUP_BY_MARK_KEY = {
    EXPENSE_GROUP_NAME: EXPENSE_MARK,
    INCOME_GROUP_NAME: INCOME_MARK,
    OTHER_GROUP_NAME: EXPENSE_MARK,
}


def _table_group_name(row: int) -> str:
    return {
        GROUP_TABLE_FIRST_ROW: EXPENSE_GROUP_NAME,
        GROUP_TABLE_FIRST_ROW + GROUP_TABLE_ROW_STEP: INCOME_GROUP_NAME,
        GROUP_TABLE_FIRST_ROW + OTHER_TABLE_ROW_OFFSET: OTHER_GROUP_NAME,
    }[row]
