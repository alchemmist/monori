# Copyright (c) 2026
"""Account and reporting currency lookups and dated valuation."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest

from monori.server.app import db
from monori.server.app.account_currencies import (
    account_currency,
    base_currency,
    base_currency_of_account,
    resolve_currency,
    to_base,
)
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.pg_runtime import Record
from monori.server.app.rates import RateUnavailableError, store_rates


@pytest.fixture
def ledger(tmp_path: Path) -> Iterator[DatabaseConnection]:
    with closing(db.connect(tmp_path / "account_currencies.db")) as c:
        c.execute(
            "INSERT INTO users (id, email, email_canonical, password_hash,"
            " created_at, base_currency)"
            " VALUES (1, 'a@e.co', 'a@e.co', 'h', 't', 'RUB'),"
            " (2, 'b@e.co', 'b@e.co', 'h', 't', ' eur ')"
        )
        c.execute(
            "INSERT INTO accounts (id, user_id, name, currency)"
            " VALUES (11, 1, 'Rubles', 'RUB'), (12, 2, 'Lari', ' gel ')"
        )
        yield c


def test_reads_the_currency_of_the_account_and_its_owner(ledger: DatabaseConnection) -> None:
    assert account_currency(ledger, 12) == "GEL"
    assert base_currency(ledger, 2) == "EUR"
    assert base_currency_of_account(ledger, 12) == "EUR"
    assert base_currency_of_account(ledger, 11) == "RUB"


def test_account_valuation_with_case_sensitive_postgres_columns(ledger: DatabaseConnection) -> None:
    def postgres_row(cursor: sqlite3.Cursor, values: tuple[str | int, ...]) -> Record:
        class Projection(Record):
            _fields = tuple(column[0] for column in cursor.description)

        return Projection(values)

    assert isinstance(ledger, sqlite3.Connection)
    ledger.row_factory = postgres_row
    day = "2020-07-01"
    store_rates(ledger, day, {"GEL": (30, 1), "EUR": (90, 1)})
    currency = account_currency(ledger, 12)
    base = base_currency_of_account(ledger, 12)
    assert base == base_currency(ledger, 2)
    assert to_base(ledger, 300, currency, base, day) == 100


def test_missing_rows_fall_back_to_rubles(ledger: DatabaseConnection) -> None:
    assert account_currency(ledger, 99) == "RUB"
    assert base_currency(ledger, 99) == "RUB"
    assert base_currency_of_account(ledger, 99) == "RUB"


def test_resolve_currency_prefers_explicit_then_account_then_default(
    ledger: DatabaseConnection,
) -> None:
    assert resolve_currency(ledger, 12, " usd ") == "USD"
    assert resolve_currency(ledger, 12, " ") == "GEL"
    assert resolve_currency(ledger, 12, None) == "GEL"
    assert resolve_currency(ledger, 99, None) == "RUB"


def test_to_base_uses_the_transaction_date(ledger: DatabaseConnection) -> None:
    store_rates(ledger, "2020-07-01", {"GEL": (30, 1), "EUR": (90, 1)})
    store_rates(ledger, "2020-07-03", {"GEL": (35, 1), "EUR": (95, 1)})
    assert to_base(ledger, -10000, "GEL", "EUR", "2020-07-02T10:00:00") == -3333


def test_to_base_only_skips_missing_quotes_for_zero_or_identity(ledger: DatabaseConnection) -> None:
    day = "2020-01-01"
    assert to_base(ledger, 0, "USD", "GEL", day) == 0
    assert to_base(ledger, 1, "USD", "USD", day) == 1
    with pytest.raises(RateUnavailableError, match=r"^no exchange rate for USD$"):
        to_base(ledger, 1, "USD", "RUB", day)
    store_rates(ledger, day, {"USD": (80, 1)})
    assert to_base(ledger, 1, "USD", "RUB", day) == 80
