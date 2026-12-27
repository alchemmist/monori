# Copyright (c) 2026
"""
Pin the position-picking helpers and the transaction-derived catalog exactly.

The workbook locates the keyword side table and the per-row category column by
counting populated cells across a bounded scan window, and it derives a second,
transaction-only catalog whose group kind follows the amount sign. Those helpers
were only ever reached end to end, so a dropped scan window, a flipped
tie-break, an inverted group-kind search, a widened slice or a guard flipped to
``or`` all survived mutation testing. Each helper is driven directly here on
sheets shaped so that the counting window, the tie-break and the sign rule are
the only things that decide the answer, and the exact result is pinned.
"""

from collections.abc import Sequence

from openpyxl import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from monori.server.app.workbook.catalog import _add_transaction_categories, _CategoryCatalog
from monori.server.app.workbook.models import (
    WorkbookCategory,
    WorkbookGroup,
    WorkbookTransaction,
)
from monori.server.app.workbook.reconciliation import _category_kinds, _transaction_totals
from monori.server.app.workbook.sheet_values import TX_ALIASES
from monori.server.app.workbook.transaction_sheet import (
    _category_col,
    _find_keyword_block,
    _parse_keywords,
    _tx_header_index,
)
from monori.server.app.workbook.year_grid import _layout_bases, _layout_offsets, _parse_categories

TX_FIELDS = (
    "date",
    "card",
    "status",
    "amount",
    "currency",
    "bank_category",
    "mcc",
    "description",
)
TX_HEADER: list[str] = [TX_ALIASES[field][0] for field in TX_FIELDS]
HEADER_WIDTH = len(TX_HEADER)
BAND_WIDTH = HEADER_WIDTH + 6


def _padded(row: Sequence[str | int | None]) -> list[str | int | None]:
    """Return the row widened so the category/keyword band cells actually exist."""
    return list(row) + [None] * (BAND_WIDTH - len(row))


def _sheet(rows: Sequence[Sequence[str | int | None]]) -> Worksheet:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    for row in rows:
        sheet.append(_padded(row))
    return sheet


def _index(sheet: Worksheet) -> dict[str, int]:
    header = _tx_header_index(sheet)
    assert header is not None
    return header


def _band(left: str | int | None = None, right: str | int | None = None) -> list[str | int | None]:
    """Build a transaction row whose two free band columns carry the given values."""
    return [None] * HEADER_WIDTH + [left, right]


def _group_sig(catalog: _CategoryCatalog) -> list[tuple[str, str, int]]:
    return [(group.name, group.kind, group.sort) for group in catalog.groups]


def _category_sig(catalog: _CategoryCatalog) -> list[tuple[str, str | None, str]]:
    return [(cat.group, cat.group_kind, cat.name) for cat in catalog.categories]


def _transaction(name: str, group: str, amount: int, date: str) -> WorkbookTransaction:
    return WorkbookTransaction(
        date=date,
        amount=amount,
        description="d",
        currency="RUB",
        monori_category=name,
        monori_category_group=group,
    )


def test_keyword_block_scores_the_column_with_the_most_pipe_rows() -> None:
    """The table is the band column whose second cell most often holds a pipe."""
    sheet = _sheet(
        [
            TX_HEADER,
            _band("a", "p|q"),
            [None] * HEADER_WIDTH + [None, None, "b", "p|q"],
            [None] * HEADER_WIDTH + [None, None, "b", "p|q"],
        ]
    )
    assert _find_keyword_block(sheet, _index(sheet)) == HEADER_WIDTH + 2


def _xy_row() -> list[str | int | None]:
    return [None] * HEADER_WIDTH + ["X", "k|k", "Y", "k|k"]


def test_keyword_block_ties_toward_the_leftmost_column() -> None:
    """Two equally full pipe columns tie-break to the smaller column."""
    rows: list[Sequence[str | int | None]] = [TX_HEADER]
    rows += [_xy_row() for _ in range(3)]
    sheet = _sheet(rows)
    assert _find_keyword_block(sheet, _index(sheet)) == HEADER_WIDTH


def test_keyword_block_only_scans_the_bounded_window() -> None:
    """A pipe pair below the scan window is never seen, so no table is found."""
    rows: list[Sequence[str | int | None]] = [TX_HEADER]
    rows += [[None] * HEADER_WIDTH for _ in range(509)]
    rows.append(_band("Far", "a|b"))
    sheet = _sheet(rows)
    assert _find_keyword_block(sheet, _index(sheet)) is None


def test_keyword_block_ignores_pipe_text_inside_the_header_band() -> None:
    """A pipe inside a known header column is skipped; the real table sits after it."""
    row: list[str | int | None] = [
        "d",
        "c",
        "ok",
        -1,
        "RUB",
        "cat|dog",
        "mcc",
        "desc",
        "Solo",
        "a|b",
    ]
    sheet = _sheet([TX_HEADER, row])
    assert _find_keyword_block(sheet, _index(sheet)) == HEADER_WIDTH


