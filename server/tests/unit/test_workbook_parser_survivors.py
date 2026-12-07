# Copyright (c) 2026
"""
Characterization tests for the transaction-derived catalog and the gap rule.

The workbook catalog gets a second, transaction-only pass: rows that carry an
explicit category group seed a group whose kind follows the amount sign, while
name-only rows fall back to the default income / expense groups chosen from the
amounts seen so far. Separately, the section splitter walks the category column
and, in the glyph-less layout, relies on a "gap" flag so that a blank row or a
skipped heading row (a Category or Total caption) closes the running group and
lets the next label open a new one. These helpers had no unit coverage, so a
flipped zero-boundary, a swapped default group or a dropped gap reset survived
mutation testing unnoticed.
"""

from openpyxl import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from monori.server.app.workbook.models import WorkbookTransaction as WorkbookTransactionRow
from monori.server.app.workbook.parser import (
    INCOME_GROUP,
    OTHER_GROUP,
    SKIP_LABELS,
    TX_ALIASES,
    LayoutRow,
    _add_transaction_categories,
    _add_transaction_category,
    _amount,
    _CategoryCatalog,
    _find_keyword_block,
    _parse_keywords,
    _sheet_sections,
    _tx_header_index,
)

TX_FIELDS = ("date", "card", "status", "amount", "currency", "bank_category", "mcc", "description")
TX_HEADER = [TX_ALIASES[field][0] for field in TX_FIELDS]
SKIP_CAPTION = "Total"


def _transaction(amount: int, name: str, group: str = "") -> WorkbookTransactionRow:
    return WorkbookTransactionRow(
        date="2025-01-01T00:00:00",
        amount=amount,
        description="d",
        currency="RUB",
        monori_category=name,
        monori_category_group=group,
    )


def _group_signature(catalog: _CategoryCatalog) -> list[tuple[str, str]]:
    return [(group.name, group.kind) for group in catalog.groups]


def _category_signature(catalog: _CategoryCatalog) -> list[tuple[str, str | None, str]]:
    return [(cat.group, cat.group_kind, cat.name) for cat in catalog.categories]


def _sheet_with_side_table(pairs: list[tuple[str, str]]) -> Worksheet:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(TX_HEADER)
    for name, keywords in pairs:
        ws.append([None] * len(TX_HEADER) + [None, None, name, keywords])
    return ws


def _sections_for(labels: list[str]) -> list[tuple[str, str, list[tuple[int, str]]]]:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    for row, label in enumerate(labels, start=2):
        ws.cell(row, 1, label)
    sections = _sheet_sections(ws, LayoutRow(1, [], 0, 0, 1, 1))
    return [(section.name, section.kind, list(section.rows)) for section in sections]


def test_supplied_group_takes_kind_from_amount_sign() -> None:
    catalog = _CategoryCatalog(keywords={})
    _add_transaction_categories(
        [_transaction(1000, "Refund", "Daily"), _transaction(-4000, "Lunch", "Daily")],
        catalog,
    )
    assert _group_signature(catalog) == [("Daily", "income")]
    assert _category_signature(catalog) == [
        ("Daily", "income", "Refund"),
        ("Daily", "expense", "Lunch"),
    ]


def test_supplied_group_boundary_zero_is_income_negative_is_expense() -> None:
    catalog = _CategoryCatalog(keywords={})
    _add_transaction_categories(
        [_transaction(0, "Bonus", "G"), _transaction(-500, "Rent", "H")],
        catalog,
    )
    assert _group_signature(catalog) == [("G", "income"), ("H", "expense")]
    assert _category_signature(catalog) == [
        ("G", "income", "Bonus"),
        ("H", "expense", "Rent"),
    ]


def test_named_category_defaults_to_income_group_on_non_negative() -> None:
    catalog = _CategoryCatalog(keywords={})
    _add_transaction_category("Cashback", [2000], catalog, None, None)
    assert _group_signature(catalog) == [(INCOME_GROUP, "income")]
    assert _category_signature(catalog) == [(INCOME_GROUP, None, "Cashback")]


def test_named_category_zero_amount_uses_income_group() -> None:
    catalog = _CategoryCatalog(keywords={})
    _add_transaction_category("Adjustment", [0], catalog, None, None)
    assert _group_signature(catalog) == [(INCOME_GROUP, "income")]
    assert _category_signature(catalog) == [(INCOME_GROUP, None, "Adjustment")]


def test_named_category_negative_amount_uses_expense_group() -> None:
    catalog = _CategoryCatalog(keywords={})
    _add_transaction_category("Groceries", [-1500], catalog, None, None)
    assert _group_signature(catalog) == [(OTHER_GROUP, "expense")]
    assert _category_signature(catalog) == [(OTHER_GROUP, None, "Groceries")]


def test_gap_blank_closes_group_and_reopens_on_next_label() -> None:
    """
    Glyph-less layout: a blank row is a gap that closes the open group.
    """
    assert SKIP_CAPTION in SKIP_LABELS
    assert _sections_for(["Groceries", "", "Cafes"]) == [
        ("Groceries", "expense", []),
        ("Cafes", "expense", []),
    ]


def test_gap_skip_caption_closes_group_and_reopens_on_next_label() -> None:
    """
    A skipped Total caption still counts as a gap and reopens the next label.
    """
    assert _sections_for(["Groceries", SKIP_CAPTION, "Cafes"]) == [
        ("Groceries", "expense", []),
        ("Cafes", "expense", []),
    ]


def test_adjacent_labels_stay_in_one_expense_group() -> None:
    """
    Without an intervening gap the second label joins the first group.
    """
    assert _sections_for(["Groceries", "Cafes"]) == [
        ("Groceries", "expense", [(3, "Cafes")]),
    ]


def test_amount_reads_negated_formatted_strings_and_blanks() -> None:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(["-1 234,50"])
    ws.append(["-100"])
    ws.append([None])
    assert _amount(ws.cell(1, 1)) == -123450
    assert _amount(ws.cell(2, 1)) == -10000
    assert _amount(ws.cell(3, 1)) is None


def test_find_keyword_block_scans_from_the_first_free_column() -> None:
    ws = _sheet_with_side_table([("Groceries", "lenta|okey"), ("Cafes", "coffee|bar")])
    assert _find_keyword_block(ws, _tx_header_index(ws)) == len(TX_HEADER) + 2


def test_parse_keywords_drops_a_single_letter_but_keeps_multi_char() -> None:
    ws = _sheet_with_side_table([("Taxi", "go"), ("Food", "a|b"), ("Solo", "a")])
    assert _parse_keywords(ws, _tx_header_index(ws)) == {"Taxi": "go", "Food": "a|b"}
