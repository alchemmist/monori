# Copyright (c) 2026
"""
Kill the workbook-export mutants that leave every written value intact.

The value, geometry and style tests pin figures, offsets and fonts, so what walks through
all three is a mutation that keeps every value a spreadsheet reader reads. Four families
do, and each needs a different kind of pressure:

* the formula guard prefixes a stored string with an apostrophe when it begins with ``=``,
  ``+`` or ``@``. A guard that fires on the two-character sequences ``==``, ``++`` and
  ``@@`` instead of on the first character leaves a real formula unquoted and an ordinary
  word still quoted, so each of the three first characters has to be pinned on its own --
  with the apostrophe, with the text underneath it, and with the ordinary words the export
  writes itself asserted free of any quote;
* the identity of a row is looked up once and written twice, into the group column and the
  category column, and one fixture row has no category at all. A guard that resolves an
  unknown category to a one-sided default leaves one of the two columns holding an empty
  string and the other holding nothing, so the two blanks have to be pinned together, and
  the resolved pair with them;
* three ledger columns are blank on purpose -- no card number is ever known and no cashback
  is ever credited -- and the payment currency repeats the operation currency of its own
  row. A blank written one column along still leaves a row whose populated cells all read
  right, so each blank is pinned against the populated neighbours that give it its position
  and the repeated currency as a pair with the currency beside it;
* a row whose account no account owns takes its currency, its account label and its
  currency symbol from defaults rather than from data, so only that row can tell one
  currency word from a blank, from another spelling of itself, or from the currency of the
  account next door;
* the ledger stamps every date twice, once with the time of day and once without it, so a
  stamp that drops the time still leaves three plausible date strings and the time has to
  be pinned as the difference between the columns rather than as either string alone.

The fixture refuses luck: every string the ledger supplies starts with a guarded character,
so a guard that stopped firing cannot hide behind a label it never needed, while the month
names, the status and the dates the export writes itself are asserted unquoted. One row has
no category, another an account nothing owns, and the split container contributes a single
part carrying a comment the container does not. Everything is asserted through the public
builder.
"""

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
ORPHAN_ACCOUNT_ID = 99
FOOD_GROUP_ID = 10
FOOD_CATEGORY_ID = 100
SPLIT_PART_ID = 31
CARD_LABEL = "+Card"
FOOD_LABEL = "+Food"
GROCERIES_LABEL = "+Groceries"
KEYWORDS = "=SUM(A1:A2)"
DESCRIPTION = "+coffee"
MCC = "@5541"
BANK_CATEGORY = "+daily"
COMMENT = "=SUM(B1:B2)"
SPLIT_COMMENT = "@split part"
PAY_IN = "CHF"
FALLBACK_CURRENCY = "RUB"
RUBLE_SIGN = "₽"
GUARDED_FIRST_CHARACTERS = ("=", "+", "@")
APOSTROPHE = "'"
TIMED_DATE_COLUMN = 1
DATE_COLUMN = 2
PAYMENT_DATE_COLUMN = 3
CARD_NUMBER_COLUMN = 4
STATUS_COLUMN = 5
AMOUNT_COLUMN = 6
OPERATION_CURRENCY_COLUMN = 7
DISPLAY_COLUMN = 8
PAYMENT_CURRENCY_COLUMN = 9
CASHBACK_COLUMN = 10
BANK_CATEGORY_COLUMN = 11
MCC_COLUMN = 12
DESCRIPTION_COLUMN = 13
GROUP_COLUMN = 14
CATEGORY_COLUMN = 15
ACCOUNT_COLUMN = 16
COMMENT_COLUMN = 17
LAST_LEDGER_COLUMN = 17
TIMED_TEXT = "%d.%m.%Y %H:%M:%S"
PLAIN_TEXT = "%d.%m.%Y"
STAMPED_TIME = "09:30:00"
PLAIN_DATE_LENGTH = 10
CARD_TIMESTAMP = "04.01.2024 09:30:00"
CARD_PLAIN_DATE = "04.01.2024"
SCENARIO_YEAR_SHEET = "2024"
FIRST_LEDGER_ROW = 2
CARD_ROW = 2
ORPHAN_ROW = 3
CATEGORY_MONTH_ROW = 4
SPLIT_PART_ROW = 5
LEDGER_ROWS = 4
LEDGER_ROW_NUMBERS = (CARD_ROW, ORPHAN_ROW, CATEGORY_MONTH_ROW, SPLIT_PART_ROW)
CARD_KOP = -15000
ORPHAN_KOP = -4000
CATEGORY_MONTH_KOP = -4000
SPLIT_PART_KOP = -9000
CARD_AMOUNT_RUB = -150.0
ORPHAN_AMOUNT_RUB = -40.0
FOOD_JANUARY_KOP = CARD_KOP + CATEGORY_MONTH_KOP
FOOD_JANUARY_OUTFLOW_RUB = 280.0
YEAR_TOTAL_RUB = 280.0
SHEET_CATEGORIES = "Categories"
SHEET_TRANSACTIONS = "Transactions"
SHEET_DASHDATA = "DashData"
CATEGORY_SORT_COLUMN = 1
CATEGORY_GROUP_COLUMN = 2
CATEGORY_NAME_COLUMN = 3
CATEGORY_KEYWORDS_COLUMN = 4
CATEGORY_ROW = 2
GROUP_TABLE_ROW = 5
GROUP_TABLE_TYPE_COLUMN = 3
GROUP_TABLE_BLANK_COLUMN = 4
KIND_CODE = "OUT"
DASH_HEADER_ROW = 1
DASH_FIRST_MONTH_ROW = 2
DASH_YEAR_HEADER_ROW = 4
DASH_CATEGORY_ROW = 5
DASH_YEAR_VALUE_COLUMN = 2
DASH_MONTH_INCOME_COLUMN = 2
DASH_MONTH_EXPENSE_COLUMN = 3
DASH_MONTH_RATIO_COLUMN = 4
DASH_CATEGORY_NAME_COLUMN = 1
DASH_CATEGORY_TOTAL_COLUMN = 2
DASH_CATEGORY_BLANK_COLUMN = 3
YEAR_LABEL_COLUMN = 1
YEAR_BAND_ROW = 4
YEAR_CATEGORY_ROW = 5
YEAR_JANUARY_BUDGET_COLUMN = 2
YEAR_JANUARY_OUTFLOW_COLUMN = 3
YEAR_TOTAL_COLUMN = 38
NO_IDENTITY_LABEL = ""
CARD_NUMBER_PLACEHOLDER = ""
CASHBACK_PLACEHOLDER = ""
NO_RATIO = ""
STATUS_VALUE = "OK"


