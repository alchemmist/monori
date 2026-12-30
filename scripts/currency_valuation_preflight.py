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
from scripts.legacy_currency_inventory import currency_resolution, read_only_ledger

LEDGER = """
    SELECT t.date, t.amount, t.currency, t.base_amount, t.actual_account_amount,
           a.id IS NULL, a.currency, u.id IS NULL, u.base_currency
    FROM transactions AS t
    LEFT JOIN accounts AS a ON a.id = t.account_id
    LEFT JOIN users AS u ON u.id = a.user_id
    ORDER BY t.date
"""
QUOTES = "SELECT day, code, numerator, denominator FROM exchange_rates ORDER BY day"


class _Entry(NamedTuple):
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


def _day(timestamp: str | None) -> str | None:
    if not isinstance(timestamp, str):
        return None
    try:
        return validate_transaction_date(timestamp)[:10]
    except ValueError:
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
            valid = _signed(numerator) == _signed(denominator) == "positive"
            yield day, code, (numerator, denominator) if valid else None


def _conversion(amount: int, source: str, target: str, rates: Rates) -> str:
    if amount == 0 or source == target:
        return "no_quote_needed"
    if source not in rates:
        return "missing_source_rate" if target in rates else "missing_both_rates"
    if target not in rates:
        return "missing_target_rate"
    src, dst = rates[source], rates[target]
    if src is None or dst is None:
        return "invalid_rate"
    try:
        monori_mfk.convert_minor(amount, *src, *dst)
    except OverflowError:
        return "overflow"
    return "convertible"


def _currency_problem(entry: _Entry, account: str, source: str) -> str | None:
    if entry.missing_account:
        return "missing_account"
    if entry.missing_owner:
        return "missing_owner"
    if account not in CURRENCIES:
        return "unknown_account_currency" if account else "missing_account_currency"
    if source not in CURRENCIES:
        return "unknown_currency"
    return None


def _outcomes(entry: _Entry, source: str, day: str | None, rates: Rates) -> tuple[str, str]:
    account = normalize(entry.account_currency, "")
    problem = _currency_problem(entry, account, source)
    if problem:
        return problem, problem
    if day is None:
        return "invalid_date", "invalid_date"
    if entry.amount is None:
        return "missing_amount", "missing_amount"
    if _signed(entry.amount) == "invalid":
        return "invalid_amount", "invalid_amount"
    base = normalize(entry.base_currency, "")
    reporting = (
        _conversion(entry.amount, source, base, rates)
        if base in CURRENCIES
        else ("unknown_base_currency" if base else "missing_base_currency")
    )
    if entry.actual_account_amount is None:
        native = _conversion(entry.amount, source, account, rates)
    else:
        native = "invalid_actual" if _signed(entry.actual_account_amount) == "invalid" else "actual"
    return reporting, native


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
        entry = _Entry._make(row)
        labels = (entry.currency, entry.account_currency, entry.base_currency)
        if any(code is not None and not isinstance(code, str) for code in labels):
            msg = "Expected text currency labels"
            raise ValueError(msg)
        day = _day(entry.timestamp)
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
        base, native = _outcomes(entry, code, day, rates)
        reporting[f"{source}/{base}"] += 1
        account[f"{source}/{native}"] += 1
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
