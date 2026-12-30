# Copyright (c) 2026
"""
Bank statement parsing and auto-categorization.

The paste format is the bank's statement export: one transaction per line,
tab- or semicolon-separated, dates as dd.mm.yyyy [hh:mm:ss], decimal commas.
Categorization is a faithful port of the sheet's FIND_CATEGORIES: rules are
split into IN/OUT by category-group kind, the transaction sign picks the rule
set, and the first category (in definition order) whose keyword is a
case-insensitive substring of the description wins.
"""

import csv
import hashlib
import re
from collections.abc import Iterable, Mapping
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Literal, overload

from pydantic import ConfigDict
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.server.app.connectors.base import SyncRow
from monori.server.app.value_types import bank_amount

type ImportValue = str | int | bool | None
type RuleValue = str | list[str] | int


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class CategoryDefinition:
    """Represent CategoryDefinition."""

    id: int
    name: str
    keywords: str | None
    group_id: int


COLUMNS = [
    "op_date",
    "pay_date",
    "card",
    "status",
    "op_amount",
    "op_currency",
    "amount",
    "currency",
    "cashback",
    "bank_category",
    "mcc",
    "description",
    "bonuses",
    "rounding",
    "rounded_total",
]
MIN_STATEMENT_COLUMNS = 12

DATE_RE = re.compile(r"^(\d{2})\.(\d{2})\.(\d{4})(?:\s+(\d{2}):(\d{2})(?::(\d{2}))?)?$")


HEADER_FIRST_CELLS = {"дата операции", "op_date", "date", "operation date"}
HEADER_ALIASES = {
    "дата операции": "op_date",
    "operation date": "op_date",
    "op_date": "op_date",
    "сумма платежа": "amount",
    "сумма в валюте счёта": "amount",
    "сумма в валюте счета": "amount",
    "payment amount": "amount",
    "валюта платежа": "currency",
    "валюта счёта": "currency",
    "валюта счета": "currency",
    "payment currency": "currency",
    "сумма операции": "op_amount",
    "operation amount": "op_amount",
    "номер карты": "card",
    "card number": "card",
    "статус": "status",
    "status": "status",
    "категория по-умолчанию": "bank_category",
    "category": "bank_category",
    "категория": "bank_category",
    "категория по умолчанию": "bank_category",
    "bank category": "bank_category",
    "валюта операции": "op_currency",
    "operation currency": "op_currency",
    "transaction currency": "op_currency",
    "currency": "currency",
    "валюта": "currency",
    "mcc": "mcc",
    "описание": "description",
    "description": "description",
}


def _attr_name(key: str) -> str:
    return {
        "accountId": "account_id",
        "categoryId": "category_id",
    }.get(key, key)


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class ParseError:
    """Represent ParseError."""

    line: int
    error: str
    raw: str

    @overload
    def __getitem__(self, key: Literal["line"]) -> int: ...

    @overload
    def __getitem__(self, key: Literal["error"]) -> str: ...

    @overload
    def __getitem__(self, key: Literal["raw"]) -> str: ...

    def __getitem__(self, key: str) -> int | str:
        """Return a parse-error field by its API key."""
        if key == "line":
            return self.line
        if key == "error":
            return self.error
        if key == "raw":
            return self.raw
        raise KeyError(key)

    def to_api_dict(self) -> dict[str, int | str]:
        """Handle to api dict."""
        return asdict(self)