def _account(record_id: int, name: str) -> AccountResponse:
    return AccountResponse(
        id=record_id,
        name=name,
        type=AccountType.CARD,
        icon="card",
        color="#5b6472",
        currency=PAY_IN,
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
    return GroupResponse(id=record_id, name=name, sort=1, kind=kind)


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
    when: str,
    amount: int,
    category_id: int | None,
    account_id: int,
) -> TransactionResponse:
    return TransactionResponse(
        id=record_id,
        date=when,
        amount=amount,
        currency=PAY_IN if account_id == CARD_ACCOUNT_ID else "",
        base_amount=amount,
        account_amount=amount,
        description=DESCRIPTION,
        mcc=MCC,
        comment=COMMENT,
        source=TransactionSource.MANUAL,
        hidden=False,
        splits=[],
        bank_category=BANK_CATEGORY,
        category_id=category_id,
        account_id=account_id,
        transfer_id=None,
        refund_of_id=None,
        refund_ids=[],
        refund_amounts={},
    )


def _split_container() -> TransactionResponse:
    amount = SPLIT_PART_KOP + CATEGORY_MONTH_KOP
    return TransactionResponse(
        id=3,
        date="2024-01-06T09:30:00",
        amount=amount,
        currency=PAY_IN,
        base_amount=amount,
        account_amount=amount,
        description=DESCRIPTION,
        mcc=MCC,
        comment=COMMENT,
        source=TransactionSource.MANUAL,
        hidden=False,
        splits=[
            SplitResponse(
                id=SPLIT_PART_ID + 1,
                amount=CATEGORY_MONTH_KOP,
                comment=COMMENT,
                category_id=FOOD_CATEGORY_ID,
            ),
            SplitResponse(
                id=SPLIT_PART_ID,
                amount=SPLIT_PART_KOP,
                comment=SPLIT_COMMENT,
                category_id=FOOD_CATEGORY_ID,
            ),
        ],
        bank_category=BANK_CATEGORY,
        category_id=None,
        account_id=CARD_ACCOUNT_ID,
        transfer_id=None,
        refund_of_id=None,
        refund_ids=[],
        refund_amounts={},
    )


