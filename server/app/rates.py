# Copyright (c) 2026
"""
Resolve stored ruble quotes for the financial kernel.

The source label ``cbr`` identifies the Central Bank of the Russian Federation
(Bank of Russia). This module does not fetch quotes.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime

import monori_mfk

from .currencies import CURRENCIES, PIVOT_CURRENCY, normalize
from .db_records import row_int, row_str
from .db_types import DatabaseConnection, DatabaseRow

SOURCE_CBR = "cbr"
SOURCE_MANUAL = "manual"

type Rate = tuple[int, int]
type Quote = tuple[Rate, str, str]


class RateUnavailableError(Exception):
    """
    Raised when no rate is known for a currency on the requested day.
    """


def today_iso() -> str:
    """
    Return today's UTC calendar date.
    """
    return datetime.now(UTC).date().isoformat()


def _calendar_day(day: str) -> date:
    message = "expected a valid YYYY-MM-DD date"
    try:
        parsed = date.fromisoformat(day)
    except ValueError as error:
        raise ValueError(message) from error
    if parsed.isoformat() != day:
        raise ValueError(message)
    return parsed


def _valid_component(value: int) -> bool:
    return type(value) is int and 0 < value < 2**63


def _valid_rate(rate: tuple[int, ...]) -> bool:
    match rate:
        case numerator, denominator:
            return _valid_component(numerator) and _valid_component(denominator)
        case _:
            return False


@dataclass(frozen=True)
class StoreStats:
    """
    Count submitted entries and their mutually exclusive upsert outcomes.
    """

    submitted: int
    written: int
    protected: int
    invalid: int


def store_rates(
    c: DatabaseConnection,
    day: str,
    rates: Mapping[str, Rate],
    source: str = SOURCE_CBR,
) -> StoreStats:
    """
    Write valid quotes and report writes, protected manual rows and invalid entries.
    """
    publication = _calendar_day(day)
    written = protected = invalid = 0
    for raw_code, rate in rates.items():
        code = normalize(raw_code, "")
        if code not in CURRENCIES or code == PIVOT_CURRENCY or not _valid_rate(rate):
            invalid += 1
            continue
        cursor = c.execute(
            "INSERT INTO exchange_rates (day, code, numerator, denominator, source)"
            " VALUES (?, ?, ?, ?, ?) ON CONFLICT(day, code) DO UPDATE SET"
            " numerator=excluded.numerator, denominator=excluded.denominator,"
            " source=excluded.source"
            " WHERE exchange_rates.source <> 'manual' OR excluded.source = 'manual'",
            (publication.isoformat(), code, *rate, source),
        )
        if cursor.rowcount:
            written += 1
        else:
            protected += 1
    return StoreStats(len(rates), written, protected, invalid)


def stored_rate(c: DatabaseConnection, code: str, day: str) -> DatabaseRow | None:
    """
    Return the latest stored publication on or before the requested day.
    """
    return _stored_rate(c, code, _calendar_day(day))


def _stored_rate(c: DatabaseConnection, code: str, day: date) -> DatabaseRow | None:
    row: DatabaseRow | None = c.execute(
        "SELECT day, numerator, denominator, source FROM exchange_rates"
        " WHERE code=? AND day<=? ORDER BY day DESC LIMIT 1",
        (code, day.isoformat()),
    ).fetchone()
    return row


def _quote(row: DatabaseRow) -> Quote:
    rate = row_int(row, "numerator"), row_int(row, "denominator")
    return rate, row_str(row, "day"), row_str(row, "source")


def _pivot(day: date) -> Quote:
    return (1, 1), day.isoformat(), "pivot"


def rate_on(c: DatabaseConnection, code: str, day: str) -> Quote:
    """
    Return rubles per unit, publication day and source, without looking ahead.
    """
    return _rate_on(c, normalize(code), _calendar_day(day))


def _rate_on(c: DatabaseConnection, code: str, day: date) -> Quote:
    if code == PIVOT_CURRENCY:
        return _pivot(day)
    row = _stored_rate(c, code, day)
    if row is not None:
        return _quote(row)
    message = f"no exchange rate for {code}"
    raise RateUnavailableError(message)


def convert(c: DatabaseConnection, amount: int, src: str, dst: str, day: str) -> int:
    """
    Resolve the two dated quotes and delegate minor-unit conversion to MFK.
    """
    requested = _calendar_day(day)
    src = normalize(src)
    dst = normalize(dst)
    if src == dst:
        return monori_mfk.convert_minor(amount, 1, 1, 1, 1)
    src_rate, _, _ = _rate_on(c, src, requested)
    dst_rate, _, _ = _rate_on(c, dst, requested)
    return monori_mfk.convert_minor(amount, *src_rate, *dst_rate)


def rate_table(c: DatabaseConnection, day: str | None = None) -> list[dict[str, str | bool]]:
    """
    List available quotes with lossless JSON components in registry order.
    """
    requested = _calendar_day(today_iso() if day is None else day)
    rows = c.execute(
        """
        WITH latest AS (
            SELECT code, MAX(day) AS day
            FROM exchange_rates
            WHERE day <= ?
            GROUP BY code
        )
        SELECT code, day, numerator, denominator, source
        FROM latest JOIN exchange_rates USING (code, day)
        """,
        (requested.isoformat(),),
    )
    quotes = {row_str(row, "code"): _quote(row) for row in rows}
    quotes[PIVOT_CURRENCY] = _pivot(requested)
    table: list[dict[str, str | bool]] = []
    for code in CURRENCIES:
        if code not in quotes:
            continue
        (numerator, denominator), on, source = quotes[code]
        table.append(
            {
                "code": code,
                "numerator": str(numerator),
                "denominator": str(denominator),
                "day": on,
                "source": source,
                "stale": on != requested.isoformat(),
            }
        )
    return table
