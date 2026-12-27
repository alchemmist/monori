# Copyright (c) 2026
"""Transaction column discovery and statement row parsing."""

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass, field

from openpyxl.cell.cell import Cell, MergedCell
from openpyxl.worksheet.worksheet import Worksheet

from monori.server.app.importer import parse_amount_kop, parse_date
from monori.server.app.workbook.models import (
    WorkbookParseError as WorkbookParseErrorRow,
)
from monori.server.app.workbook.models import (
    WorkbookTransaction as WorkbookTransactionRow,
)
from monori.server.app.workbook.sheet_values import (
    DEFAULT_CURRENCY,
    KNOWN_TX_HEADERS,
    SIDE_TABLE_SCAN_ROWS,
    TX_ALIASES,
    TX_REQUIRED,
    WorkbookError,
    _kop,
    _s,
    _unquote,
)


def _tx_header_index(ws: Worksheet) -> dict[str, int] | None:
    header = next(ws.iter_rows(min_row=1, max_row=1), None)
    if header is None:
        return None
    index: dict[str, int] = {}
    for i, cell in enumerate(header):
        name = _s(cell)
        if name:
            index.setdefault(name, i)
    return index


def _parse_dt(cell: Cell | MergedCell | None) -> dt.datetime | None:
    value = None if cell is None else cell.value
    if isinstance(value, dt.datetime):
        return value
    if isinstance(value, dt.date):
        return dt.datetime.combine(value, dt.time.min)
    text = _s(cell)
    if not text:
        return None
    parsed = parse_date(text)
    if parsed:
        return parsed.replace(tzinfo=None)
    try:
        return dt.datetime.fromisoformat(text)
    except ValueError:
        return None


def _amount(cell: Cell | MergedCell | None) -> int | None:
    """Kopecks from a cell that may be a number, a formatted string, or blank."""
    kop = _kop(cell)
    if kop is not None:
        return kop
    text = _s(cell)
    return parse_amount_kop(text) if text else None


def _tx_columns(idx: Mapping[str, int]) -> dict[str, int | None]:
    """Which column, if any, holds each field this reader knows how to use."""
    return {
        field: next((idx[name] for name in names if name in idx), None)
        for field, names in TX_ALIASES.items()
    }


@dataclass(slots=True)
class _TransactionReader:
    columns: dict[str, int | None]
    category_column: int

    def cell(
        self,
        row: tuple[Cell | MergedCell, ...],
        field: str,
    ) -> Cell | MergedCell | None:
        column = self.columns[field]
        return row[column] if column is not None and column < len(row) else None

    def text(self, row: tuple[Cell | MergedCell, ...], field: str) -> str:
        return _unquote(_s(self.cell(row, field)))

    def category(self, row: tuple[Cell | MergedCell, ...]) -> str:
        return _unquote(_s(row[self.category_column])) if self.category_column < len(row) else ""


def _transaction_reader(ws: Worksheet) -> _TransactionReader:
    index = _tx_header_index(ws)
    if index is None:
        msg = "Transactions sheet is empty"
        raise WorkbookError(msg)
    columns = _tx_columns(index)
    _require_transaction_columns(columns)
    category_column = columns["category"]
    return _TransactionReader(
        columns,
        category_column if category_column is not None else _category_col(ws, index),
    )


def _require_transaction_columns(columns: Mapping[str, int | None]) -> None:
    missing = [TX_ALIASES[field][0] for field in TX_REQUIRED if columns[field] is None]
    if columns["pay_amount"] is not None and TX_ALIASES["amount"][0] in missing:
        missing.remove(TX_ALIASES["amount"][0])
    if missing:
        msg = f"Transactions sheet is missing required columns: {missing}"
        raise WorkbookError(msg)


@dataclass(slots=True)
class _TransactionParseState:
    errors: list[WorkbookParseErrorRow]
    rows: list[WorkbookTransactionRow] = field(default_factory=list)
    seen: set[tuple[str, int, str, str, str]] = field(default_factory=set)
    skipped_status: int = 0
    foreign: dict[str, int] = field(default_factory=dict)
    duplicates: int = 0

    def consume(
        self,
        reader: _TransactionReader,
        row: tuple[Cell | MergedCell, ...],
        number: int,
    ) -> None:
        if _blank_transaction_row(row) or self._skipped_status(reader, row):
            return
        transaction = self._transaction(reader, row, number)
        if transaction is None:
            return
        if transaction.currency != DEFAULT_CURRENCY:
            self.foreign[transaction.currency] = self.foreign.get(transaction.currency, 0) + 1
        key = _transaction_key(transaction)
        if key in self.seen:
            self.duplicates += 1
            return
        self.seen.add(key)
        self.rows.append(transaction)

    def _skipped_status(
        self,
        reader: _TransactionReader,
        row: tuple[Cell | MergedCell, ...],
    ) -> bool:
        if _s(reader.cell(row, "status")).upper() in ("OK", ""):
            return False
        self.skipped_status += 1
        return True

    def _transaction(
        self,
        reader: _TransactionReader,
        row: tuple[Cell | MergedCell, ...],
        number: int,
    ) -> WorkbookTransactionRow | None:
        date = _parse_dt(reader.cell(row, "date"))
        amount, currency = _transaction_amount(reader, row)
        description = reader.text(row, "description")
        if date is None or amount is None:
            if date is not None or amount is not None or description:
                self.errors.append(
                    WorkbookParseErrorRow(row=number, error="unparseable date or amount")
                )
            return None
        return WorkbookTransactionRow(
            date=date.strftime("%Y-%m-%dT%H:%M:%S"),
            amount=amount,
            description=description,
            currency=(currency or DEFAULT_CURRENCY).upper(),
            bank_category=reader.text(row, "bank_category"),
            mcc=reader.text(row, "mcc"),
            comment=reader.text(row, "comment"),
            monori_category_group=reader.text(row, "category_group"),
            monori_category=reader.category(row),
            marker=reader.text(row, "card") or reader.text(row, "account"),
        )