@pydantic_dataclass(config=ConfigDict(extra="forbid", validate_assignment=True))
class ImportRow:
    """Represent ImportRow."""

    date: str
    amount: int
    description: str
    bank_category: str
    mcc: str
    card: str
    account_id: int | None = None
    category_id: int | None = None
    duplicate: bool = False
    hash: str = ""
    currency: str = ""
    comment: str = ""

    @overload
    def __getitem__(self, key: Literal["date"]) -> str: ...

    @overload
    def __getitem__(self, key: Literal["amount"]) -> int: ...

    @overload
    def __getitem__(self, key: Literal["description"]) -> str: ...

    @overload
    def __getitem__(self, key: Literal["bank_category"]) -> str: ...

    @overload
    def __getitem__(self, key: Literal["mcc"]) -> str: ...

    @overload
    def __getitem__(self, key: Literal["card"]) -> str: ...

    @overload
    def __getitem__(self, key: Literal["accountId"]) -> int | None: ...

    @overload
    def __getitem__(self, key: Literal["categoryId"]) -> int | None: ...

    @overload
    def __getitem__(self, key: Literal["duplicate"]) -> bool: ...

    @overload
    def __getitem__(self, key: Literal["hash"]) -> str: ...

    def __getitem__(self, key: str) -> ImportValue:
        """Return an import-row field by its API or internal key."""
        values: dict[str, ImportValue] = self.to_api_dict()
        try:
            return values[key]
        except KeyError:
            snake_key = _attr_name(key)
            if snake_key == "account_id":
                return self.account_id
            if snake_key == "category_id":
                return self.category_id
            raise

    @overload
    def __setitem__(self, key: Literal["accountId"], value: int | None) -> None: ...

    @overload
    def __setitem__(self, key: Literal["categoryId"], value: int | None) -> None: ...

    @overload
    def __setitem__(self, key: Literal["duplicate"], value: bool) -> None: ...

    @overload
    def __setitem__(self, key: Literal["hash"], value: str) -> None: ...

    def __setitem__(self, key: str, value: ImportValue) -> None:
        """Assign an import-row field by its API or internal key."""
        setattr(self, _attr_name(key), value)

    def get(self, key: str, default: ImportValue = None) -> ImportValue:
        """Handle get."""
        try:
            values: dict[str, ImportValue] = self.to_api_dict()
            return values[key]
        except KeyError:
            return default

    def to_api_dict(self) -> dict[str, ImportValue]:
        """Handle to api dict."""
        return {
            "date": self.date,
            "amount": self.amount,
            "description": self.description,
            "bank_category": self.bank_category,
            "mcc": self.mcc,
            "card": self.card,
            "accountId": self.account_id,
            "categoryId": self.category_id,
            "duplicate": self.duplicate,
            "hash": self.hash,
        }

    def to_ingest_dict(self) -> dict[str, ImportValue]:
        """Serialize at the SQLite ingest boundary, which uses snake_case keys."""
        return {
            "date": self.date,
            "amount": self.amount,
            "description": self.description,
            "bank_category": self.bank_category,
            "mcc": self.mcc,
            "category_id": self.category_id,
        }

    def to_sync_dict(self) -> SyncRow:
        """Handle to sync dict."""
        return SyncRow(
            date=self.date,
            amount=self.amount,
            description=self.description,
            bank_category=self.bank_category,
            mcc=self.mcc,
            card=self.card,
            currency=self.currency,
            account_id=self.account_id,
            category_id=self.category_id,
            duplicate=self.duplicate,
            hash=self.hash,
        )


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class CategoryRule:
    """Represent CategoryRule."""

    category_id: int
    name: str
    keywords: list[str]

    @overload
    def __getitem__(self, key: Literal["category_id"]) -> int: ...

    @overload
    def __getitem__(self, key: Literal["name"]) -> str: ...

    @overload
    def __getitem__(self, key: Literal["keywords"]) -> list[str]: ...

    def __getitem__(self, key: str) -> RuleValue:
        """Return a category-rule field by its name."""
        if key == "category_id":
            return self.category_id
        if key == "name":
            return self.name
        if key == "keywords":
            return self.keywords
        raise KeyError(key)


def parse_date(raw: str) -> datetime | None:
    """Handle parse date."""
    m = DATE_RE.match(raw.strip())
    if not m:
        return None
    d, mo, y, hh, mm, ss = m.groups()
    try:
        return datetime(
            int(y), int(mo), int(d), int(hh or 0), int(mm or 0), int(ss or 0), tzinfo=UTC
        )
    except ValueError:
        return None


def parse_amount_kop(raw: str) -> int | None:
    """'-1 500,00' -> -150000 kopecks."""
    decimal = "".join(raw.split()).replace(",", ".")
    decimal = re.sub(r"^([+-]?)\.(?=[0-9])", r"\g<1>0.", decimal)
    return bank_amount(re.sub(r"^([+-]?[0-9]+)\.$", r"\1", decimal))


def tx_hash(account_id: int, date_iso: str, amount_kop: int, description: str) -> str:
    """
    Dedup key of a transaction. Always scoped to the account: the same.

    date/amount/description legitimately occurs on two different accounts.
    (transfer legs, mirrored cards) and must not collide.
    """
    return hashlib.sha256(
        f"{account_id}|{date_iso}|{amount_kop}|{description}".encode(),
    ).hexdigest()


def masked_card(value: str) -> str:
    """Keep only a four-digit card suffix, including leading zeroes."""
    tail = re.search(r"[0-9]{4}$", re.sub(r"[ -]", "", value.strip()))
    return "*" + tail[0] if tail else ""


def _statement_header(parts: list[str]) -> dict[str, int] | None:
    if not parts or DATE_RE.fullmatch(parts[0]):
        return None
    fields = {
        field: index
        for index, part in enumerate(parts)
        if (field := HEADER_ALIASES.get(part.lower())) is not None
    }
    if parts[0].lower() in HEADER_FIRST_CELLS or (
        "op_date" in fields and ("amount" in fields or "op_amount" in fields)
    ):
        return fields
    return None