def _snapshot() -> SnapshotResponse:
    """
    Build a ledger whose every supplied string starts with a guarded character.

    Two rows belong to the food category in one month at two different amounts, so a
    January figure can only be right by adding; a third row carries no category at all and a
    fourth an account no account owns, so its currency, its account label and the sign of its
    figure can only come from a default rather than from data; and the container's single
    part carries a comment the container does not, so the part can be told apart from the row
    it was split out of.
    """
    return SnapshotResponse(
        accounts=[_account(CARD_ACCOUNT_ID, CARD_LABEL)],
        groups=[_group(FOOD_GROUP_ID, FOOD_LABEL, CategoryGroupKind.EXPENSE)],
        categories=[_category(FOOD_CATEGORY_ID, FOOD_GROUP_ID, GROCERIES_LABEL)],
        transactions=[
            _transaction(1, "2024-01-04T09:30:00", CARD_KOP, FOOD_CATEGORY_ID, CARD_ACCOUNT_ID),
            _transaction(2, "2024-01-05T09:30:00", ORPHAN_KOP, None, ORPHAN_ACCOUNT_ID),
            _split_container(),
        ],
        transfers=[],
        budgets=[],
        connections=[],
        base_currency=FALLBACK_CURRENCY,
        rates=[],
        transactions_total=3,
    )


def _sheet(name: str) -> Worksheet:
    return export.build_workbook(_snapshot())[name]


def _ledger() -> Worksheet:
    return _sheet(SHEET_TRANSACTIONS)


def _ledger_row(row: int, sheet: Worksheet | None = None) -> list[str | float | int | None]:
    """
    Return one ledger row as a list whose first entry is column one.
    """
    ledger = _ledger() if sheet is None else sheet
    columns = range(1, LAST_LEDGER_COLUMN + 1)
    return [ledger.cell(row=row, column=column).value for column in columns]


def _quoted(text: str) -> str:
    """
    Return the text the way the guard stores it, with the apostrophe in front.
    """
    return APOSTROPHE + text


def test_each_dangerous_first_character_earns_its_apostrophe() -> None:
    """
    Prefix each of the three dangerous first characters, and no others.

    A guard that fires on the two-character sequences rather than on the first character
    keeps its prefix for some inputs and loses it for the ones that matter, so the three
    characters are pinned one per column: the stored text has to be the apostrophe and then
    the text itself, with the guarded character sitting second rather than first.
    """
    assert (COMMENT[0], DESCRIPTION[0], MCC[0]) == GUARDED_FIRST_CHARACTERS
    ledger = _ledger()
    for row in LEDGER_ROW_NUMBERS:
        values = _ledger_row(row, ledger)
        assert values[BANK_CATEGORY_COLUMN - 1] == _quoted(BANK_CATEGORY)
        assert values[MCC_COLUMN - 1] == _quoted(MCC)
        assert values[DESCRIPTION_COLUMN - 1] == _quoted(DESCRIPTION)
        if row != SPLIT_PART_ROW:
            assert values[COMMENT_COLUMN - 1] == _quoted(COMMENT)
        for column in (BANK_CATEGORY_COLUMN, MCC_COLUMN, DESCRIPTION_COLUMN, COMMENT_COLUMN):
            stored = values[column - 1]
            assert isinstance(stored, str)
            assert stored[0] == APOSTROPHE
            assert stored[1] in GUARDED_FIRST_CHARACTERS


def test_a_real_formula_is_stopped_from_running() -> None:
    """
    Keep the leading character of a formula behind the apostrophe.

    The character a spreadsheet program acts on is the one that starts the stored text, so
    what has to hold is the pair: the formula survives underneath the mark unchanged, and
    the mark is what a reader sees first. The keyword list is the one string in the fixture
    that is a live formula, and the comment is another, on two different sheets.
    """
    categories = _sheet(SHEET_CATEGORIES)
    stored_keywords = categories.cell(row=CATEGORY_ROW, column=CATEGORY_KEYWORDS_COLUMN).value
    assert stored_keywords == _quoted(KEYWORDS)
    assert str(stored_keywords)[0] == APOSTROPHE
    assert str(stored_keywords)[1:] == KEYWORDS
    assert _ledger_row(CARD_ROW)[COMMENT_COLUMN - 1] == _quoted(COMMENT)
    assert _ledger_row(SPLIT_PART_ROW)[COMMENT_COLUMN - 1] == _quoted(SPLIT_COMMENT)