def _blank_transaction_row(row: tuple[Cell | MergedCell, ...]) -> bool:
    return all(_s(cell) == "" for cell in row)


def _transaction_amount(
    reader: _TransactionReader,
    row: tuple[Cell | MergedCell, ...],
) -> tuple[int | None, str]:
    amount = _amount(reader.cell(row, "pay_amount"))
    currency = _s(reader.cell(row, "pay_currency"))
    if amount is None:
        amount = _amount(reader.cell(row, "amount"))
        currency = _s(reader.cell(row, "currency"))
    return amount, currency or _s(reader.cell(row, "currency"))


def _transaction_key(transaction: WorkbookTransactionRow) -> tuple[str, int, str, str, str]:
    return (
        transaction.date,
        transaction.amount,
        transaction.description,
        transaction.marker,
        transaction.currency,
    )


def _parse_transactions(
    ws: Worksheet,
    warnings: list[str],
    errors: list[WorkbookParseErrorRow],
) -> list[WorkbookTransactionRow]:
    reader = _transaction_reader(ws)
    state = _TransactionParseState(errors)
    for n, row in enumerate(ws.iter_rows(min_row=2), start=2):
        state.consume(reader, row, n)
    if state.duplicates:
        warnings.append(
            f"Transactions: {state.duplicates} rows identical in date, amount, description and card"
            " — kept once",
        )
    if state.skipped_status:
        warnings.append(f"Transactions: {state.skipped_status} non-OK rows skipped")
    for code, count in sorted(state.foreign.items()):
        warnings.append(
            f"Transactions: {count} rows in {code} — they need an account held in {code} "
            "to land on",
        )
    return state.rows


def _known_max_col(idx: Mapping[str, int]) -> int:
    return max((i for h, i in idx.items() if h in KNOWN_TX_HEADERS), default=-1)


def _find_keyword_block(ws: Worksheet, idx: Mapping[str, int]) -> int | None:
    """
    Locates the `category name | pipe-separated keywords` side table by.

    content: the column pair (right of the known bank headers) with the most.
    rows whose second cell contains a pipe. Purely positional lookup broke on
    the live file — the table starts at row 1, so its own cells pollute the
    header index and shift any fixed offset.
    """
    start = _known_max_col(idx) + 1
    scores: dict[int, int] = {}
    for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row, SIDE_TABLE_SCAN_ROWS)):
        for base in range(start, len(row) - 1):
            if _s(row[base]) and "|" in _s(row[base + 1]):
                scores[base] = scores.get(base, 0) + 1
    if not scores:
        return None
    return max(scores, key=lambda b: (scores[b], -b))


def _category_col(ws: Worksheet, idx: Mapping[str, int]) -> int:
    """
    Handle The per-row category lives right of the known bank headers and left of the.

    keyword table — but the live template puts *two* columns there: the keyword.
    rules compute a guess in the first, and the second either carries that guess
    through or replaces it with what the user typed by hand. Only the second one
    is what the sheet's own totals are built from, so it is the truth: a hand
    label wins outright, and the automatic guess only survives where the user let
    it. Taking the first populated column instead left 56% of the rows here
    uncategorized.

    Picking the fullest column finds it without hardcoding an offset, and still
    works for our own exporter, which writes a single column.
    """
    start = _known_max_col(idx) + 1
    stop = _find_keyword_block(ws, idx)
    stop_col = ws.max_column if stop is None else stop
    filled: dict[int, int] = {}
    for row in ws.iter_rows(min_row=2, max_row=min(ws.max_row, SIDE_TABLE_SCAN_ROWS)):
        for c in range(start, min(stop_col, len(row))):
            if _s(row[c]):
                filled[c] = filled.get(c, 0) + 1
    if not filled:
        return _known_max_col(idx) + 2
    return max(filled, key=lambda c: (filled[c], c))


def _parse_keywords(ws: Worksheet, idx: Mapping[str, int]) -> dict[str, str]:
    """
    Handle Reads the keyword side table (see _find_keyword_block): category name |.

    pipe-separated keywords, starting at row 1.
    """
    base = _find_keyword_block(ws, idx)
    base_col = _known_max_col(idx) + 3 if base is None else base
    keywords: dict[str, str] = {}
    for row in ws.iter_rows(min_row=1):
        if base_col >= len(row):
            continue
        name = _s(row[base_col])
        kws = _s(row[base_col + 1]) if base_col + 1 < len(row) else ""
        if name and kws and ("|" in kws or len(kws) > 1):
            keywords.setdefault(name, kws)
    return keywords