def _statement_record(parts: list[str], header_map: dict[str, int] | None) -> dict[str, str]:
    if header_map is None:
        rec = dict(zip(COLUMNS, parts + [""] * (len(COLUMNS) - len(parts)), strict=False))
    else:
        rec = {field: parts[index] for field, index in header_map.items() if index < len(parts)}
        rec = {column: rec.get(column, "") for column in COLUMNS}
    return rec


def _append_statement(
    rec: dict[str, str],
    source: tuple[int, str],
    rows: list[ImportRow],
    errors: list[ParseError],
    *,
    settlement: bool,
) -> None:
    ln, line = source
    date = parse_date(rec["op_date"])
    amount = parse_amount_kop(rec["amount"] if settlement else rec["op_amount"])
    if date is None or amount is None:
        errors.append(ParseError(ln, "unparseable date or amount", line[:200]))
        return
    if rec["status"].upper() == "FAILED":
        return
    currency = _statement_currency(rec, settlement=settlement)
    if currency is None:
        errors.append(ParseError(ln, "invalid or missing statement currency", line[:200]))
        return
    date_iso = date.strftime("%Y-%m-%dT%H:%M:%S")
    rows.append(
        ImportRow(
            date=date_iso,
            amount=amount,
            description=rec["description"],
            bank_category=rec["bank_category"],
            mcc=rec["mcc"],
            card=rec["card"],
            currency=currency.upper(),
        ),
    )


def _delimiter(line: str) -> str:
    return "\t" if "\t" in line else ";" if ";" in line else ","


def parse_statement(
    text: str, *, delimiter: str | None = None
) -> tuple[list[ImportRow], list[ParseError]]:
    """
    Handle Returns (rows, errors). Each row: dict with date (ISO), amount (kopecks),.

    description, bank_category, mcc. Accepts both pasted statement rows and a.
    full bank CSV export — a header row is skipped, not reported. Validated exports
    can pin their delimiter; pasted lines retain per-line detection. Hashes are
    not computed here — the account is not known yet; ingestion derives the
    account-scoped hash on insert.
    """
    rows: list[ImportRow] = []
    errors: list[ParseError] = []
    header_map: dict[str, int] | None = None
    for ln, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        delim = delimiter or _delimiter(line)
        parts = [p.strip() for p in next(csv.reader([line.lstrip("\ufeff")], delimiter=delim))]
        if not rows and header_map is None:
            header_map = _statement_header(parts)
            if header_map is not None:
                continue
        if len(parts) < MIN_STATEMENT_COLUMNS:
            errors.append(ParseError(ln, f"expected >=12 columns, got {len(parts)}", line[:200]))
            continue
        _append_statement(
            _statement_record(parts, header_map),
            (ln, line),
            rows,
            errors,
            settlement=header_map is None or "amount" in header_map,
        )
    return rows, errors


def build_rules(
    categories: Iterable[CategoryDefinition],
    groups: Mapping[int, str],
) -> dict[str, list[CategoryRule]]:
    """
    categories: iterable of dicts with name/keywords/group_id;.

    groups: id -> kind ('income'|'expense'). Returns {'IN': [...], 'OUT': [...]}.
    """
    rules: dict[str, list[CategoryRule]] = {"IN": [], "OUT": []}
    for c in categories:
        keywords = list(
            dict.fromkeys(k.strip().lower() for k in (c.keywords or "").split("|") if k.strip())
        )
        if not keywords:
            continue
        group_id = c.group_id
        kind = groups.get(group_id)
        if kind not in ("income", "expense"):
            continue
        rules["IN" if kind == "income" else "OUT"].append(
            CategoryRule(
                category_id=c.id,
                name=c.name,
                keywords=keywords,
            ),
        )
    return rules


def categorize(
    description: str,
    amount_kop: int,
    rules: Mapping[str, list[CategoryRule]],
) -> int | None:
    """Only explicit refund links can assign a purchase category to an inflow."""
    desc = description.lower()
    if not desc or amount_kop == 0:
        return None
    for rule in rules["IN" if amount_kop > 0 else "OUT"]:
        for kw in rule.keywords:
            if kw in desc:
                return rule.category_id
    return None


def _statement_currency(rec: dict[str, str], *, settlement: bool) -> str | None:
    currency = rec["currency"] if settlement else rec["op_currency"] or rec["currency"]
    if (settlement and not currency and rec["op_currency"]) or (
        currency and not re.fullmatch("[A-Za-z]{3}", currency)
    ):
        return None
    return currency
