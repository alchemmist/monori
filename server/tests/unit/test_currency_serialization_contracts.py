# Copyright (c) 2026
"""
Currency valuations retain their units across both database row contracts.
"""

import sqlite3
from dataclasses import asdict
from pathlib import Path
from unittest.mock import Mock

import pytest

from monori.server.app.auth import _user_from_row
from monori.server.app.db import connect
from monori.server.app.db_records import AccountRecord, RowTypeError
from monori.server.app.deps import serialize_account, serialize_transactions, snapshot
from monori.server.app.pg_runtime import Cursor as PostgresCursor
from monori.server.app.pg_runtime import Record
from monori.server.app.rates import store_rates
from monori.server.app.routers import accounts
from monori.server.tests.db_rows import postgres_row

USER = {
    "id": 7,
    "email": "money@example.com",
    "created_at": "2026-01-02",
    "is_admin": 1,
    "last_login": "2026-07-01",
    "base_currency": "USD",
    "default_account_id": 9,
}


def user_row(values: dict[str, int | str | None]) -> Record:
    row_type = type("UserRow", (Record,), {"_fields": tuple(values), "__slots__": ()})
    return row_type(tuple(values.values()))


def test_authenticated_user_preserves_currency_and_optional_preferences() -> None:
    expected = {**USER, "is_admin": True}
    user = _user_from_row(user_row(USER))
    assert user.is_admin is True
    assert asdict(user) == expected
    assert asdict(user.to_api_dict()) == expected
    nullable = {**USER, "last_login": None, "default_account_id": None, "is_admin": 0}
    assert asdict(_user_from_row(user_row(nullable))) == {**nullable, "is_admin": False}


@pytest.mark.parametrize("column", list(USER))
def test_authenticated_user_names_a_malformed_database_column(column: str) -> None:
    values = {**USER, column: "wrong" if isinstance(USER[column], int) else 12}
    with pytest.raises(RowTypeError, match=rf"^SQL column '{column}' must be "):
        _user_from_row(user_row(values))


def test_snapshot_prices_each_account_opening_and_transaction_at_its_date(tmp_path: Path) -> None:
    with connect(tmp_path / "ledger.db") as c:
        c.row_factory = postgres_row
        c.execute(
            "INSERT INTO users (id,email,email_canonical,password_hash,created_at,base_currency)"
            " VALUES (1,'u@example.com','u@example.com','unused','2026-01-01','USD')"
        )
        c.executemany(
            "INSERT INTO accounts (id,user_id,name,currency,opening_balance,opening_date,sort)"
            " VALUES (?,1,?,?,?,?,?)",
            [
                (1, "Rubles", "RUB", 8000, "2026-01-01", 1),
                (2, "Euros", "EUR", 100, None, 2),
                (3, "Dollars", "USD", 100, None, 3),
            ],
        )
        store_rates(c, "2026-01-01", {"USD": 80, "EUR": 120})
        store_rates(c, "2026-07-01", {"USD": 100, "EUR": 200})
        c.executemany(
            "INSERT INTO transactions (id,date,amount,currency,base_amount,account_id,hash)"
            " VALUES (?,?,?,?,?,?,?)",
            [
                (1, "2026-01-01", 100, "USD", 100, 2, "one"),
                (2, "2026-01-01", 100, "EUR", 150, 1, "two"),
                (3, "2026-07-01", 200, "USD", 200, 2, "three"),
            ],
        )
        account = AccountRecord.from_row(c.execute("SELECT * FROM accounts WHERE id=1").fetchone())
        assert serialize_account(account, c, 1).opening_base_amount == 100
        response = snapshot(c, 1)
        assert response.base_currency == "USD"
        assert [
            (a.id, a.currency, a.opening_balance, a.opening_base_amount) for a in response.accounts
        ] == [(1, "RUB", 8000, 100), (2, "EUR", 100, 150), (3, "USD", 100, 100)]
        assert [
            (t.id, t.currency, t.amount, t.base_amount, t.account_amount)
            for t in response.transactions
        ] == [(1, "USD", 100, 100, 67), (2, "EUR", 100, 150, 12000), (3, "USD", 200, 200, 100)]
        cursor = Mock(spec=PostgresCursor)
        cursor.conn = c
        cursor.execute.side_effect = c.cursor().execute
        rows = c.execute("SELECT * FROM transactions ORDER BY id").fetchall()
        assert [(tx.id, tx.account_amount) for tx in serialize_transactions(cursor, rows)] == [
            (1, 67),
            (2, 12000),
            (3, 100),
        ]
        usd = next(rate for rate in response.rates if rate["code"] == "USD")
        assert usd["rate"] == 100
        assert usd["day"] == "2026-07-01"


def test_reconciliation_uses_account_units_and_records_a_reporting_valuation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "reconcile.db"
    c = connect(path)
    c.execute(
        "INSERT INTO users (id,email,email_canonical,password_hash,created_at,base_currency)"
        " VALUES (1,'u@example.com','u@example.com','unused','2026-01-01','USD')"
    )
    c.execute(
        "INSERT INTO accounts (id,user_id,name,currency,opening_balance,opening_date)"
        " VALUES (1,1,'Lari','GEL',100,'2026-07-01')"
    )
    store_rates(c, "2026-07-01", {"USD": 80, "GEL": 20})
    c.execute(
        "INSERT INTO transactions (date,amount,currency,base_amount,account_id,hash,source)"
        " VALUES ('2026-07-01',100,'USD',100,1,'seed','adjustment')"
    )
    user = _user_from_row(c.execute("SELECT * FROM users WHERE id=1").fetchone())
    c.commit()
    c.close()

    def open_ledger() -> sqlite3.Connection:
        connection = sqlite3.connect(path)
        connection.row_factory = postgres_row
        return connection

    monkeypatch.setattr(accounts, "conn", open_ledger)
    assert accounts.reconcile_account(1, accounts.ReconcileBody(actual_balance=600), user) == {
        "delta": 100
    }
    c = open_ledger()
    try:
        assert tuple(
            c.execute(
                "SELECT amount,currency,base_amount FROM transactions ORDER BY id DESC LIMIT 1"
            ).fetchone()
        ) == (100, "GEL", 25)
        assert tuple(
            c.execute(
                "SELECT actual_balance,computed_balance,delta FROM reconcile_events"
            ).fetchone()
        ) == (600, 500, 100)
    finally:
        c.close()
