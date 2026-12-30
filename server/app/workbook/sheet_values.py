# Copyright (c) 2026
"""Shared workbook row contracts and cell conversions."""

import calendar
import datetime as dt
import math
import re
from dataclasses import dataclass, field
from typing import Literal

from openpyxl.cell.cell import Cell, MergedCell

from monori.server.app.workbook import spec


@dataclass(slots=True)
class YearCategoryRow:
    """Represent YearCategoryRow."""

    group: str
    budgets: dict[int, int] = field(default_factory=dict)
    outflows: dict[int, int] = field(default_factory=dict)
    balances: dict[int, int] = field(default_factory=dict)


@dataclass(slots=True)
class YearSheetRow:
    """Represent YearSheetRow."""

    year: int
    months: list[int]
    cats: dict[tuple[str, str], YearCategoryRow]
    income: dict[int, int]
    available: dict[int, int]
    seeds: dict[int, int]
    seed: int | None
    sections: list["YearSection"]


@dataclass(slots=True)
class YearSection:
    """Represent YearSection."""

    name: str
    kind: str
    rows: list[tuple[int, str]]


type CategoryKey = tuple[str, str]


def _year_entry(source: YearSheetRow, key: CategoryKey) -> YearCategoryRow | None:
    return source.cats.get(key)


@dataclass(slots=True)
class LayoutRow:
    """Represent LayoutRow."""

    header_row: int
    bases: list[int]
    out_off: int
    bal_off: int
    label_col: int
    start_month: int


YEAR_RE = re.compile(r"^(\d{4})(_archive)?$")


TX_ALIASES = {
    "date": ("Дата операции", "Date", "Operation date"),
    "card": ("Номер карты", "Card"),
    "account": ("Account",),
    "status": ("Статус", "Status"),
    "amount": ("Operation amount", "Сумма операции", "Amount"),
    "currency": ("Валюта операции", "Transaction currency"),
    "pay_amount": ("Сумма платежа", "Payment amount"),
    "pay_currency": ("Валюта платежа", "Payment currency"),
    "bank_category": ("Категория", "Category"),
    "mcc": ("MCC",),
    "description": ("Описание", "Description", "Transaction description"),
    "category": ("Monori Category",),
    "category_group": ("Monori Category Group",),
    "comment": ("Comment",),
}


TX_REQUIRED = ("date", "amount")


MONTH_ABBREVS = {
    "ЯНВ": 1,
    "ФЕВ": 2,
    "МАР": 3,
    "АПР": 4,
    "МАЙ": 5,
    "МАЯ": 5,
    "ИЮН": 6,
    "ИЮЛ": 7,
    "АВГ": 8,
    "СЕН": 9,
    "ОКТ": 10,
    "НОЯ": 11,
    "ДЕК": 12,
    "JAN": 1,
    "FEB": 2,
    "MAR": 3,
    "APR": 4,
    "MAY": 5,
    "JUN": 6,
    "JUL": 7,
    "AUG": 8,
    "SEP": 9,
    "OCT": 10,
    "NOV": 11,
    "DEC": 12,
}


KNOWN_TX_HEADERS = (
    *tuple(name for names in TX_ALIASES.values() for name in names if name != "Category"),
    "Дата платежа",
    "Кэшбэк",
    "Бонусы (включая кэшбэк)",
    "Округление на инвесткопилку",
    "Сумма операции с округлением",
)


SIDE_TABLE_SCAN_ROWS = 500


BUDGET_HEADERS = ("Бюджет", "Budgeted")


OUTFLOW_HEADERS = ("Расход", "Outflows")


BALANCE_HEADERS = ("Баланс", "Balance")


LABEL_HEADERS = ("Категория", "Категории", "Category", "Categories")


SKIP_LABELS = (*LABEL_HEADERS, "Month Summary", "Total", "Итого")


DEFAULT_CURRENCY = "RUB"


MIN_LAYOUT_BASES = 2


MONTHS_IN_YEAR = 12


INCOME_GROUP = "Inflow"


INCOME_CATEGORY = "Income"


OTHER_GROUP = "Other"


OPENING_DESCRIPTION = "Opening balance"


ADJUST_TOLERANCE_KOP = 2


VERIFY_TOLERANCE_KOP = 5


class WorkbookError(Exception):
    """Represent WorkbookError."""


def _group_kind(value: str | None) -> Literal["income", "expense"] | None:
    if value is None:
        return None
    return "income" if value == "income" else "expense"


def _s(cell: Cell | MergedCell | None) -> str:
    value = None if cell is None else cell.value
    if value is None:
        return ""
    return str(value).strip()


SUM_FORMULA_RE = re.compile(r"^=[-+]?\d+(\.\d+)?([-+]\d+(\.\d+)?)*$")


def _kop(cell: Cell | MergedCell | None) -> int | None:
    """
    Convert a workbook cell to kopecks.

    Sum cent-exact terms without binary floating point. For fractional kopecks,
    follow the workbook convention of rounding the sum, not individual terms.
    """
    value = None if cell is None else cell.value
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        cleaned = re.sub(r"[\s\u00a0\u202f]", "", value).replace(",", ".")
        formula = SUM_FORMULA_RE.fullmatch(cleaned)
        terms = re.findall(r"[-+]?\d+(?:\.\d+)?", cleaned[1:]) if formula else [cleaned]
        if all(re.fullmatch(r"[-+]?\d{1,18}(?:\.\d{1,2})?", term) for term in terms):
            return sum(_exact_kopecks(term) for term in terms)
        try:
            value = sum(float(term) for term in terms)
        except ValueError:
            return None
    if isinstance(value, int):
        return value * 100
    if not isinstance(value, float) or not math.isfinite(value * 100):
        return None
    return spec.kop_from_rub(value)


def _exact_kopecks(term: str) -> int:
    whole, _, fraction = term.partition(".")
    return int(whole + fraction.ljust(2, "0"))


def _last_day(year: int, month: int) -> dt.date:
    return dt.date(year, month, calendar.monthrange(year, month)[1])


def _stamp(year: int, month: int) -> str:
    return _last_day(year, month).strftime("%Y-%m-%dT12:00:00")


def _month_num(cell: Cell | MergedCell | None) -> int | None:
    abbr = _s(cell).upper()[:3]
    return MONTH_ABBREVS.get(abbr)


def _unquote(value: str) -> str:
    """
    Reverses our exporter's formula-escape and nothing else: a leading.

    apostrophe is stripped only when it guards a formula prefix, so a value that.
    legitimately starts with one survives the round-trip.
    """
    if value.startswith("'") and value[1:].startswith(("=", "+", "@")):
        return value[1:]
    return value


UNBUDGETED_LABELS = ("Not budgeted", "Не заложено")
