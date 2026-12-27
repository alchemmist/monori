# Copyright (c) 2026
"""Synthetic statement and fiscal evidence, with no network or connector session."""

from datetime import date

from pydantic import ConfigDict
from pydantic.dataclasses import dataclass

from monori.server.app.fns import Receipt, receipt_from_fiscal
from monori.server.app.importer import ImportRow, parse_statement


def statement(month: date) -> str:
    """Shift the existing two-row paste sample as a unit into a complete month."""
    first = month.replace(day=5).strftime("%d.%m.%Y")
    second = month.replace(day=6).strftime("%d.%m.%Y")
    return (
        f"{first} 10:00:00\t{first}\t*1\tOK\t-100,00\tRUB\t-100,00\tRUB\t\t"
        "Super\t5411\tLenta\t0\t0\t-100,00\n"
        f"{second} 11:00:00\t{second}\t*1\tOK\t-200,00\tRUB\t-200,00\tRUB\t\t"
        "Super\t5411\tOkey\t0\t0\t-200,00\n"
    )


STATEMENT = statement(date(2026, 1, 1))
IMPORT_KEYS = ("statement.lenta", "statement.okey")
IMPORT_ACCOUNT = "account.main"
IMPORT_CATEGORY = "food"


def parse_sample(text: str) -> tuple[ImportRow, ImportRow]:
    """Keep operation times and settlement metadata from the production parser."""
    rows, errors = parse_statement(text)
    if errors or len(rows) != len(IMPORT_KEYS):
        msg = "Invalid two-row household statement"
        raise ValueError(msg)
    return rows[0], rows[1]


def _rub(kopecks: int) -> str:
    return f"{kopecks // 100}.{kopecks % 100:02d}"


def _purchase(number: int, row: ImportRow, *, cash: int = 0, card: bool = True) -> Receipt:
    paid = abs(row.amount) if card else 0
    return receipt_from_fiscal(
        {
            "fiscalDriveNumber": "0",
            "fiscalDocumentNumber": number,
            "fiscalSign": "0",
            "operationType": 1,
            "dateTime": row.date,
            "totalSum": _rub(paid + cash),
            "ecashTotalSum": _rub(paid),
            "user": f"Synthetic {row.description}",
            "retailPlace": "Campus market",
        }
    )


@dataclass(frozen=True, config=ConfigDict(strict=True, extra="forbid"))
class Evidence:
    """Private source materials. Receipts annotate purchases, never create extra debits."""

    text: str
    receipts: tuple[Receipt, ...]


def evidence(month: date) -> Evidence:
    """One unique card match, two competing slips and one all-cash purchase."""
    text = statement(month)
    first, second = parse_sample(text)
    return Evidence(
        text,
        (
            _purchase(1, first, cash=2500),
            _purchase(2, second),
            _purchase(3, second),
            _purchase(4, second, cash=7250, card=False),
        ),
    )
