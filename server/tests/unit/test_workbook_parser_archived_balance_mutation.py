# Copyright (c) 2026
"""
Direct coverage for the archived-final-balance fallback predicate.

``_Reconciliation._is_archived_final_balance`` decides whether a category in a
non-live (archived) sheet should pin its projected balance to zero: it must be
an archived year, carry a non-zero running balance (defaulting to zero when the
key is absent), and sit on the sheet's last month. The whole conjunction had no
direct test, so every operator flip, ``in`` inversion, ``dict.get`` key/default
swap, comparison flip and the final-month guard survived mutation testing
undetected.
"""

from monori.server.app.workbook.catalog import _CategoryCatalog, _SheetData
from monori.server.app.workbook.models import WorkbookCategory, WorkbookGroup
from monori.server.app.workbook.reconciliation import _CategoryBalance, _Reconciliation
from monori.server.app.workbook.sheet_values import YearCategoryRow, YearSheetRow

KEY = ("Inflow", "Salary")


def _sheet(year: int, months: list[int]) -> YearSheetRow:
    return YearSheetRow(
        year=year,
        months=months,
        cats={},
        income={},
        available={},
        seeds={},
        seed=None,
        sections=[],
    )


def _recon(live_years: dict[int, YearSheetRow]) -> _Reconciliation:
    catalog = _CategoryCatalog(keywords={})
    catalog.groups = [WorkbookGroup(name="Inflow", sort=1, kind="income")]
    catalog.categories = [WorkbookCategory(group="Inflow", name="Salary")]
    sheets = _SheetData(
        transactions=[],
        keywords={},
        archive_years={},
        live_years=live_years,
        plain_sheets={},
        seam_year=0,
        seam_sheet=None,
    )
    return _Reconciliation(
        sheets=sheets,
        catalog=catalog,
        transactions=[],
        budgets=[],
        income_category=KEY,
    )


def _attempt(balances: dict[tuple[str, str], int]) -> _CategoryBalance:
    return _CategoryBalance(key=KEY, projected=0, have=0, balances=balances)


def test_archived_last_month_with_nonzero_balance_is_final() -> None:
    """An archived year, non-zero running balance and last month is a final balance."""
    source = _sheet(2023, [1, 2, 3])
    recon = _recon({2024: _sheet(2024, [1, 2])})
    check = getattr(recon, "_is_archived_final_balance", None)
    assert check(2023, 3, source, _attempt({KEY: 500})) is True


def test_live_year_is_never_final_balance() -> None:
    """A year present in live_years is excluded from the archived fallback."""
    source = _sheet(2024, [1, 2, 3])
    recon = _recon({2024: _sheet(2024, [1, 2, 3])})
    check = getattr(recon, "_is_archived_final_balance", None)
    assert check(2024, 3, source, _attempt({KEY: 500})) is False


def test_zero_running_balance_is_not_final_balance() -> None:
    """An explicit zero running balance disqualifies the archived fallback."""
    source = _sheet(2023, [1, 2, 3])
    recon = _recon({2024: _sheet(2024, [1, 2])})
    check = getattr(recon, "_is_archived_final_balance", None)
    assert check(2023, 3, source, _attempt({KEY: 0})) is False


def test_non_final_month_is_not_final_balance() -> None:
    """An archived month before the last sheet month is not the closing balance."""
    source = _sheet(2023, [1, 2, 3])
    recon = _recon({2024: _sheet(2024, [1, 2])})
    check = getattr(recon, "_is_archived_final_balance", None)
    assert check(2023, 2, source, _attempt({KEY: 500})) is False


def test_missing_balance_key_defaults_to_zero_and_disqualifies() -> None:
    """A balance mapping lacking the category defaults to zero, so it is not final."""
    source = _sheet(2023, [1, 2, 3])
    recon = _recon({2024: _sheet(2024, [1, 2])})
    check = getattr(recon, "_is_archived_final_balance", None)
    assert check(2023, 3, source, _attempt({})) is False


def test_available_warning_scales_kopecks_to_rubles_for_first_and_last() -> None:
    """The verify warning divides residual kopecks by 100 for the first and last month only."""
    recon = _recon({})
    recon.avail_residuals = [(2023, 1, 10050), (2023, 5, 20075)]
    warnings: list[str] = []
    getattr(recon, "_append_available_warning", None)(warnings)
    assert len(warnings) == 1
    message = warnings[0]
    assert "from 100.50" in message
    assert "to 200.75" in message
    assert "(2023-01)" in message
    assert "(2023-05)" in message
