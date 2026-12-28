# Copyright (c) 2026
"""Resolve dated ruble quotes for the financial kernel without network access."""

from collections.abc import Mapping
from datetime import UTC, datetime

import monori_mfk

from .currencies import CURRENCIES, PIVOT_CURRENCY, normalize
from .db_records import row_int, row_str
from .db_types import DatabaseConnection, DatabaseRow

SOURCE_CBR = "cbr"
SOURCE_MANUAL = "manual"
SOURCE_BUNDLED = "bundled"

type Rate = tuple[int, int]
_RATE_ARITY = 2

BUNDLED_DAY = "2025-07-01"
BUNDLED_RATES: dict[str, Rate] = {
    "RUB": (1, 1),
    "USD": (196321, 2500),
    "EUR": (57667, 625),
    "GBP": (1077017, 10000),
    "CHF": (196887, 2000),
    "KZT": (150903, 1000000),
    "BYN": (13239, 500),
    "GEL": (144163, 5000),
    "AMD": (204251, 1000000),
    "TRY": (24677, 12500),
    "AED": (53457, 2500),
    "CNY": (54649, 5000),
    "RSD": (157239, 200000),
}


class RateUnavailableError(Exception):
    """Raised when no rate is known for a currency on the requested day."""


def today_iso() -> str:
    """Return today's UTC calendar date."""
    return datetime.now(UTC).date().isoformat()


def store_rates(
    c: DatabaseConnection,
    day: str,
    rates: Mapping[str, Rate],
    source: str = SOURCE_CBR,
) -> int:
    """Count valid quotes submitted, preserving manual overrides for the same day."""
    kept = 0
    for raw_code, rate in rates.items():
        code = normalize(raw_code, "")
        if code not in CURRENCIES or code == PIVOT_CURRENCY:
            continue
        if len(rate) != _RATE_ARITY or not all(
            type(part) is int and 0 < part < 2**63 for part in rate
        ):
            continue
        c.execute(
            "INSERT INTO exchange_rates (day, code, numerator, denominator, source)"
            " VALUES (?, ?, ?, ?, ?) ON CONFLICT(day, code) DO UPDATE SET"
            " numerator=excluded.numerator, denominator=excluded.denominator,"
            " source=excluded.source"
            " WHERE exchange_rates.source <> 'manual' OR excluded.source = 'manual'",
            (day[:10], code, *rate, source),
        )
        kept += 1
    return kept


def stored_rate(c: DatabaseConnection, code: str, day: str) -> DatabaseRow | None:
    """Return the latest stored publication on or before the requested day."""
    row: DatabaseRow | None = c.execute(
        "SELECT day, numerator, denominator, source FROM exchange_rates"
        " WHERE code=? AND day<=? ORDER BY day DESC LIMIT 1",
        (code, day[:10]),
    ).fetchone()
    return row


def rate_on(c: DatabaseConnection, code: str, day: str) -> tuple[Rate, str, str]:
    """Return rubles per unit, publication day and source, without looking ahead."""
    code = normalize(code)
    if code == PIVOT_CURRENCY:
        return (1, 1), day[:10], "pivot"
    row = stored_rate(c, code, day)
    if row is not None:
        rate = row_int(row, "numerator"), row_int(row, "denominator")
        return rate, row_str(row, "day"), row_str(row, "source")
    if code in BUNDLED_RATES and day[:10] >= BUNDLED_DAY:
        return BUNDLED_RATES[code], BUNDLED_DAY, SOURCE_BUNDLED
    message = f"no exchange rate for {code}"
    raise RateUnavailableError(message)


def convert(c: DatabaseConnection, amount: int, src: str, dst: str, day: str) -> int:
    """Resolve the two dated quotes and delegate minor-unit conversion to MFK."""
    src = normalize(src)
    dst = normalize(dst)
    if src == dst:
        return monori_mfk.convert_minor(amount, 1, 1, 1, 1)
    src_rate, _, _ = rate_on(c, src, day)
    dst_rate, _, _ = rate_on(c, dst, day)
    return monori_mfk.convert_minor(amount, *src_rate, *dst_rate)


def rate_table(c: DatabaseConnection, day: str | None = None) -> list[dict[str, str | bool]]:
    """List available quotes with lossless JSON components in registry order."""
    day = (day or today_iso())[:10]
    table: list[dict[str, str | bool]] = []
    for code in CURRENCIES:
        try:
            (numerator, denominator), on, source = rate_on(c, code, day)
        except RateUnavailableError:
            continue
        table.append(
            {
                "code": code,
                "numerator": str(numerator),
                "denominator": str(denominator),
                "day": on,
                "source": source,
                "stale": on != day,
            }
        )
    return table