def test_words_the_export_invents_stay_unquoted() -> None:
    """
    Leave the words the export writes itself free of the guard.

    The other half of a guard is that it does not fire where nothing needs guarding, and the
    strings no importer ever handed the export are the only ones that can show it: a blanket
    guard quotes the status, the dates and the kind glyph, and the reader is left with a
    ledger whose every label is one character longer than the export meant.
    """
    sheet = _sheet(SHEET_TRANSACTIONS)
    assert sheet.cell(row=CARD_ROW, column=STATUS_COLUMN).value == STATUS_VALUE
    assert sheet.cell(row=CARD_ROW, column=DATE_COLUMN).value == CARD_PLAIN_DATE
    assert sheet.cell(row=CARD_ROW, column=PAYMENT_DATE_COLUMN).value == CARD_PLAIN_DATE
    categories = _sheet(SHEET_CATEGORIES)
    assert categories.cell(row=CATEGORY_ROW, column=CATEGORY_GROUP_COLUMN).value == (
        spec.GLYPH_OUT + FOOD_LABEL
    )
    assert categories.cell(row=GROUP_TABLE_ROW, column=CATEGORY_SORT_COLUMN).value == (
        spec.GLYPH_OUT + FOOD_LABEL
    )
    assert categories.cell(row=GROUP_TABLE_ROW, column=GROUP_TABLE_TYPE_COLUMN).value == KIND_CODE


def test_the_glyph_of_a_group_comes_before_the_text_it_quotes() -> None:
    """
    Guard the name of a group while keeping the arrow that marks its kind readable.

    The arrow is added by the export and the name comes from the ledger, so a group whose
    name needs guarding is quoted inside a label that starts with the arrow: the apostrophe
    belongs after the glyph, because a reader reads the kind of a group out of its first
    character and a guard applied to the finished label would hide it.
    """
    categories = _sheet(SHEET_CATEGORIES)
    guarded_name = categories.cell(row=CATEGORY_ROW, column=CATEGORY_NAME_COLUMN).value
    assert guarded_name == _quoted(GROCERIES_LABEL)
    grouped = categories.cell(row=CATEGORY_ROW, column=CATEGORY_GROUP_COLUMN).value
    assert isinstance(grouped, str)
    assert grouped[0] == spec.GLYPH_OUT
    assert grouped[0] != spec.GLYPH_IN
    assert grouped[1:] == FOOD_LABEL
    assert grouped == spec.GLYPH_OUT + FOOD_LABEL


def test_a_row_without_a_category_blanks_both_identity_columns() -> None:
    """
    Blank the group and the category together when the row has neither.

    The two identity columns come from one lookup, so a guard that resolves an unknown
    category to a one-sided default leaves one column holding an empty string and the other
    holding nothing at all; both blanks have to be written, and the resolved pair on the
    neighbouring rows has to be the name of the category and of the group that owns it.
    """
    orphan = _ledger_row(ORPHAN_ROW)
    assert orphan[GROUP_COLUMN - 1] == NO_IDENTITY_LABEL
    assert orphan[CATEGORY_COLUMN - 1] == NO_IDENTITY_LABEL
    resolved = _ledger_row(CARD_ROW)
    assert resolved[GROUP_COLUMN - 1] == _quoted(FOOD_LABEL)
    assert resolved[CATEGORY_COLUMN - 1] == _quoted(GROCERIES_LABEL)
    part = _ledger_row(SPLIT_PART_ROW)
    assert part[GROUP_COLUMN - 1] == _quoted(FOOD_LABEL)
    assert part[CATEGORY_COLUMN - 1] == _quoted(GROCERIES_LABEL)


def test_the_blank_ledger_columns_stay_blank_in_their_own_place() -> None:
    """
    Keep the two placeholder columns empty in the columns that own them.

    A blank written one column along still leaves a row whose populated cells all read
    right, so each placeholder is pinned against the populated neighbours that give it its
    position: the status beside the card number, the operation currency two columns over
    from the cashback, and the comment as the last thing the row holds.
    """
    assert tuple(range(FIRST_LEDGER_ROW, LEDGER_ROWS + FIRST_LEDGER_ROW)) == LEDGER_ROW_NUMBERS
    assert CARD_ROW == FIRST_LEDGER_ROW
    assert LAST_LEDGER_COLUMN == COMMENT_COLUMN
    ledger = _ledger()
    for row in LEDGER_ROW_NUMBERS:
        values = _ledger_row(row, ledger)
        assert values[CARD_NUMBER_COLUMN - 1] == CARD_NUMBER_PLACEHOLDER
        assert values[CARD_NUMBER_COLUMN] == STATUS_VALUE
        assert values[AMOUNT_COLUMN - 1] is not None
        assert values[CASHBACK_COLUMN - 1] == CASHBACK_PLACEHOLDER
        assert values[BANK_CATEGORY_COLUMN - 1] is not None
        assert values[COMMENT_COLUMN - 1] is not None


