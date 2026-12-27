# Copyright (c) 2026
"""
Reads a budget workbook — ours or the live "Budget YNAB-Like" Google-Sheets.

spreadsheet monori grew from — into {groups, categories, transactions, budgets}.

There is one pipeline, not one per file we have seen. What a workbook happens to
carry is read off its own content: which columns the transaction sheet names,
whether the category structure is spelled out on a sheet of its own or only
implied by the sections of the year grids, and whether a month has rows in it or
just the totals the sheet cached. So a workbook is never classified; it is
measured, and every stage does the most it can with what is actually there.

The last part matters most. A hand-kept spreadsheet holds real rows only for
recent months and keeps its earlier history as cached aggregates. Every source
row is copied unchanged; when a grid total differs, a separate synthetic
"Migration" correction closes the gap. That preserves hand-maintained formula
adjustments while making budgeted / outflows / balance / available figures
survive the move.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from io import BytesIO

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.worksheet import Worksheet

from monori.server.app.workbook import spec
from monori.server.app.workbook.catalog import (
    _build_catalog,
    _collect_budgets,
    _SheetData,
)
from monori.server.app.workbook.models import (
    ParsedWorkbook,
    WorkbookTransaction,
)
from monori.server.app.workbook.models import (
    WorkbookBudget as WorkbookBudgetRow,
)
from monori.server.app.workbook.models import (
    WorkbookCategory as WorkbookCategoryRow,
)
from monori.server.app.workbook.models import (
    WorkbookGroup as WorkbookGroupRow,
)
from monori.server.app.workbook.models import (
    WorkbookParseError as WorkbookParseErrorRow,
)
from monori.server.app.workbook.models import (
    WorkbookTransaction as WorkbookTransactionRow,
)
from monori.server.app.workbook.reconciliation import _Reconciliation
from monori.server.app.workbook.sheet_values import (
    DEFAULT_CURRENCY,
    YEAR_RE,
    WorkbookError,
    YearSheetRow,
)
from monori.server.app.workbook.transaction_sheet import (
    _parse_keywords,
    _parse_transactions,
    _tx_header_index,
)
from monori.server.app.workbook.year_grid import (
    _find_layout,
    _parse_year_sheet,
)


def account_slot(tx: WorkbookTransaction) -> str:
    """
    Which account a row must land on. A card marker alone is not enough: the.

    same marker can carry rows in more than one currency (interest on a foreign.
    balance arrives with no card number at all), and an amount only means
    anything on an account held in that currency. Marker and currency together
    are the unit the user maps.
    """
    return f"{tx.currency or DEFAULT_CURRENCY}:{tx.marker}"


def parse_workbook(data: bytes) -> ParsedWorkbook:
    """
    Handle Returns {groups, categories, transactions, budgets, warnings, errors} for any.

    budget workbook — see the module docstring for how the shape is discovered.
    """
    try:
        wb = load_workbook(BytesIO(data), data_only=True)
    except Exception as exc:
        msg = f"not a readable .xlsx workbook: {exc}"
        raise WorkbookError(msg) from exc
    try:
        return _parse(wb)
    finally:
        wb.close()


def _parse(wb: Workbook) -> ParsedWorkbook:
    warnings: list[str] = []
    errors: list[WorkbookParseErrorRow] = []
    sheets = _parse_sheets(wb, warnings, errors)
    catalog = _build_catalog(wb, sheets, warnings)
    for transaction in sheets.transactions:
        name = transaction.monori_category
        if (
            name
            and not transaction.monori_category_group
            and len(catalog.category_groups.get(name, set())) > 1
        ):
            errors.append(
                WorkbookParseErrorRow(
                    row=0,
                    error=f"ambiguous legacy category {name!r}; add Monori Category Group",
                )
            )
    if not sheets.has_years:
        return _result(
            _ParsedRows(catalog.groups, catalog.categories, sheets.transactions, []),
            warnings,
            errors,
        )
    income_category = catalog.income_category()
    budgets = _collect_budgets(sheets, catalog)
    reconciliation = _Reconciliation(sheets, catalog, sheets.transactions, budgets, income_category)
    synthetic, reconciliation_warnings = reconciliation.run()
    warnings.extend(reconciliation_warnings)

    return _result(
        _ParsedRows(catalog.groups, catalog.categories, sheets.transactions + synthetic, budgets),
        warnings,
        errors,
    )


def _parse_sheets(
    wb: Workbook,
    warnings: list[str],
    errors: list[WorkbookParseErrorRow],
) -> _SheetData:
    tx_ws = _transaction_sheet(wb)
    tx_idx = _tx_header_index(tx_ws)
    transactions = _parse_transactions(tx_ws, warnings, errors)
    if tx_idx is None:
        msg = "Transactions sheet is missing required columns"
        raise WorkbookError(msg)
    archive_years, plain_sheets = _parse_year_sheets(wb, warnings)
    live_years = {
        year: parsed for year, parsed in plain_sheets.items() if year not in archive_years
    }
    _warn_unknown_sheets(wb, warnings)
    first_live = min(live_years) if live_years else None
    seam_year = -1 if first_live is None else first_live - 1
    return _SheetData(
        transactions,
        _parse_keywords(tx_ws, tx_idx),
        archive_years,
        live_years,
        plain_sheets,
        seam_year,
        plain_sheets.get(seam_year),
    )


def _transaction_sheet(wb: Workbook) -> Worksheet:
    if spec.SHEET_TRANSACTIONS not in wb.sheetnames:
        msg = f"missing required sheet: {spec.SHEET_TRANSACTIONS}"
        raise WorkbookError(msg)
    return wb[spec.SHEET_TRANSACTIONS]


def _parse_year_sheets(
    wb: Workbook,
    warnings: list[str],
) -> tuple[dict[int, YearSheetRow], dict[int, YearSheetRow]]:
    archive_years: dict[int, YearSheetRow] = {}
    plain_sheets: dict[int, YearSheetRow] = {}
    for name in wb.sheetnames:
        year_match = YEAR_RE.match(name)
        if not year_match:
            continue
        ws = wb[name]
        if not hasattr(ws, "iter_rows"):
            continue
        layout = _find_layout(ws)
        if layout is None:
            warnings.append(f"{name}: unrecognized year sheet layout, ignored")
            continue
        parsed = _parse_year_sheet(ws, int(year_match.group(1)), layout)
        destination = archive_years if year_match.group(2) else plain_sheets
        destination[parsed.year] = parsed
    return archive_years, plain_sheets


def _warn_unknown_sheets(wb: Workbook, warnings: list[str]) -> None:
    known_sheets = {spec.SHEET_CATEGORIES, spec.SHEET_TRANSACTIONS, spec.SHEET_DASHDATA}
    warnings.extend(
        f"unknown sheet ignored: {name}"
        for name in wb.sheetnames
        if name not in known_sheets and not YEAR_RE.match(name)
    )


@dataclass(slots=True)
class _ParsedRows:
    groups: Iterable[WorkbookGroupRow]
    categories: Iterable[WorkbookCategoryRow]
    transactions: Iterable[WorkbookTransactionRow]
    budgets: Iterable[WorkbookBudgetRow]


def _result(
    rows: _ParsedRows,
    warnings: list[str],
    errors: Iterable[WorkbookParseErrorRow],
) -> ParsedWorkbook:
    return ParsedWorkbook(
        groups=list(rows.groups),
        categories=list(rows.categories),
        transactions=list(rows.transactions),
        budgets=list(rows.budgets),
        warnings=warnings,
        errors=list(errors),
    )
