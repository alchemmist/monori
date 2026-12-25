# Copyright (c) 2026
"""Coverage survivors for workbook parser edge branches, built on real xlsx bytes."""

import sys
from pathlib import Path

import pytest
from openpyxl import Workbook

from monori.server.app.workbook import spec
from monori.server.app.workbook.parser import (
    WorkbookError,
    _parse_year_sheets,
    parse_workbook,
)

sys.path.insert(0, str(Path(__file__).parent))
import test_workbook_parser as base  # noqa: E402


def _minimal_book() -> Workbook:
    wb = Workbook()
    base._drop_active_sheet(wb)
    return wb


def test_transactions_without_required_columns_are_rejected() -> None:
    wb = _minimal_book()
    wb.create_sheet(spec.SHEET_TRANSACTIONS)

    with pytest.raises(WorkbookError, match="missing required columns"):
        parse_workbook(base._save(wb))


def test_chart_sheets_named_like_years_are_skipped() -> None:
    wb = _minimal_book()
    base._tx_sheet(wb, [])
    wb.create_chartsheet(title="2024")
    base._write_year(
        wb.create_sheet("2025"),
        months=[1, 2],
        rows=[("▼Daily", None), ("Groceries", {1: (None, 100, 100)})],
        options=base.YearOptions(start_token="JAN 2025"),
    )

    warnings: list[str] = []
    archive_years, plain_sheets = _parse_year_sheets(wb, warnings)
    assert 2024 not in archive_years
    assert 2024 not in plain_sheets
    assert 2025 in plain_sheets


def test_transaction_only_positive_category_seeds_the_income_group() -> None:
    wb = _minimal_book()
    base._write_year(
        wb.create_sheet("2025"),
        months=[1, 2],
        rows=[("▼Daily", None), ("Groceries", {1: (None, 100, 100)})],
        options=base.YearOptions(start_token="JAN 2025"),
    )
    base._tx_sheet(
        wb,
        [
            base.TransactionFixture(
                date="2025-01-05",
                amount=500.0,
                category="Bonus",
                description="Bonus",
            )
        ],
    )

    parsed = parse_workbook(base._save(wb))
    groups = {group.name: group.kind for group in parsed.groups}
    assert groups.get("Inflow") == "income"
    assert "Bonus" in {category.name for category in parsed.categories}


def test_missing_year_sheet_inside_the_month_range_is_reported() -> None:
    wb = _minimal_book()
    base._tx_sheet(wb, [])
    base._write_year(
        wb.create_sheet("2023"),
        months=[1, 2],
        rows=[("▼Daily", None), ("Groceries", {1: (None, 100, 100)})],
        options=base.YearOptions(start_token="JAN 2023"),
    )
    base._write_year(
        wb.create_sheet("2025"),
        months=[1, 2],
        rows=[("▼Daily", None), ("Groceries", {1: (None, 100, 100)})],
        options=base.YearOptions(start_token="JAN 2025"),
    )

    with pytest.raises(WorkbookError, match="missing year sheet: 2024"):
        parse_workbook(base._save(wb))


def test_seam_zero_settles_a_category_absent_from_the_first_live_year() -> None:
    """An archived category missing from the first live year is zeroed at the seam."""
    wb = _minimal_book()
    base._tx_sheet(
        wb,
        [
            base.TransactionFixture(
                date="2025-01-05",
                amount=-25.0,
                category="Ghost",
                description="Ghost",
            )
        ],
    )
    base._write_year(
        wb.create_sheet("2024_archive"),
        months=[1, 2],
        rows=[("▼Daily", None), ("Carry", {1: (None, None, 500)})],
        options=base.YearOptions(start_token="JAN 2024"),
    )
    base._write_year(
        wb.create_sheet("2024"),
        months=[11, 12],
        rows=[("▼Daily", None)],
        options=base.YearOptions(start_token="NOV 2024"),
    )
    base._write_year(
        wb.create_sheet("2025"),
        months=[1, 2],
        rows=[("▼Daily", None), ("Toys", {1: (None, None, 200)})],
        options=base.YearOptions(start_token="JAN 2025"),
    )
    parsed = parse_workbook(base._save(wb))
    assert "seam: 1 carry corrections at 2024-12" in parsed.warnings

    synth = {
        (row.description, row.date): row.amount
        for row in parsed.transactions
        if row.monori_category
    }
    assert synth[("Carry", "2024-12-31T12:00:00")] == -50000
    assert ("Ghost", "2024-12-31T12:00:00") not in synth
    assert synth[("Carry", "2024-01-31T12:00:00")] == 50000
    assert synth[("Toys", "2025-01-31T12:00:00")] == 20000


def test_archive_year_gap_settles_the_running_balance_of_a_dormant_category() -> None:
    """A category dormant across the archive gap is settled back to zero."""
    wb = _minimal_book()
    base._tx_sheet(
        wb,
        [
            base.TransactionFixture(
                date="2023-01-05",
                amount=-50.0,
                category="Ghost",
                description="Ghost",
            )
        ],
    )
    base._write_year(
        wb.create_sheet("2023"),
        months=[1, 2],
        rows=[
            ("▼Daily", None),
            ("Groceries", {1: (None, 100, 100)}),
            ("Ghost", {1: (None, 50, None)}),
        ],
        options=base.YearOptions(start_token="JAN 2023"),
    )
    base._write_year(
        wb.create_sheet("2024_archive"),
        months=[11, 12],
        rows=[("▼Daily", None), ("Groceries", {12: (None, 100, 200)})],
        options=base.YearOptions(start_token="NOV 2024"),
    )
    parsed = parse_workbook(base._save(wb))

    synth = {
        (row.description, row.date): row.amount
        for row in parsed.transactions
        if row.monori_category
    }
    assert synth[("Ghost", "2023-01-31T12:00:00")] == 10000
    assert synth[("Ghost", "2024-12-31T12:00:00")] == -5000
    assert synth[("Groceries", "2023-01-31T12:00:00")] == 10000
    assert synth[("Groceries", "2024-12-31T12:00:00")] == 10000
    assert sum(row.amount for row in parsed.transactions) == pytest.approx(20000)


def test_transaction_only_category_seeds_the_income_group_when_none_exists() -> None:
    from monori.server.app.workbook import parser as parser_mod

    catalog = parser_mod._CategoryCatalog(keywords={})
    group, expense = parser_mod._add_transaction_category("Bonus", [100, 50], catalog, None, None)
    assert group == parser_mod.INCOME_GROUP
    assert expense is None
    assert catalog.group_names == {parser_mod.INCOME_GROUP}
    assert catalog.categories[-1].group == parser_mod.INCOME_GROUP