def test_category_col_picks_the_fullest_band_column() -> None:
    """The hand column is only used when it is as full as the guess column."""
    rows: list[Sequence[str | int | None]] = [TX_HEADER]
    rows += [_band("guess", None) for _ in range(5)]
    rows += [_band("guess", "hand") for _ in range(2)]
    sheet = _sheet(rows)
    assert _category_col(sheet, _index(sheet)) == HEADER_WIDTH


def test_category_col_ties_toward_the_rightmost_column() -> None:
    """Equally full guess and hand columns resolve to the hand (right) column."""
    rows: list[Sequence[str | int | None]] = [TX_HEADER]
    rows += [_band("L", "R") for _ in range(3)]
    sheet = _sheet(rows)
    assert _category_col(sheet, _index(sheet)) == HEADER_WIDTH + 1


def test_category_col_assumes_the_exporter_offset_when_no_band_cells_are_filled() -> None:
    """With no populated band cells the exporter's own offset (headers + 1) is used."""
    sheet = _sheet([TX_HEADER])
    assert _category_col(sheet, _index(sheet)) == HEADER_WIDTH + 1


def test_parse_keywords_keeps_multi_char_and_pipe_drops_single_letters() -> None:
    """A keyword is kept when it has a pipe or is longer than one character."""
    sheet = _sheet(
        [
            TX_HEADER,
            _band("Taxi", "go"),
            _band("Food", "a|b"),
            _band("Solo", "z"),
            _band("Short", "ab"),
        ]
    )
    assert _parse_keywords(sheet, _index(sheet)) == {
        "Taxi": "go",
        "Food": "a|b",
        "Short": "ab",
    }


def test_category_kinds_default_an_unknown_group_to_expense() -> None:
    """A category whose group is absent from the group table reads as expense."""
    groups = [WorkbookGroup(name="Daily", sort=1, kind="income")]
    categories = [
        WorkbookCategory(group="Daily", name="A", group_kind=None, group_sort=0, keywords=""),
        WorkbookCategory(group="Other", name="B", group_kind=None, group_sort=0, keywords=""),
    ]
    kinds = _category_kinds(groups, categories)
    assert kinds == {("Daily", "A"): "income", ("Other", "B"): "expense"}


def test_transaction_totals_split_by_month_and_sign_kind() -> None:
    """Income rows land in the income buckets, everything else in per-category sums."""
    kinds = {("Daily", "Lunch"): "expense", ("Pay", "Salary"): "income"}
    rows = [
        _transaction("Lunch", "", -500, "2025-03-04T00:00:00"),
        _transaction("Salary", "", 1000, "2024-12-31T00:00:00"),
        _transaction("Lunch", "Pay", -100, "2025-03-05T00:00:00"),
        _transaction("Salary", "Pay", 200, "2025-11-09T00:00:00"),
    ]
    tx_sums, income_sums = _transaction_totals(rows, kinds)
    assert tx_sums == {("Daily", "Lunch", 2025, 3): -500, ("Pay", "Lunch", 2025, 3): -100}
    assert income_sums == {(2024, 12): 1000, (2025, 11): 200}


def test_transaction_totals_resolve_a_bare_name_to_its_only_category() -> None:
    """A transaction naming only a category takes the single matching (group, name)."""
    kinds = {("Daily", "Lunch"): "expense", ("Pay", "Salary"): "income"}
    rows = [
        _transaction("Lunch", "", -500, "2025-03-04T00:00:00"),
        _transaction("Salary", "", 1000, "2025-07-01T00:00:00"),
    ]
    tx_sums, income_sums = _transaction_totals(rows, kinds)
    assert tx_sums == {("Daily", "Lunch", 2025, 3): -500}
    assert income_sums == {(2025, 7): 1000}


def test_parse_categories_warns_when_first_column_names_nothing() -> None:
    """A row with only a group and a category (empty sort) is reported, not dropped."""
    sheet = _sheet_raw([[None, "OrphanGroup", "OrphanCat"]])
    warnings: list[str] = []
    _parse_categories(sheet, warnings)
    assert "Categories: unrecognized row skipped: ['', 'OrphanGroup', 'OrphanCat']" in warnings


def test_parse_categories_group_row_needs_a_numeric_sort() -> None:
    """An IN/OUT label with a non-numeric sort is a category row, never a group."""
    sheet = _sheet_raw([["MyGroup", "xtext", "IN"], [1, "MyGroup", "Cafes", ""]])
    warnings: list[str] = []
    groups, categories = _parse_categories(sheet, warnings)
    assert [(group.name, group.sort, group.kind) for group in groups] == [("MyGroup", 1, "expense")]
    assert [(cat.group, cat.name) for cat in categories] == [("MyGroup", "Cafes")]


def test_parse_categories_category_row_needs_both_labels() -> None:
    """A numeric first column with a missing category label is skipped, not coerced."""
    sheet = _sheet_raw([["Daily", 2, "OUT"], [1, "OnlyGroup", None]])
    warnings: list[str] = []
    _parse_categories(sheet, warnings)
    assert "Categories: unrecognized row skipped: ['1', 'OnlyGroup', '']" in warnings


