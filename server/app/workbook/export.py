# Copyright (c) 2026
"""
Builds the YNAB-style export workbook from a snapshot dict.

The workbook layout (sheet names, glyphs, column orders) is defined in
``spec.py`` and shared with the future spreadsheet importer so the two
directions never drift. The visual language — a slate header band, mint
summary rows, blue group bands, grid borders and a red/green balance — is
lifted from the reference template so the export reads as a designed document
rather than a raw dump.
"""

import datetime as dt
import json
from collections import defaultdict
from dataclasses import dataclass
from io import BytesIO

import monori_mfk
from openpyxl import Workbook
from openpyxl.cell.cell import Cell
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet
from pydantic import TypeAdapter

from monori.server.app.deps import (
    CategoryResponse,
    SnapshotResponse,
    TransactionResponse,
)
from monori.server.app.workbook import spec


@dataclass(frozen=True, slots=True)
class EffectiveTransaction:
    """Represent EffectiveTransaction."""

    id: int | str
    date: str
    account_id: int
    amount: int
    currency: str
    bank_category: str
    mcc: str
    description: str
    category_id: int | None
    comment: str
    transfer_id: str | None


BOLD = Font(bold=True)
CENTER = Alignment(horizontal="center")

HEADER_FONT = Font(bold=True, color="FFFFFFFF")
HEADER_FILL = PatternFill("solid", fgColor="FF3C464D")
SUMMARY_FONT = Font(bold=True, color="FF434343")
SUMMARY_FILL = PatternFill("solid", fgColor="FFEEF5E7")
GROUP_FILL = PatternFill("solid", fgColor="FFE6F4FB")
NUMBER_FONT = Font(color="FF434343")
POSITIVE_FONT = Font(color="FF4F7A00")
NEGATIVE_FONT = Font(color="FFC0392B")
_GRID_SIDE = Side(style="thin", color="FFD9D9D9")
GRID_BORDER = Border(left=_GRID_SIDE, right=_GRID_SIDE, top=_GRID_SIDE, bottom=_GRID_SIDE)


def _parse_dt(value: str) -> dt.datetime:
    try:
        return dt.datetime.fromisoformat(value)
    except ValueError:
        return dt.datetime.fromisoformat(value[:10])


def _text(value: str) -> str:
    if value.startswith(("=", "+", "@")):
        return "'" + value
    return value


def _style_header(ws: Worksheet, row: int) -> None:
    for cell in ws[row]:
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL


def _fill_band(ws: Worksheet, row: int, last_col: int, fill: PatternFill, font: Font) -> None:
    for c in range(1, last_col + 1):
        cell = ws.cell(row=row, column=c)
        cell.fill = fill
        cell.font = font


def _balance_font(kop: int) -> Font:
    if kop > 0:
        return POSITIVE_FONT
    if kop < 0:
        return NEGATIVE_FONT
    return NUMBER_FONT


def _money_cell(ws: Worksheet, row: int, col: int, kop: int) -> Cell:
    cell = ws.cell(row=row, column=col, value=spec.kop_to_rub(kop))
    cell.number_format = spec.MONEY_FORMAT
    cell.font = NUMBER_FONT
    cell.border = GRID_BORDER
    return cell


def _categories_sheet(ws: Worksheet, snap: SnapshotResponse) -> None:
    ws.title = spec.SHEET_CATEGORIES
    ws.append(spec.CATEGORY_HEADERS)
    _style_header(ws, 1)
    by_group = defaultdict(list)
    for cat in snap.categories:
        by_group[cat.group_id].append(cat)
    for group in snap.groups:
        display = spec.group_display(group.name, group.kind)
        for cat in by_group[group.id]:
            ws.append([group.sort, _text(display), _text(cat.name), _text(cat.keywords)])
    ws.append([])
    ws.append(spec.GROUP_HEADERS)
    _style_header(ws, ws.max_row)
    for group in snap.groups:
        ws.append(
            [
                _text(spec.group_display(group.name, group.kind)),
                group.sort,
                spec.group_type(group.kind),
            ],
        )
    ws.freeze_panes = "A2"


def _effective_transaction(tx: TransactionResponse) -> EffectiveTransaction:
    return EffectiveTransaction(
        id=tx.id,
        date=tx.date,
        account_id=tx.account_id,
        amount=tx.amount,
        currency=tx.currency,
        bank_category=tx.bank_category,
        mcc=tx.mcc,
        description=tx.description,
        category_id=tx.category_id,
        comment=tx.comment,
        transfer_id=tx.transfer_id,
    )


