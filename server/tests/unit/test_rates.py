# Copyright (c) 2026
"""
Dated quote storage and minor-unit conversion without a feed.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from pathlib import Path

import pytest

from monori.server.app import db, rates
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.rates import (
    SOURCE_CBR,
    SOURCE_MANUAL,
    RateUnavailableError,
    StoreStats,
    convert,
    rate_on,
    rate_table,
    store_rates,
    stored_rate,
    today_iso,
)


@pytest.fixture
def quotes(tmp_path: Path) -> Iterator[DatabaseConnection]:
    with closing(db.connect(tmp_path / "rates.db")) as c:
        yield c


@pytest.mark.parametrize(
    "day",
    [
        "2025-2-01",
        "2025-02-29",
        "2025-02-01junk",
        "2025-02-01T10:00:00",
        "20250201",
        "2025-W05-6",
        "",
    ],
)
def test_invalid_days_are_rejected_before_any_sql(quotes: DatabaseConnection, day: str) -> None:
    store_rates(quotes, "2025-12-31", {"USD": (90, 1)})
    assert isinstance(quotes, sqlite3.Connection)
    statements: list[str] = []
    quotes.set_trace_callback(statements.append)
    with pytest.raises(ValueError, match=r"^expected a valid YYYY-MM-DD date$"):
        stored_rate(quotes, "USD", day)
    with pytest.raises(ValueError, match=r"^expected a valid YYYY-MM-DD date$"):
        rate_on(quotes, "USD", day)
    with pytest.raises(ValueError, match=r"^expected a valid YYYY-MM-DD date$"):
        rate_on(quotes, "RUB", day)
    with pytest.raises(ValueError, match=r"^expected a valid YYYY-MM-DD date$"):
        rate_table(quotes, day)
    with pytest.raises(ValueError, match=r"^expected a valid YYYY-MM-DD date$"):
        convert(quotes, 100, "USD", "RUB", day)
    with pytest.raises(ValueError, match=r"^expected a valid YYYY-MM-DD date$"):
        convert(quotes, 100, "USD", "USD", day)
    with pytest.raises(ValueError, match=r"^expected a valid YYYY-MM-DD date$"):
        store_rates(quotes, day, {"USD": (80, 1), "EUR": (95, 1)})
    with pytest.raises(ValueError, match=r"^expected a valid YYYY-MM-DD date$"):
        store_rates(quotes, day, {})
    assert statements == []


def test_store_rates_rejects_trailing_data_before_first_write(quotes: DatabaseConnection) -> None:
    with pytest.raises(ValueError, match=r"^expected a valid YYYY-MM-DD date$"):
        store_rates(quotes, "2024-02-29junk", {"USD": (80, 1), "EUR": (95, 1)})
    assert stored_rate(quotes, "USD", "2024-02-29") is None


def test_store_rates_filters_without_losing_later_quotes(quotes: DatabaseConnection) -> None:
    batch = {"JPY": (1, 1), " rub ": (1, 1), "": (99, 1), " eur ": (95, 1)}
    assert store_rates(quotes, "2020-07-01", batch, SOURCE_MANUAL) == StoreStats(4, 1, 0, 3)
    assert rate_on(quotes, "EUR", "2020-07-01") == ((95, 1), "2020-07-01", "manual")
    assert [row["code"] for row in quotes.execute("SELECT code FROM exchange_rates")] == ["EUR"]


@pytest.mark.parametrize("value", [(95, 0), (), (95,), (95, 1, 1), None])
def test_invalid_quote_does_not_truncate_batch_or_rate_table(
    quotes: DatabaseConnection, value: tuple[int, int]
) -> None:
    day = "2020-07-01"
    batch = {"USD": (80, 1), "EUR": value, "GBP": (110, 1)}
    assert store_rates(quotes, day, batch) == StoreStats(3, 2, 0, 1)
    assert [row["code"] for row in rate_table(quotes, day)] == ["RUB", "USD", "GBP"]


@pytest.mark.parametrize(
    "value",
    [(0, 1), (1, 0), (-1, 1), (1, -1), (2**63, 1), (1, 2**63), (True, 1), (1, True), (1, 1.5)],
)
def test_invalid_manual_quote_does_not_replace_a_rate(
    quotes: DatabaseConnection, value: tuple[int, int]
) -> None:
    store_rates(quotes, "2026-01-01", {"USD": (90, 1)}, SOURCE_MANUAL)
    assert store_rates(quotes, "2026-01-01", {"USD": value}, SOURCE_MANUAL) == StoreStats(
        1, 0, 0, 1
    )
    assert rate_on(quotes, "USD", "2026-01-01") == ((90, 1), "2026-01-01", SOURCE_MANUAL)


def test_manual_override_applies_only_to_that_publication(quotes: DatabaseConnection) -> None:
    day = "2025-07-01"
    store_rates(quotes, day, {"USD": (78, 1)})
    store_rates(quotes, day, {"USD": (79, 1)})
    assert rate_on(quotes, "USD", day) == ((79, 1), day, "cbr")
    store_rates(quotes, day, {"USD": (80, 1)}, SOURCE_MANUAL)
    assert rate_on(quotes, "USD", day) == ((80, 1), day, SOURCE_MANUAL)
    store_rates(quotes, day, {"USD": (81, 1), "GBP": (110, 1)}, SOURCE_MANUAL)
    result = store_rates(quotes, day, {"USD": (82, 1), "EUR": (94, 1), "GBP": (111, 1)})
    assert result == StoreStats(submitted=3, written=1, protected=2, invalid=0)
    assert rate_on(quotes, "GBP", day) == ((110, 1), day, SOURCE_MANUAL)
    store_rates(quotes, "2025-07-03", {"USD": (83, 1)})
    assert rate_on(quotes, "USD", "2025-07-02") == ((81, 1), day, SOURCE_MANUAL)
    assert rate_on(quotes, "EUR", day) == ((94, 1), day, SOURCE_CBR)
    assert rate_on(quotes, "USD", "2025-07-03") == ((83, 1), "2025-07-03", SOURCE_CBR)


def test_rate_on_uses_latest_publication_not_later_than_the_day(quotes: DatabaseConnection) -> None:
    store_rates(quotes, "2020-07-01", {"USD": (157, 2)})
    store_rates(quotes, "2020-07-10", {"USD": (80, 1)})
    store_rates(quotes, "2020-07-03", {"EUR": (90, 1)})
    assert rate_on(quotes, " usd ", "2020-07-05") == ((157, 2), "2020-07-01", SOURCE_CBR)
    assert rate_on(quotes, "USD", "2020-07-10") == ((80, 1), "2020-07-10", SOURCE_CBR)
    assert rate_on(quotes, "USD", "2026-01-01") == ((80, 1), "2020-07-10", SOURCE_CBR)
    row = stored_rate(quotes, "USD", "2020-07-05")
    assert row is not None
    assert row["day"] == "2020-07-01"
    assert stored_rate(quotes, "USD", "2020-06-30") is None
    with pytest.raises(RateUnavailableError, match=r"^no exchange rate for USD$"):
        rate_on(quotes, "USD", "2020-06-30")


def test_rate_on_pivot_is_exactly_one_without_stored_quotes(quotes: DatabaseConnection) -> None:
    assert rate_on(quotes, " rub ", "2020-07-01") == ((1, 1), "2020-07-01", "pivot")


def test_only_the_pivot_is_available_without_stored_quotes(quotes: DatabaseConnection) -> None:
    day = "2026-01-01"
    with pytest.raises(RateUnavailableError, match=r"^no exchange rate for USD$"):
        rate_on(quotes, "USD", day)
    assert [row["code"] for row in rate_table(quotes, day)] == ["RUB"]
    assert convert(quotes, 42, "USD", "USD", day) == 42


def test_cross_rate_requires_both_stored_legs(quotes: DatabaseConnection) -> None:
    day = "2026-01-01"
    store_rates(quotes, day, {"USD": (80, 1)})
    store_rates(quotes, "2026-01-02", {"EUR": (95, 1)})
    with pytest.raises(RateUnavailableError, match=r"^no exchange rate for EUR$"):
        convert(quotes, 100, "USD", "EUR", day)
    with pytest.raises(RateUnavailableError, match=r"^no exchange rate for EUR$"):
        convert(quotes, 100, "EUR", "USD", day)


def test_rub_is_always_the_pivot_even_if_a_quote_exists(quotes: DatabaseConnection) -> None:
    quotes.execute(
        "INSERT INTO exchange_rates (day, code, numerator, denominator)"
        " VALUES ('2020-07-01', 'RUB', 42, 1)"
    )
    assert rate_on(quotes, " rub ", "2020-07-03") == ((1, 1), "2020-07-03", "pivot")


def test_convert_is_an_exact_identity_without_quotes(quotes: DatabaseConnection) -> None:
    assert convert(quotes, -(2**63), " gel ", "GEL", "2020-01-01") == -(2**63)
    with pytest.raises(OverflowError):
        convert(quotes, 2**63, "USD", " usd ", "2020-01-01")


def test_convert_uses_latest_quote_for_each_currency(quotes: DatabaseConnection) -> None:
    store_rates(quotes, "2020-06-29", {"USD": (80, 1)})
    with pytest.raises(RateUnavailableError, match=r"^no exchange rate for EUR$"):
        convert(quotes, 10000, "USD", "EUR", "2020-07-01")
    store_rates(quotes, "2020-07-01", {"EUR": (100, 1)})
    store_rates(quotes, "2020-07-02", {"USD": (70, 1), "EUR": (95, 1)})
    assert convert(quotes, 10000, "USD", "EUR", "2020-07-01") == 8000
    assert convert(quotes, 10000, "USD", "RUB", "2020-07-01") == 800000
    assert convert(quotes, 800000, "RUB", "USD", "2020-07-01") == 10000


def test_convert_passes_both_exact_quotes_to_mfk(quotes: DatabaseConnection) -> None:
    day = "2026-01-01"
    store_rates(quotes, day, {"USD": (3, 10), "EUR": (1, 5)})
    assert convert(quotes, 1, "USD", "EUR", day) == 2
    assert convert(quotes, -3, "USD", "EUR", day) == -4
    store_rates(quotes, day, {"USD": (2**53 + 1, 2**53), "EUR": (2, 1)})
    assert convert(quotes, 1, "USD", "EUR", day) == 1


def test_convert_propagates_invalid_rate_from_mfk(
    quotes: DatabaseConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rates, "_rate_on", lambda *_: ((1, 0), "2020-01-01", "manual"))
    with pytest.raises(ValueError, match="invalid rate"):
        convert(quotes, 1, "USD", "EUR", "2020-01-01")


@pytest.mark.parametrize("amount", [2**63 - 1, -(2**63)])
def test_convert_uses_signed_i64_not_javascript_bounds(
    quotes: DatabaseConnection, amount: int
) -> None:
    day = "2026-01-01"
    rate = (2**63 - 1, 2**63 - 2)
    store_rates(quotes, day, {"USD": rate, "EUR": rate})
    assert convert(quotes, amount, "USD", "EUR", day) == amount
    with pytest.raises(OverflowError):
        convert(quotes, amount, "USD", "RUB", day)


def test_rate_table_reads_latest_per_code_in_one_query(quotes: DatabaseConnection) -> None:
    store_rates(quotes, "2025-01-01", {"USD": (75, 1), "EUR": (95, 1)})
    store_rates(quotes, "2025-01-02", {"USD": (80, 1)}, SOURCE_MANUAL)
    store_rates(quotes, "2025-01-03", {"USD": (85, 1), "GBP": (110, 1)})
    quotes.execute(
        "INSERT INTO exchange_rates (day, code, numerator, denominator)"
        " VALUES ('2025-01-02', 'RUB', 42, 1), ('2025-01-02', 'XYZ', 99, 1)"
    )
    assert isinstance(quotes, sqlite3.Connection)
    statements: list[str] = []
    quotes.set_trace_callback(statements.append)
    table = rate_table(quotes, "2025-01-02")
    assert len(statements) == 1
    assert [row["code"] for row in table] == ["RUB", "USD", "EUR"]
    assert [row["numerator"] for row in table] == ["1", "80", "95"]
    assert [row["source"] for row in table] == ["pivot", "manual", "cbr"]
    assert [row["day"] for row in table] == ["2025-01-02", "2025-01-02", "2025-01-01"]
    assert [row["stale"] for row in table] == [False, False, True]


def test_rate_table_omits_missing_codes_and_shows_actual_publication(
    quotes: DatabaseConnection,
) -> None:
    store_rates(quotes, "2020-07-01", {"USD": (2**63 - 1, 2**63 - 2)}, SOURCE_MANUAL)
    store_rates(quotes, "2020-07-02", {"EUR": (95, 1)})
    assert rate_table(quotes, "2020-07-02") == [
        {
            "code": "RUB",
            "numerator": "1",
            "denominator": "1",
            "day": "2020-07-02",
            "source": "pivot",
            "stale": False,
        },
        {
            "code": "USD",
            "numerator": "9223372036854775807",
            "denominator": "9223372036854775806",
            "day": "2020-07-01",
            "source": "manual",
            "stale": True,
        },
        {
            "code": "EUR",
            "numerator": "95",
            "denominator": "1",
            "day": "2020-07-02",
            "source": "cbr",
            "stale": False,
        },
    ]


def test_rate_table_defaults_to_utc_near_local_midnight(
    quotes: DatabaseConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Clock:
        @staticmethod
        def now(tz: tzinfo | None = None) -> datetime:
            instant = datetime(2026, 1, 1, 23, 30, tzinfo=UTC)
            if tz is None:
                return instant.astimezone(timezone(timedelta(hours=3))).replace(tzinfo=None)
            return instant.astimezone(tz)

    monkeypatch.setattr(rates, "datetime", Clock)
    assert today_iso() == "2026-01-01"
    store_rates(quotes, "2025-12-31", {"GEL": (30, 1)})
    table = {row["code"]: row for row in rate_table(quotes)}
    assert table["RUB"]["day"] == "2026-01-01"
    assert table["GEL"]["day"] == "2025-12-31"
    assert table["GEL"]["stale"] is True
