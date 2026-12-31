# Copyright (c) 2026
"""
Count historical valuation outcomes without changing the ledger or fetching rates.
"""

import argparse
import json
import sqlite3
import sys
from collections import Counter
from collections.abc import Iterable, Iterator
from datetime import date
from typing import NamedTuple

import monori_mfk
import psycopg

from monori.server.app.currencies import CURRENCIES, PIVOT_CURRENCY, normalize
from monori.server.app.rates import Rate
from monori.server.app.value_types import validate_transaction_date
from scripts.legacy_currency_inventory import currency_resolution, read_only_ledger, validate_labels

LEDGER_FIELDS = """
    t.date, t.amount, t.currency, t.base_amount, t.actual_account_amount,
    a.id IS NULL, a.currency, u.id IS NULL, u.base_currency
    FROM transactions AS t
    LEFT JOIN accounts AS a ON a.id = t.account_id
    LEFT JOIN users AS u ON u.id = a.user_id
"""
LEDGER = "SELECT " + LEDGER_FIELDS + " ORDER BY t.date"
QUOTES = "SELECT day, code, numerator, denominator FROM exchange_rates ORDER BY day"


class Entry(NamedTuple):
    """Raw transaction, linked account and reporting inputs in ledger query order."""

    timestamp: str | None
    amount: int | None
    currency: str | None
    base_amount: int | None
    actual_account_amount: int | None
    missing_account: bool
    account_currency: str | None
    missing_owner: bool
    base_currency: str | None


type Report = dict[str, int | Counter[str]]
type Rates = dict[str, Rate | None]


def _signed(value: int | None) -> str:
    if value is None:
        return "null"
    if type(value) is not int or not -(2**63) <= value < 2**63:
        return "invalid"
    if value == 0:
        return "zero"
    return "positive" if value > 0 else "negative"


def valuation_day(entry: Entry) -> str | None:
    """Check the owner label and keep the original local calendar date."""
    validate_labels(entry.base_currency)
    timestamp = entry.timestamp
    if not isinstance(timestamp, str):
        return None
    try:
        return validate_transaction_date(timestamp)[:10]
    except ValueError:
        return None


def checked_rate(numerator: int, denominator: int) -> Rate | None:
    """Reject invalid components without exposing an older valid quote."""
    if _signed(numerator) == _signed(denominator) == "positive":
        return numerator, denominator
    return None


def _publications(
    rows: Iterable[tuple[str, str, int, int]],
) -> Iterator[tuple[str, str, Rate | None]]:
    previous = ""
    for day, code, numerator, denominator in rows:
        if day < previous or date.fromisoformat(day).isoformat() != day:
            msg = "Invalid publication order or day"
            raise ValueError(msg)
        previous = day
        if code in CURRENCIES and code != PIVOT_CURRENCY:
            yield day, code, checked_rate(numerator, denominator)


class Valuation(NamedTuple):
    """A reason code and, only on success, the signed value in target units."""

    status: str
    amount: int | None = None


def _conversion(amount: int, source: str, target: str, rates: Rates) -> Valuation:
    if amount == 0 or source == target:
        return Valuation("no_quote_needed", amount)
    if source not in rates:
        return Valuation("missing_source_rate" if target in rates else "missing_both_rates")
    if target not in rates:
        return Valuation("missing_target_rate")
    src, dst = rates[source], rates[target]
    if src is None or dst is None:
        return Valuation("invalid_rate")
    try:
        result = monori_mfk.convert_minor(amount, *src, *dst)
    except OverflowError:
        return Valuation("overflow")
    return Valuation("convertible", result)


def _currency_problem(entry: Entry, account: str, source: str) -> str | None:
    if entry.missing_account:
        return "missing_account"
    if entry.missing_owner:
        return "missing_owner"
    if account not in CURRENCIES:
        return "unknown_account_currency" if account else "missing_account_currency"
    if source not in CURRENCIES:
        return "unknown_currency"
    return None


def valuation(
    entry: Entry, source: str, day: str | None, rates: Rates, *, reporting: bool
) -> Valuation:
    """Evaluate one target; only native account movement can use a bank posting."""
    account = normalize(entry.account_currency, "")
    problem = _currency_problem(entry, account, source)
    if problem:
        return Valuation(problem)
    if day is None:
        return Valuation("invalid_date")
    if entry.amount is None:
        return Valuation("missing_amount")
    if _signed(entry.amount) == "invalid":
        return Valuation("invalid_amount")
    if reporting:
        return _reporting(entry.amount, source, normalize(entry.base_currency, ""), rates)
    return _native(entry.amount, source, account, rates, entry.actual_account_amount)


def _reporting(amount: int, source: str, base: str, rates: Rates) -> Valuation:
    if base not in CURRENCIES:
        return Valuation("unknown_base_currency" if base else "missing_base_currency")
    return _conversion(amount, source, base, rates)


def _native(amount: int, source: str, account: str, rates: Rates, actual: int | None) -> Valuation:
    if actual is None:
        return _conversion(amount, source, account, rates)
    if _signed(actual) == "invalid":
        return Valuation("invalid_actual")
    return Valuation("actual", actual)


def _counts(
    transactions: Iterable[tuple[str | int | None, ...]],
    quotes: Iterable[tuple[str, str, int, int]],
) -> Report:
    """Merge ordered streams, keeping only the last publication per registry code."""
    resolution: Counter[str] = Counter()
    reporting: Counter[str] = Counter()
    account: Counter[str] = Counter()
    stored: Counter[str] = Counter()
    actual: Counter[str] = Counter()
    rates: Rates = {PIVOT_CURRENCY: (1, 1)}
    publications = _publications(quotes)
    pending = next(publications, None)
    previous = ""
    for row in transactions:
        entry = Entry._make(row)
        day = valuation_day(entry)
        if day is not None:
            if day < previous:
                msg = "Invalid ledger order"
                raise ValueError(msg)
            previous = day
            while pending is not None and pending[0] <= day:
                _, code, quote = pending
                rates[code] = quote
                pending = next(publications, None)
        label, code = currency_resolution(entry.currency, entry.account_currency)
        resolution[label] += 1
        source = label.partition("/")[0]
        if source == "inferred":
            source = "inferred_unconfirmed"
        base = valuation(entry, code, day, rates, reporting=True)
        native = valuation(entry, code, day, rates, reporting=False)
        reporting[f"{source}/{base.status}"] += 1
        account[f"{source}/{native.status}"] += 1
        stored[_signed(entry.base_amount)] += 1
        actual[_signed(entry.actual_account_amount)] += 1
    return {
        "transactions": resolution.total(),
        "resolution": resolution,
        "reporting": reporting,
        "account": account,
        "base_amount": stored,
        "actual_account_amount": actual,
    }


def main() -> None:
    """Emit counts from one read-only snapshot, never database diagnostics."""
    parser = argparse.ArgumentParser(description=__doc__)
    if parser.parse_known_args()[1]:
        parser.error("No arguments expected")
    failure = "Cannot read valuation evidence; check database access, schema and data"
    with read_only_ledger(parser, failure) as connection:
        if isinstance(connection, sqlite3.Connection):
            connection.execute("BEGIN")
            report = _counts(connection.execute(LEDGER), connection.execute(QUOTES))
        else:
            connection.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
            with (
                connection.cursor(name="valuation_ledger") as ledger,
                connection.cursor(name="valuation_quotes") as quotes,
            ):
                ledger.execute(LEDGER)
                quotes.execute(QUOTES)
                report = _counts(ledger, quotes)
    sys.stdout.write(json.dumps(report, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
