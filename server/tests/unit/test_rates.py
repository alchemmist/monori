# Copyright (c) 2026
"""Dated quote storage and minor-unit conversion without a feed."""

from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from pathlib import Path

import pytest

from monori.server.app import db, rates
from monori.server.app.currencies import CURRENCIES
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.rates import (
    BUNDLED_DAY,
    BUNDLED_RATES,
    SOURCE_BUNDLED,
    SOURCE_CBR,
    SOURCE_MANUAL,
    RateUnavailableError,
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


def test_store_rates_filters_without_losing_later_quotes(quotes: DatabaseConnection) -> None:
    batch = {"JPY": (1, 1), " rub ": (1, 1), "": (99, 1), " eur ": (95, 1)}
    assert store_rates(quotes, "2020-07-01T12:00:00", batch, SOURCE_MANUAL) == 1
    assert rate_on(quotes, "EUR", "2020-07-01") == ((95, 1), "2020-07-01", "manual")
    assert [row["code"] for row in quotes.execute("SELECT code FROM exchange_rates")] == ["EUR"]


@pytest.mark.parametrize("value", [(95, 0), (), (95,), (95, 1, 1)])
def test_invalid_quote_does_not_truncate_batch_or_rate_table(
    quotes: DatabaseConnection, value: tuple[int, int]
) -> None:
    day = "2020-07-01"
    batch = {"USD": (80, 1), "EUR": value, "GBP": (110, 1)}
    assert store_rates(quotes, day, batch) == 2
    assert [row["code"] for row in rate_table(quotes, day)] == ["RUB", "USD", "GBP"]


@pytest.mark.parametrize(
    "value", [(0, 1), (1, 0), (-1, 1), (1, -1), (2**63, 1), (1, 2**63), (True, 1), (1, 1.5)]
)
def test_invalid_manual_quote_does_not_replace_a_rate(
    quotes: DatabaseConnection, value: tuple[int, int]
) -> None:
    store_rates(quotes, "2026-01-01", {"USD": (90, 1)}, SOURCE_MANUAL)
    assert store_rates(quotes, "2026-01-01", {"USD": value}, SOURCE_MANUAL) == 0
    assert rate_on(quotes, "USD", "2026-01-01") == ((90, 1), "2026-01-01", SOURCE_MANUAL)


def test_manual_override_applies_only_to_that_publication(quotes: DatabaseConnection) -> None:
    day = "2025-07-01"
    store_rates(quotes, day, {"USD": (78, 1)})
    store_rates(quotes, day, {"USD": (79, 1)})
    assert rate_on(quotes, "USD", day) == ((79, 1), day, "cbr")
    store_rates(quotes, day, {"USD": (80, 1)}, SOURCE_MANUAL)
    assert rate_on(quotes, "USD", day) == ((80, 1), day, SOURCE_MANUAL)
    store_rates(quotes, day, {"USD": (81, 1)}, SOURCE_MANUAL)
    store_rates(quotes, day, {"USD": (82, 1), "EUR": (94, 1)})
    store_rates(quotes, "2025-07-03", {"USD": (83, 1)})
    assert rate_on(quotes, "USD", "2025-07-02") == ((81, 1), day, SOURCE_MANUAL)
    assert rate_on(quotes, "EUR", day) == ((94, 1), day, SOURCE_CBR)
    assert rate_on(quotes, "USD", "2025-07-03") == ((83, 1), "2025-07-03", SOURCE_CBR)


def test_rate_on_uses_latest_publication_not_later_than_the_day(quotes: DatabaseConnection) -> None:
    store_rates(quotes, "2020-07-01", {"USD": (157, 2)})
    store_rates(quotes, "2020-07-10", {"USD": (80, 1)})
    store_rates(quotes, "2020-07-03", {"EUR": (90, 1)})
    assert rate_on(quotes, " usd ", "2020-07-05") == ((157, 2), "2020-07-01", SOURCE_CBR)
    assert rate_on(quotes, "USD", "2020-07-10T00:00:00") == ((80, 1), "2020-07-10", SOURCE_CBR)
    assert rate_on(quotes, "USD", "2026-01-01") == ((80, 1), "2020-07-10", SOURCE_CBR)
    assert stored_rate(quotes, "USD", "2020-06-30") is None
    with pytest.raises(RateUnavailableError, match=r"^no exchange rate for USD$"):
        rate_on(quotes, "USD", "2020-06-30")


def test_rate_on_pivot_is_exactly_one_even_before_snapshot(quotes: DatabaseConnection) -> None:
    assert rate_on(quotes, " rub ", "2020-07-01T10:00:00") == ((1, 1), "2020-07-01", "pivot")


def test_bundled_fallback_respects_its_publication_day(quotes: DatabaseConnection) -> None:
    assert BUNDLED_RATES.keys() == CURRENCIES.keys()
    assert BUNDLED_RATES["RUB"] == (1, 1)
    assert BUNDLED_RATES["USD"] == (196321, 2500)
    assert BUNDLED_RATES["KZT"] == (150903, 1000000)
    assert BUNDLED_DAY == "2025-07-01"
    store_rates(quotes, "2025-07-10", {"USD": (80, 1)})
    with pytest.raises(RateUnavailableError):
        rate_on(quotes, "USD", "2025-06-30T23:59:59")
    bundled = (BUNDLED_RATES["USD"], BUNDLED_DAY, "bundled")
    assert rate_on(quotes, "USD", BUNDLED_DAY) == bundled
    assert rate_on(quotes, "USD", "2025-07-09") == bundled
    assert rate_on(quotes, "GEL", "2026-01-01") == (
        BUNDLED_RATES["GEL"],
        BUNDLED_DAY,
        SOURCE_BUNDLED,
    )
    with pytest.raises(RateUnavailableError, match=r"^no exchange rate for XYZ$"):
        rate_on(quotes, "XYZ", "2026-01-01")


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
    monkeypatch.setattr(rates, "rate_on", lambda *_: ((1, 0), "2020-01-01", "manual"))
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


def test_rate_table_omits_missing_codes_and_shows_actual_publication(
    quotes: DatabaseConnection,
) -> None:
    store_rates(quotes, "2020-07-01", {"USD": (2**63 - 1, 2**63 - 2)}, SOURCE_MANUAL)
    store_rates(quotes, "2020-07-02", {"EUR": (95, 1)})
    assert rate_table(quotes, "2020-07-02T10:00:00") == [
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
    table = {row["code"]: row for row in rate_table(quotes)}
    assert table["RUB"]["day"] == "2026-01-01"
    assert table["GEL"]["day"] == BUNDLED_DAY
    assert table["GEL"]["stale"] is True