def test_the_payment_currency_repeats_the_operation_currency_of_the_row() -> None:
    """
    Repeat the currency of the row rather than leaving the payment column blank.

    The payment currency is the one populated column that carries no information of its own,
    which is precisely why a mutation may drop it or point it at the next column; it has to
    be pinned as a pair with the operation currency of the same row, so that dropping it or
    shifting it breaks the pair on the row that was mutated. The two currencies of the two
    accounts differ, so a pair copied from another row breaks as well.
    """
    assert PAY_IN != FALLBACK_CURRENCY
    ledger = _ledger()
    for row in LEDGER_ROW_NUMBERS:
        values = _ledger_row(row, ledger)
        assert values[PAYMENT_CURRENCY_COLUMN - 1] == values[OPERATION_CURRENCY_COLUMN - 1]
    assert _ledger_row(CARD_ROW)[OPERATION_CURRENCY_COLUMN - 1] == PAY_IN
    assert _ledger_row(ORPHAN_ROW)[OPERATION_CURRENCY_COLUMN - 1] == FALLBACK_CURRENCY


def test_a_row_without_an_account_is_still_paid_in_the_default_currency() -> None:
    """
    Fall back to the currency the export speaks when no account matches.

    Only a row whose account no account owns can tell one spelling of that currency from a
    blank, from a lower-case word, or from the currency of the account next door, and its
    account label has to fall back the same way in the same row: the ledger keeps the row
    rather than dropping it, so both defaults are written together and the sign written next
    to them comes from the row's own money.
    """
    orphan = _ledger_row(ORPHAN_ROW)
    assert orphan[ACCOUNT_COLUMN - 1] == NO_IDENTITY_LABEL
    assert orphan[OPERATION_CURRENCY_COLUMN - 1] == FALLBACK_CURRENCY
    assert orphan[PAYMENT_CURRENCY_COLUMN - 1] == FALLBACK_CURRENCY
    assert orphan[DISPLAY_COLUMN - 1] == f"{spec.kop_to_rub(ORPHAN_KOP):.2f} {RUBLE_SIGN}"
    assert orphan[AMOUNT_COLUMN - 1] == spec.kop_to_rub(ORPHAN_KOP)
    assert spec.kop_to_rub(ORPHAN_KOP) != spec.kop_to_rub(CARD_KOP)
    assert FALLBACK_CURRENCY != PAY_IN
    known = _ledger_row(CARD_ROW)
    assert known[ACCOUNT_COLUMN - 1] == _quoted(CARD_LABEL)
    assert known[OPERATION_CURRENCY_COLUMN - 1] == PAY_IN
    assert known[DISPLAY_COLUMN - 1] == f"{spec.kop_to_rub(CARD_KOP):.2f} {PAY_IN}"


def test_a_row_without_an_account_keeps_the_row_it_belonged_to() -> None:
    """
    Keep the row of an unknown account in the ledger rather than dropping it.

    The unknown account exists in the snapshot and owns money of its own, so the export
    writes it; a guard that dropped the row would leave the ledger shorter and every later
    row one place up, and the only way to see that is to read the rows that come after it by
    position and check their money is still their own.
    """
    sheet = _sheet(SHEET_TRANSACTIONS)
    assert sheet.max_row - FIRST_LEDGER_ROW + 1 == LEDGER_ROWS
    assert sheet.cell(row=ORPHAN_ROW, column=AMOUNT_COLUMN).value == spec.kop_to_rub(ORPHAN_KOP)
    assert sheet.cell(row=SPLIT_PART_ROW, column=AMOUNT_COLUMN).value == spec.kop_to_rub(
        SPLIT_PART_KOP
    )
    assert sheet.cell(row=CATEGORY_MONTH_ROW, column=AMOUNT_COLUMN).value == spec.kop_to_rub(
        CATEGORY_MONTH_KOP
    )
    assert sheet.cell(row=CARD_ROW, column=AMOUNT_COLUMN).value == spec.kop_to_rub(CARD_KOP)
    assert spec.kop_to_rub(SPLIT_PART_KOP) != spec.kop_to_rub(ORPHAN_KOP)