def _effective_transactions(snap: SnapshotResponse) -> list[EffectiveTransaction]:
    """Yield categorized split parts instead of their uncategorized container."""
    effective: list[EffectiveTransaction] = []
    for tx in snap.transactions:
        if not tx.splits:
            effective.append(_effective_transaction(tx))
            continue
        effective.extend(
            [
                EffectiveTransaction(
                    id=f"{tx.id}:{part.id}",
                    date=tx.date,
                    account_id=tx.account_id,
                    amount=part.amount,
                    currency=tx.currency,
                    bank_category=tx.bank_category,
                    mcc=tx.mcc,
                    description=tx.description,
                    category_id=part.category_id,
                    comment=part.comment,
                    transfer_id=tx.transfer_id,
                )
                for part in tx.splits
            ],
        )
    return effective


def _transactions_sheet(
    ws: Worksheet,
    snap: SnapshotResponse,
    cat_identity: dict[int, tuple[str, str]],
    acct_names: dict[int, str],
    acct_currency: dict[int, str],
) -> None:
    ws.append(spec.TRANSACTION_HEADERS)
    _style_header(ws, 1)
    row = 2
    for tx in _effective_transactions(snap):
        dt = _parse_dt(tx.date)
        currency = tx.currency or acct_currency.get(tx.account_id, "RUB")
        rub = spec.kop_to_rub(tx.amount)
        ws.cell(row=row, column=1, value=dt.strftime("%d.%m.%Y %H:%M:%S"))
        ws.cell(row=row, column=2, value=dt.strftime("%d.%m.%Y"))
        ws.cell(row=row, column=3, value=dt.strftime("%d.%m.%Y"))
        ws.cell(row=row, column=4, value="")
        ws.cell(row=row, column=5, value="OK")
        _money_cell(ws, row, 6, tx.amount)
        ws.cell(row=row, column=7, value=currency)
        ws.cell(row=row, column=8, value=spec.amount_display(rub, currency))
        ws.cell(row=row, column=9, value=currency)
        ws.cell(row=row, column=10, value="")
        ws.cell(row=row, column=11, value=_text(tx.bank_category))
        ws.cell(row=row, column=12, value=_text(tx.mcc))
        ws.cell(row=row, column=13, value=_text(tx.description))
        category_id = tx.category_id
        category_group, category_name = (
            cat_identity.get(category_id, ("", "")) if category_id is not None else ("", "")
        )
        ws.cell(row=row, column=14, value=_text(category_group))
        ws.cell(row=row, column=15, value=_text(category_name))
        ws.cell(row=row, column=16, value=_text(acct_names.get(tx.account_id, "")))
        ws.cell(row=row, column=17, value=_text(tx.comment))
        row += 1
    ws.freeze_panes = "A2"


@dataclass
class _Line:
    cells: list[tuple[int, int, int]]
    total: int
    average: int


@dataclass
class _Year:
    categories: dict[int, _Line]
    summary: _Line


@dataclass
class _Month:
    income: int
    expense: int
    cumulative_net: int


@dataclass
class _Report:
    years: dict[int, _Year]
    totals: dict[int, dict[int, int]]
    monthly: dict[str, _Month]


class ExportError(ValueError):
    """The ledger cannot be projected as a single financial workbook."""


def _report(snap: SnapshotResponse) -> _Report:
    snapshot = TypeAdapter(SnapshotResponse).dump_python(snap, mode="json", by_alias=True)
    response = json.loads(monori_mfk.calculate(json.dumps({"workbook": snapshot})))
    if "error" in response:
        raise ExportError(response["error"]["code"])
    return TypeAdapter(_Report).validate_python(response["value"])


def _year_sheet(ws: Worksheet, snap: SnapshotResponse, year: _Year) -> None:
    total_col = _year_headers(ws)
    by_group: defaultdict[int, list[CategoryResponse]] = defaultdict(list)
    for category in snap.categories:
        by_group[category.group_id].append(category)
    row = 4
    for group in snap.groups:
        if not by_group[group.id]:
            continue
        ws.cell(row=row, column=1, value=_text(spec.group_display(group.name, group.kind)))
        _fill_band(ws, row, total_col + 1, GROUP_FILL, BOLD)
        row += 1
        for category in by_group[group.id]:
            ws.cell(row=row, column=1, value=_text(category.name))
            _write_line(ws, row, total_col, year.categories[category.id])
            row += 1
        row += 1
    ws.cell(row=3, column=1, value="Month Summary")
    _write_line(ws, 3, total_col, year.summary)
    _fill_band(ws, 3, total_col + 1, SUMMARY_FILL, SUMMARY_FONT)
    for index, (_, _, balance) in enumerate(year.summary.cells):
        ws.cell(row=3, column=4 + index * 3).font = _balance_font(balance)
    _style_year_sheet(ws, total_col)


