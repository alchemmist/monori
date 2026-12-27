# Copyright (c) 2026
"""
Direct coverage for the seam balance guard and its last-month lookup.

``_Reconciliation._seam_balance`` reads the seam sheet that ``_at_seam`` just
accepted, so the missing-sheet branch is unreachable through ``parse_workbook``
and was previously an ``assert``. That form tripped the ``S101`` gate and was
dropped, which left the branch and the ``max(months)`` lookup without evidence.
These tests call the helper directly: a seam sheet contributes the balance held
on its own last month, an unseeded category falls back to the zero settlement,
and a category declared in the first live year stays unresolved so the caller
keeps the running balance.
"""

from monori.server.app.workbook.catalog import _CategoryCatalog, _SheetData
from monori.server.app.workbook.models import WorkbookCategory, WorkbookGroup
from monori.server.app.workbook.reconciliation import _Reconciliation
from monori.server.app.workbook.sheet_values import YearCategoryRow, YearSheetRow

KEY = ("Inflow", "Salary")
OTHER = ("Inflow", "Bonus")
LAST_MONTH = 11


def _sheet(year: int, cats: dict[tuple[str, str], YearCategoryRow]) -> YearSheetRow:
    return YearSheetRow(
        year=year,
        months=[LAST_MONTH, 2, 1],
        cats=cats,
        income={},
        available={},
        seeds={},
        seed=None,
        sections=[],
    )


def _balance(month: int, value: int) -> YearCategoryRow:
    return YearCategoryRow(group="Inflow", budgets={}, outflows={}, balances={month: value})


def _recon(seam_sheet: YearSheetRow | None, first_live: YearSheetRow) -> _Reconciliation:
    catalog = _CategoryCatalog(keywords={})
    catalog.groups = [WorkbookGroup(name="Inflow", sort=1, kind="income")]
    catalog.categories = [WorkbookCategory(group="Inflow", name="Salary")]
    sheets = _SheetData(
        transactions=[],
        keywords={},
        archive_years={},
        live_years={first_live.year: first_live},
        plain_sheets={first_live.year: first_live},
        seam_year=first_live.year - 1,
        seam_sheet=seam_sheet,
    )
    return _Reconciliation(
        sheets=sheets,
        catalog=catalog,
        transactions=[],
        budgets=[],
        income_category=KEY,
    )


def test_seam_balance_reads_the_balance_held_on_the_seam_last_month() -> None:
    """A declared category contributes the balance recorded on the seam sheet's last month."""
    seam = _sheet(2024, {KEY: _balance(LAST_MONTH, 12_345)})
    recon = _recon(seam, _sheet(2025, {KEY: YearCategoryRow(group="Inflow")}))
    assert recon._seam_balance(KEY) == 12_345


def test_seam_balance_prefers_the_seam_month_over_an_earlier_one() -> None:
    """An earlier seam month is ignored, so a last-month lookup swap is caught."""
    seam = _sheet(2024, {KEY: YearCategoryRow(group="Inflow", balances={1: 7, LAST_MONTH: 9})})
    recon = _recon(seam, _sheet(2025, {KEY: YearCategoryRow(group="Inflow")}))
    assert recon._seam_balance(KEY) == 9


def test_seam_balance_settles_a_category_absent_from_the_first_live_year() -> None:
    """A category the first live year never declared settles at zero."""
    seam = _sheet(2024, {})
    recon = _recon(seam, _sheet(2025, {KEY: YearCategoryRow(group="Inflow")}))
    assert recon._seam_balance(OTHER) == 0


def test_seam_balance_leaves_a_live_category_unresolved() -> None:
    """A category carried by the first live year keeps its running balance instead."""
    seam = _sheet(2024, {})
    recon = _recon(seam, _sheet(2025, {KEY: YearCategoryRow(group="Inflow")}))
    assert recon._seam_balance(KEY) is None


def test_seam_balance_without_a_seam_sheet_stays_unresolved() -> None:
    """The unreachable-by-contract branch returns none rather than raising."""
    recon = _recon(None, _sheet(2025, {KEY: YearCategoryRow(group="Inflow")}))
    assert recon._seam_balance(KEY) is None
