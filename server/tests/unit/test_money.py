# Copyright (c) 2026
import sqlite3
from pathlib import Path

import pytest

import monori.server.app.db as dbmod
from monori.server.app.money import (
    account_currency,
    base_currency,
    base_currency_of_account,
    reprice_all,
    reprice_user,
    resolve_currency,
    to_base,
    validate_account_valuations,
)
from monori.server.app.rates import ConversionRangeError, RateUnavailableError, store_rates
from monori.server.app.value_types import MAX_MONEY
from monori.server.tests.db_rows import postgres_row


def _db(tmp_path: Path, base: str = "RUB") -> tuple[sqlite3.Connection, int]:
    c = dbmod.connect(str(tmp_path / "money.db"))
    c.execute(
        "INSERT INTO users (email, email_canonical, password_hash, created_at, base_currency)"
        " VALUES ('u@e.co', 'u@e.co', 'h', 't', ?)",
        (base,),
    )
    uid = c.execute("SELECT id FROM users").fetchone()[0]
    for name, currency in (("Rubles", "RUB"), ("Lari", "GEL")):
        c.execute(
            "INSERT INTO accounts (user_id, name, type, currency, sort)"
            " VALUES (?, ?, 'card', ?, 1)",
            (uid, name, currency),
        )
    c.commit()
    return c, uid


def _account(c: sqlite3.Connection, name: str) -> int:
    return c.execute("SELECT id FROM accounts WHERE name=?", (name,)).fetchone()[0]


def _add_tx(
    c: sqlite3.Connection,
    account_id: int,
    amount: int,
    currency: str,
    date: str = "2026-07-01T10:00:00",
) -> int:
    c.execute(
        "INSERT INTO transactions (date, amount, currency, base_amount, description,"
        " account_id, hash, source) VALUES (?, ?, ?, ?, 'x', ?, ?, 'manual')",
        (date, amount, currency, amount, account_id, f"h{amount}"),
    )
    return c.execute("SELECT MAX(id) FROM transactions").fetchone()[0]


def test_shared_valuation_target_needs_one_quote_per_currency_and_day(tmp_path: Path) -> None:
    c, _ = _db(tmp_path)
    try:
        account = _account(c, "Rubles")
        store_rates(c, "2020-01-01", {"USD": 70.0, "EUR": 80.0}, source="manual")
        _add_tx(c, account, 1, "USD", "2020-01-01T10:00:00")
        _add_tx(c, account, -2, "USD", "2020-01-01T15:00:00")
        _add_tx(c, account, 3, "EUR", "2020-01-01T15:00:00")
        _add_tx(c, account, 4, "USD", "2020-01-02T10:00:00")
        queries: list[str] = []
        c.set_trace_callback(queries.append)
        validate_account_valuations(c, [account])
        assert sum("exchange_rates" in sql for sql in queries) == 3
    finally:
        c.close()


def test_reads_the_currency_off_an_account_and_its_owner(tmp_path: Path) -> None:
    c, uid = _db(tmp_path, base="EUR")
    try:
        lari = _account(c, "Lari")
        assert account_currency(c, lari) == "GEL"
        assert base_currency(c, uid) == "EUR"
        assert base_currency_of_account(c, lari) == "EUR"
    finally:
        c.close()


def test_missing_rows_fall_back_to_rubles(tmp_path: Path) -> None:
    c, _ = _db(tmp_path)
    try:
        assert account_currency(c, 9999) == "RUB"
        assert base_currency(c, 9999) == "RUB"
        assert base_currency_of_account(c, 9999) == "RUB"
    finally:
        c.close()


def test_resolve_currency_prefers_what_was_asked_for(tmp_path: Path) -> None:
    c, _ = _db(tmp_path)
    try:
        rubles = _account(c, "Rubles")
        assert resolve_currency(c, rubles, "usd") == "USD"
        assert resolve_currency(c, rubles, None) == "RUB"
        assert resolve_currency(c, _account(c, "Lari"), "") == "GEL"
    finally:
        c.close()


def test_to_base_converts_at_the_rate_for_the_date(tmp_path: Path) -> None:
    c, _ = _db(tmp_path)
    try:
        store_rates(c, "2026-07-01", {"GEL": 30.0})
        assert to_base(c, -10000, "GEL", "RUB", "2026-07-01T10:00:00") == -300000
    finally:
        c.close()


def test_to_base_rejects_an_unquotable_currency(tmp_path: Path) -> None:
    c, _ = _db(tmp_path)
    try:
        with pytest.raises(RateUnavailableError):
            to_base(c, 5000, "XYZ", "RUB", "2026-07-01")
    finally:
        c.close()


def test_reprice_only_touches_what_moved(tmp_path: Path) -> None:
    c, uid = _db(tmp_path)
    try:
        store_rates(c, "2026-07-01", {"GEL": 30.0})
        rubles, lari = _account(c, "Rubles"), _account(c, "Lari")
        _add_tx(c, rubles, -5000, "RUB")
        gel_tx = _add_tx(c, lari, -10000, "GEL")
        _add_tx(c, lari, -5000, "GEL")
        assert reprice_user(c, uid) == 2
        assert (
            c.execute("SELECT base_amount FROM transactions WHERE id=?", (gel_tx,)).fetchone()[0]
            == -300000
        )

        assert reprice_user(c, uid) == 0
    finally:
        c.close()