def test_parse_categories_warns_lists_only_the_first_three_cells() -> None:
    """The unrecognized-row warning truncates its cell list to three entries."""
    sheet = _sheet_raw([["Head", "Mid", "Tail", "Four", "Five"]])
    warnings: list[str] = []
    _parse_categories(sheet, warnings)
    assert "Categories: unrecognized row skipped: ['Head', 'Mid', 'Tail']" in warnings


def _sheet_raw(rows: Sequence[Sequence[str | int | None]]) -> Worksheet:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    for row in rows:
        sheet.append(row)
    return sheet


def test_transaction_supplied_group_takes_its_kind_from_the_amount_sign() -> None:
    """Each supplied category copies its group kind from the sign of its own amount."""
    catalog = _CategoryCatalog(keywords={})
    _add_transaction_categories(
        [
            _transaction("Refund", "Daily", 500, "2025-01-01T00:00:00"),
            _transaction("Lunch", "Daily", -400, "2025-01-02T00:00:00"),
        ],
        catalog,
    )
    assert _group_sig(catalog) == [("Daily", "income", 0)]
    assert _category_sig(catalog) == [
        ("Daily", "income", "Refund"),
        ("Daily", "expense", "Lunch"),
    ]


def test_transaction_named_only_category_uses_the_existing_income_group() -> None:
    """A non-negative name-only row joins the catalog's first income group."""
    catalog = _CategoryCatalog(keywords={})
    catalog.add_group("Salary", "income")
    catalog.add_group("Daily", "expense")
    _add_transaction_categories(
        [
            _transaction("Cashback", "", 500, "2025-01-01T00:00:00"),
            _transaction("Lunch", "", -700, "2025-01-02T00:00:00"),
        ],
        catalog,
    )
    assert _group_sig(catalog) == [("Salary", "income", 0), ("Daily", "expense", 1)]
    assert _category_sig(catalog) == [("Salary", None, "Cashback"), ("Daily", None, "Lunch")]


def test_transaction_mixed_named_groups_keep_their_own_kinds() -> None:
    """A supplied group is created as income before the name-only fallback runs."""
    catalog = _CategoryCatalog(keywords={})
    _add_transaction_categories(
        [
            _transaction("Ref", "Income", 500, "2025-01-01T00:00:00"),
            _transaction("Ref2", "Income", -1, "2025-01-02T00:00:00"),
        ],
        catalog,
    )
    assert [(group.name, group.kind) for group in catalog.groups] == [("Income", "income")]
    assert _category_sig(catalog) == [("Income", "income", "Ref"), ("Income", "expense", "Ref2")]


def test_add_category_applies_keyword_group_kind_and_sort_defaults() -> None:
    """Group-less categories pull keywords from the catalog; explicit values win."""
    catalog = _CategoryCatalog(keywords={"Groc": "lenta|okey"})
    catalog.add_category("Groc", "Daily")
    catalog.add_category("Other", "Daily", "coffee|bar")
    catalog.add_category("Groc", "Savings", None, "income", 7)
    rows = [(c.group, c.group_kind, c.group_sort, c.name, c.keywords) for c in catalog.categories]
    assert rows == [
        ("Daily", None, 0, "Groc", "lenta|okey"),
        ("Daily", None, 0, "Other", "coffee|bar"),
        ("Savings", "income", 7, "Groc", "lenta|okey"),
    ]


def test_layout_bases_reads_the_first_and_the_last_column_of_the_header_row() -> None:
    """
    Every offset downstream is measured from the first base, so both window ends are pinned.

    The base columns come from scanning the header row for the budget glyph, and the outflow
    offset, the balance offset, the label column and where the month cells start are all
    measured from the first hit. A window that opens one column late misses a budget header
    sitting in column 1 and silently re-anchors the whole sheet on the next one; a window that
    closes one column early loses a header that sits last. The cases already here keep their
    budget header in the middle, where shrinking either end changes nothing.
    """
    assert _layout_bases(_sheet_raw([["Категория", "Бюджет", "Расход", "Баланс"]]), 1) == [2]
    assert _layout_bases(_sheet_raw([["Бюджет", "Расход", "Баланс"]]), 1) == [1]
    assert _layout_bases(_sheet_raw([["Категория", "Расход", "Баланс", "Бюджет"]]), 1) == [4]
    assert _layout_bases(_sheet_raw([["Бюджет", "", "", "Бюджет"]]), 1) == [1, 4]


def test_layout_offsets_reads_a_balance_header_sitting_in_the_last_column() -> None:
    """
    The offset scan is inclusive at both ends, so the last populated column is read.

    With the budget header first and the balance header last, an off-by-one on the closing end
    loses the balance header and the layout is rejected outright rather than mis-read - a
    different enough failure to pin the boundary directly rather than infer it from a sheet
    that happens to end in a blank column.
    """
    assert _layout_offsets(_sheet_raw([["Бюджет", "Расход", "", "Баланс"]]), 1, 1) == (1, 3)
    assert _layout_offsets(_sheet_raw([["Бюджет", "Расход", "Баланс"]]), 1, 1) == (1, 2)