def _write_line(ws: Worksheet, row: int, total_col: int, line: _Line) -> None:
    for index, (budgeted, out, balance) in enumerate(line.cells):
        col = 2 + index * 3
        _money_cell(ws, row, col, budgeted)
        _money_cell(ws, row, col + 1, out)
        _money_cell(ws, row, col + 2, balance).font = _balance_font(balance)
    _money_cell(ws, row, total_col, line.total)
    _money_cell(ws, row, total_col + 1, line.average)


def _year_headers(ws: Worksheet) -> int:
    for m in range(12):
        col = 2 + m * 3
        head = ws.cell(row=1, column=col, value=spec.MONTHS[m])
        head.alignment = CENTER
        ws.merge_cells(start_row=1, start_column=col, end_row=1, end_column=col + 2)
        for i, label in enumerate(spec.MONTH_COLS):
            ws.cell(row=2, column=col + i, value=label)
    total_col = 2 + 12 * 3
    ws.cell(row=1, column=total_col, value="Total")
    ws.cell(row=1, column=total_col + 1, value="Average")
    return total_col


def _style_year_sheet(ws: Worksheet, total_col: int) -> None:
    _fill_band(ws, 1, total_col + 1, HEADER_FILL, HEADER_FONT)
    ws.cell(row=1, column=2).alignment = CENTER
    _fill_band(ws, 2, total_col + 1, HEADER_FILL, HEADER_FONT)

    ws.freeze_panes = "B3"
    ws.column_dimensions["A"].width = 24
    for c in range(2, total_col + 2):
        ws.column_dimensions[get_column_letter(c)].width = 11


def _dashdata_sheet(ws: Worksheet, snap: SnapshotResponse, report: _Report) -> None:
    ws.append(spec.DASH_HEADERS)
    _style_header(ws, 1)
    ws.freeze_panes = "A2"
    for row, (period, month) in enumerate(sorted(report.monthly.items()), 2):
        ws.cell(row=row, column=1, value=period)
        _money_cell(ws, row, 2, month.income)
        _money_cell(ws, row, 3, month.expense)
        ws.cell(
            row=row, column=4, value=round(month.expense / month.income, 2) if month.income else ""
        )
        _money_cell(ws, row, 5, month.cumulative_net)
    years = sorted(report.totals)
    if years:
        row = ws.max_row + 2
        ws.cell(row=row, column=1, value="Category").font = BOLD
        for i, year in enumerate(years):
            ws.cell(row=row, column=2 + i, value=year).font = BOLD
        for cat in snap.categories:
            row += 1
            ws.cell(row=row, column=1, value=_text(cat.name))
            for i, year in enumerate(years):
                total = report.totals[year].get(cat.id, 0)
                _money_cell(ws, row, 2 + i, total)


def build_workbook(snap: SnapshotResponse) -> Workbook:
    """Handle build workbook."""
    group_names = {group.id: group.name for group in snap.groups}
    cat_identity = {
        category.id: (group_names[category.group_id], category.name) for category in snap.categories
    }
    acct_names = {a.id: a.name for a in snap.accounts}
    acct_currency = {a.id: a.currency for a in snap.accounts}
    wb = Workbook()
    active = wb.active
    if active is None:
        msg = "workbook has no active worksheet"
        raise RuntimeError(msg)
    _categories_sheet(active, snap)
    _transactions_sheet(
        wb.create_sheet(spec.SHEET_TRANSACTIONS),
        snap,
        cat_identity,
        acct_names,
        acct_currency,
    )
    try:
        report = _report(snap)
    except ExportError as exc:
        if str(exc) != "currency_mismatch":
            raise
        notice = wb.create_sheet("Export notes", 0)
        notice.append(["Budget and analytics omitted: accounts have different currencies."])
        wb.active = notice
        return wb
    for year, data in sorted(report.years.items()):
        _year_sheet(wb.create_sheet(str(year)), snap, data)
    _dashdata_sheet(wb.create_sheet(spec.SHEET_DASHDATA), snap, report)
    return wb


def workbook_bytes(snap: SnapshotResponse) -> bytes:
    """Handle workbook bytes."""
    buf = BytesIO()
    build_workbook(snap).save(buf)
    return buf.getvalue()