def test_reprice_follows_a_new_reporting_currency(tmp_path: Path) -> None:
    c, uid = _db(tmp_path)
    try:
        store_rates(c, "2026-07-01", {"GEL": 30.0, "USD": 90.0})
        lari = _account(c, "Lari")
        gel_tx = _add_tx(c, lari, -30000, "GEL")
        c.execute("UPDATE users SET base_currency='USD' WHERE id=?", (uid,))
        reprice_user(c, uid)

        assert (
            c.execute("SELECT base_amount FROM transactions WHERE id=?", (gel_tx,)).fetchone()[0]
            == -10000
        )
    finally:
        c.close()


def test_reprice_uses_each_row_own_date(tmp_path: Path) -> None:
    c, uid = _db(tmp_path)
    try:
        store_rates(c, "2026-01-01", {"GEL": 30.0})
        store_rates(c, "2026-07-01", {"GEL": 40.0})
        lari = _account(c, "Lari")
        january = _add_tx(c, lari, -10000, "GEL", date="2026-01-15T10:00:00")
        july = _add_tx(c, lari, -20000, "GEL", date="2026-07-15T10:00:00")
        reprice_user(c, uid)
        amounts = dict(
            c.execute(
                "SELECT id, base_amount FROM transactions WHERE id IN (?, ?)", (january, july)
            )
        )
        assert amounts[january] == -300000
        assert amounts[july] == -800000
    finally:
        c.close()


def test_currency_valuation_accepts_case_sensitive_postgres_rows(tmp_path: Path) -> None:
    c, uid = _db(tmp_path)
    try:
        c.row_factory = postgres_row
        lari = _account(c, "Lari")
        store_rates(c, "2026-07-01", {"GEL": 30.0})
        _add_tx(c, lari, -100, "GEL")
        _add_tx(c, lari, -200, "GEL")
        assert account_currency(c, lari) == "GEL"
        assert base_currency_of_account(c, lari) == "RUB"
        assert reprice_all(c) == 2
        assert [
            row["base_amount"]
            for row in c.execute("SELECT base_amount FROM transactions ORDER BY id")
        ] == [-3000, -6000]
        assert reprice_user(c, uid) == 0
        validate_account_valuations(c, [lari])
    finally:
        c.close()


def test_zero_needs_no_quote_but_one_minor_unit_is_converted(tmp_path: Path) -> None:
    c, _ = _db(tmp_path)
    try:
        assert to_base(c, 0, "USD", "GEL", "2020-01-01") == 0
        store_rates(c, "2026-07-01", {"USD": 80})
        assert to_base(c, 1, "USD", "RUB", "2026-07-01") == 80
    finally:
        c.close()


@pytest.mark.parametrize("explicit_opening_date", [False, True])
def test_valuation_requires_the_historical_opening_quote(
    tmp_path: Path, *, explicit_opening_date: bool
) -> None:
    c, _ = _db(tmp_path, base="USD")
    try:
        lari = _account(c, "Lari")
        c.execute(
            "UPDATE accounts SET opening_balance=100, opening_date=? WHERE id=?",
            ("2020-01-01" if explicit_opening_date else None, lari),
        )
        _add_tx(c, lari, 100, "GEL", "2026-07-01" if explicit_opening_date else "2020-01-01")
        store_rates(c, "2026-07-01", {"USD": 80, "GEL": 20})
        with pytest.raises(RateUnavailableError, match=r"^no exchange rate for GEL$"):
            validate_account_valuations(c, [0, lari])
    finally:
        c.close()


@pytest.mark.parametrize("missing", ["USD", "GEL"])
def test_valuation_checks_both_sides_of_a_foreign_account_transaction(
    tmp_path: Path, missing: str
) -> None:
    c, _ = _db(tmp_path)
    try:
        lari = _account(c, "Lari")
        _add_tx(c, lari, 100, "USD", "2020-01-01")
        store_rates(c, "2020-01-01", {"USD": 80} if missing == "GEL" else {"GEL": 20})
        with pytest.raises(RateUnavailableError, match=rf"^no exchange rate for {missing}$"):
            validate_account_valuations(c, [lari])
        store_rates(c, "2020-01-01", {"USD": 80, "GEL": 20})
        validate_account_valuations(c, [lari])
    finally:
        c.close()


def test_valuation_rejects_a_row_that_cannot_reach_the_reporting_currency(
    tmp_path: Path,
) -> None:
    c, _ = _db(tmp_path, base="EUR")
    try:
        lari = _account(c, "Lari")
        _add_tx(c, lari, 100, "USD", "2020-01-01")
        store_rates(c, "2020-01-01", {"USD": 80, "GEL": 20})
        with pytest.raises(RateUnavailableError, match=r"^no exchange rate for EUR$"):
            validate_account_valuations(c, [lari])
        store_rates(c, "2020-01-01", {"USD": 80, "GEL": 20, "EUR": 100})
        validate_account_valuations(c, [lari])
    finally:
        c.close()


@pytest.mark.parametrize("sign", [1, -1])
def test_valuation_checks_the_largest_native_amount_not_only_rate_availability(
    tmp_path: Path, sign: int
) -> None:
    c, _ = _db(tmp_path)
    try:
        lari = _account(c, "Lari")
        store_rates(c, "2026-07-01", {"GEL": 0.5})
        _add_tx(c, lari, 1, "RUB")
        _add_tx(c, lari, sign * MAX_MONEY, "RUB")
        with pytest.raises(ConversionRangeError, match="supported money range"):
            validate_account_valuations(c, [lari])
    finally:
        c.close()