def test_the_date_is_stamped_twice_once_with_the_time_of_day() -> None:
    """
    Write the instant into the first column and the plain date into the other two.

    A stamp that drops the time still leaves three plausible date strings, so what has to
    hold is the relation between them: the first is the other two with the recorded time
    appended, and the formats are the ones the export was written with -- a day first, a
    four-figure year last, and the hour, minute and second joined by colons.
    """
    assert f"{PLAIN_TEXT} %H:%M:%S" == TIMED_TEXT
    ledger = _ledger()
    for row in LEDGER_ROW_NUMBERS:
        values = _ledger_row(row, ledger)
        plain = values[DATE_COLUMN - 1]
        assert isinstance(plain, str)
        assert len(plain) == PLAIN_DATE_LENGTH
        assert plain.endswith(".2024")
        assert values[TIMED_DATE_COLUMN - 1] == f"{plain} {STAMPED_TIME}"
        assert values[PAYMENT_DATE_COLUMN - 1] == plain
    assert _ledger_row(CARD_ROW)[TIMED_DATE_COLUMN - 1] == CARD_TIMESTAMP


def test_the_year_sheet_names_the_band_and_pays_the_row_beneath_it() -> None:
    """
    Put the name in the row the group owns and the money in the row the category owns.

    The band carries a name and no money and the row under it carries money and no name of
    its own, so writing the name into the money row -- or the money into the band -- shows
    only when the two rows are read against each other rather than cell by cell.
    """
    year = _sheet(SCENARIO_YEAR_SHEET)
    assert year.cell(row=YEAR_BAND_ROW, column=YEAR_LABEL_COLUMN).value == (
        spec.GLYPH_OUT + FOOD_LABEL
    )
    assert year.cell(row=YEAR_BAND_ROW, column=YEAR_JANUARY_BUDGET_COLUMN).value is None
    assert year.cell(row=YEAR_CATEGORY_ROW, column=YEAR_LABEL_COLUMN).value == (
        _quoted(GROCERIES_LABEL)
    )
    assert year.cell(row=YEAR_CATEGORY_ROW, column=YEAR_JANUARY_OUTFLOW_COLUMN).value == (
        FOOD_JANUARY_OUTFLOW_RUB
    )
    assert year.cell(row=YEAR_CATEGORY_ROW, column=YEAR_JANUARY_BUDGET_COLUMN).value == 0.0
    assert FOOD_JANUARY_KOP == CARD_KOP + CATEGORY_MONTH_KOP


def test_the_year_total_and_the_dashboard_agree_on_the_split_money() -> None:
    """
    Total what the parts contributed, the single split part included.

    The container contributes nothing of its own and its one part contributes all of its
    money, so the year row and the dashboard row can only agree by taking the part and
    leaving the container out. The two figures live on different sheets, the ratio column is
    pinned as the blank that no income produces, and the year header as the figure rather
    than the label, so a total kept on one sheet alone cannot pass.
    """
    workbook = export.build_workbook(_snapshot())
    year = workbook[SCENARIO_YEAR_SHEET]
    dash = workbook[SHEET_DASHDATA]
    assert year.cell(row=YEAR_CATEGORY_ROW, column=YEAR_TOTAL_COLUMN).value == YEAR_TOTAL_RUB
    assert dash.cell(row=DASH_FIRST_MONTH_ROW, column=DASH_MONTH_EXPENSE_COLUMN).value == (
        YEAR_TOTAL_RUB
    )
    assert dash.cell(row=DASH_FIRST_MONTH_ROW, column=DASH_MONTH_INCOME_COLUMN).value == 0.0
    assert dash.cell(row=DASH_FIRST_MONTH_ROW, column=DASH_MONTH_RATIO_COLUMN).value == NO_RATIO
    assert dash.cell(row=DASH_YEAR_HEADER_ROW, column=DASH_YEAR_VALUE_COLUMN).value == 2024
    assert dash.cell(row=DASH_CATEGORY_ROW, column=DASH_CATEGORY_NAME_COLUMN).value == (
        _quoted(GROCERIES_LABEL)
    )
    assert dash.cell(row=DASH_CATEGORY_ROW, column=DASH_CATEGORY_TOTAL_COLUMN).value == (
        -YEAR_TOTAL_RUB
    )
    assert dash.cell(row=DASH_CATEGORY_ROW, column=DASH_CATEGORY_BLANK_COLUMN).value is None
    assert dash.cell(row=DASH_HEADER_ROW, column=DASH_CATEGORY_NAME_COLUMN).value == "Month"
    assert spec.SHEET_TRANSACTIONS == SHEET_TRANSACTIONS
