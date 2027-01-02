# Copyright (c) 2026
import sqlite3
from contextlib import closing
from dataclasses import FrozenInstanceError
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import TypeAdapter

from monori.server.app import db, deps, ledger_projection, rates
from monori.server.app.auth import user_by_id
from monori.server.app.ledger_projection import (
    UnpricedLedgerError,
    ValuedPage,
    ValuedSnapshot,
    ValuedUser,
    _day,
    ledger_read,
)
from monori.server.app.pg_runtime import Record, record_factory
from monori.server.app.routers.transactions_models import TransactionListFilters
from monori.server.app.transaction_queries import read_page
from monori.server.app.value_types import MAX_MONEY


@pytest.fixture
def ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "ledger.db"))
    monkeypatch.setattr(rates, "today_iso", lambda: "2026-02-01")
    statements: list[str] = []

    def connect() -> sqlite3.Connection:
        c = db.connect(db.DB_PATH)
        assert isinstance(c, sqlite3.Connection)
        c.set_trace_callback(statements.append)
        return c

    monkeypatch.setattr(deps, "conn", connect)
    with closing(connect()) as c:
        c.executescript("""
            INSERT INTO users (id,email,email_canonical,password_hash,created_at,base_currency)
                VALUES (1,'a@s.t','a@s.t','x','t','EUR'), (2,'b@s.t','b@s.t','x','t','RUB');
            INSERT INTO accounts (id,user_id,name,currency,opening_balance,opening_date)
                VALUES (10,1,'USD','USD',500,NULL), (11,1,'dated','USD',-500,'2026-01-01'),
                       (12,1,'empty','USD',100,NULL), (20,2,'other','RUB',0,NULL);
            INSERT INTO transactions
                (id,date,amount,description,account_id,hash,currency,base_amount,actual_account_amount)
                VALUES (1,'2026-01-03T23:10:00-03:00',-300000,'Tea',10,'a','TRY',-9000,-10000),
                       (2,'2026-01-04',300000,'Refund',10,'b','TRY',8700,9700),
                       (3,'2026-01-04',-300,'Tea',10,'c','TRY',-9,NULL),
                       (4,'2026-01-05',-300,'Tea',10,'d','TRY',-9,0),
                       (5,'2026-01-01',10,'Other',20,'e','',NULL,NULL);
            INSERT INTO exchange_rates (day,code,numerator,denominator)
                VALUES ('2026-01-01','USD',80,1), ('2026-01-02','USD',90,1),
                       ('2026-01-06','USD',120,1), ('2026-01-01','EUR',100,1),
                       ('2026-01-01','TRY',3,1), ('2026-01-04','TRY',29,10),
                       ('2026-01-01','CHF',9007199254740993,9007199254740992),
                       ('2026-02-02','TRY',42,1);
        """)
    statements.clear()
    return statements


@pytest.mark.parametrize(("server", "client"), [(False, False), (True, False), (False, True)])
def test_ledger_read_requires_both_decisions(
    ledger: list[str], *, server: bool, client: bool
) -> None:
    with ledger_read(user_by_id(1), server_ready=server, compatible_client=client) as projection:
        assert projection is None
    assert ledger == []


def test_snapshot_projects_dated_amounts_and_preserves_bank_facts(ledger: list[str]) -> None:
    user = user_by_id(1)
    with ledger_read(user, server_ready=True, compatible_client=True) as projection:
        assert projection is not None
        valued_user = projection.user()
        assert valued_user.id == user.id
        assert valued_user.email == user.email
        assert (
            TypeAdapter(ValuedUser).dump_python(valued_user, by_alias=True)["baseCurrency"] == "EUR"
        )
        full = projection.snapshot()
        light = projection.snapshot(tx_limit=2)
        assert light.transactions == full.transactions[-2:]
        assert full.transactions_total == light.transactions_total == 4
        assert full.base_currency == "EUR"
        assert [a.opening_base_amount for a in full.accounts] == [450, -400, 120]
        assert [(a.id, a.opening_balance) for a in full.accounts] == [
            (10, 500),
            (11, -500),
            (12, 100),
        ]
        payload = TypeAdapter(ValuedSnapshot).dump_python(full, mode="json", by_alias=True)
        assert payload["baseCurrency"] == "EUR"
        assert payload["accounts"][0]["openingBaseAmount"] == 450
        assert [
            (r["amount"], r["currency"], r["baseAmount"], r["accountAmount"])
            for r in payload["transactions"]
        ] == [
            (-300000, "TRY", -9000, -10000),
            (300000, "TRY", 8700, 9700),
            (-300, "TRY", -9, -10),
            (-300, "TRY", -9, 0),
        ]
        assert [r.get("actualAccountAmount") for r in payload["transactions"]] == [
            -10000,
            9700,
            None,
            0,
        ]
        assert "actualAccountAmount" not in payload["transactions"][2]
        quotes = {r["code"]: r for r in payload["rates"]}
        assert quotes["TRY"]["day"] == "2026-01-04"
        assert quotes["CHF"]["numerator"] == "9007199254740993"
        assert quotes["CHF"]["denominator"] == "9007199254740992"
        assert quotes["CHF"]["stale"] is True
        assert quotes["RUB"]["source"] == "pivot"
        assert TypeAdapter(ValuedSnapshot).validate_python(payload) == full
    assert sum("actual_account_amount" in sql for sql in ledger) == 1
    with pytest.raises(UnpricedLedgerError, match=r"^ledger read is closed$"):
        projection.user()


@pytest.mark.usefixtures("ledger")
def test_returned_rates_cannot_change_later_snapshots() -> None:
    with ledger_read(user_by_id(1), server_ready=True, compatible_client=True) as projection:
        assert projection is not None
        quotes = projection.snapshot().rates
        quote = next(q for q in quotes if q.code == "TRY")
        for field in ("numerator", "denominator"):
            with pytest.raises(FrozenInstanceError):
                setattr(quote, field, "42")
        quotes.clear()
        later = next(q for q in projection.snapshot().rates if q.code == "TRY")
        assert (later.numerator, later.denominator, later.day) == ("29", "10", "2026-01-04")


def test_paged_projection_reuses_readiness_and_keeps_scope(ledger: list[str]) -> None:
    user = user_by_id(1)
    with ledger_read(user, server_ready=True, compatible_client=True) as projection:
        assert projection is not None
        assert sum("exchange_rates" in sql for sql in ledger) == 2
        assert sum("actual_account_amount" in sql for sql in ledger) == 1
        assert sum("base_currency" in sql for sql in ledger) == 1
        ledger.clear()
        assert projection.user().base_currency == "EUR"
        assert ledger == []
        for offset, ids in [(0, [4, 3]), (2, [1])]:
            filters = TransactionListFilters(limit=2, offset=offset, q="tea")
            page = projection.page(filters)
            assert TypeAdapter(ValuedPage).dump_python(page, by_alias=True)["total"] == 3
            assert [r.id for r in page.rows] == ids
            assert page.rows[-1].account_amount == (-10 if not offset else -10000)
        assert len(ledger) == 8
        assert not any("exchange_rates" in sql or "base_amount" in sql for sql in ledger)
    with pytest.raises(UnpricedLedgerError, match=r"^ledger read is closed$"):
        projection.page(TransactionListFilters())
    with pytest.raises(UnpricedLedgerError, match=r"^ledger read is closed$"):
        projection.snapshot()


@pytest.mark.usefixtures("ledger")
@pytest.mark.parametrize(
    ("statement", "reason"),
    [
        (
            "UPDATE transactions SET base_amount=NULL, hidden=1 WHERE id=1",
            "missing reporting amount",
        ),
        ("UPDATE transactions SET base_amount=-9001 WHERE id=1", "stale reporting amount"),
        ("UPDATE transactions SET actual_account_amount=10000 WHERE id=1", "opposite posting sign"),
        ("UPDATE transactions SET actual_account_amount=-9700 WHERE id=2", "opposite posting sign"),
        ("UPDATE accounts SET opening_date='' WHERE id=12", "invalid valuation date"),
        ("UPDATE accounts SET opening_date='2026-02-29' WHERE id=10", "invalid valuation date"),
        ("UPDATE transactions SET currency='  ' WHERE id=1", "missing or unconfirmed currency"),
        ("UPDATE transactions SET currency='XXX' WHERE id=1", "missing or unconfirmed currency"),
        ("UPDATE transactions SET date='2026-02-29' WHERE id=1", "invalid valuation date"),
        ("UPDATE users SET base_currency='XXX' WHERE id=1", "missing or unconfirmed currency"),
        ("UPDATE accounts SET currency='XXX' WHERE id=10", "missing or unconfirmed currency"),
        (
            "DELETE FROM exchange_rates WHERE code='TRY' AND day<'2026-01-04'",
            "missing dated quote for TRY",
        ),
        ("DELETE FROM exchange_rates WHERE code='EUR'", "missing dated quote for EUR"),
        (
            "DELETE FROM exchange_rates WHERE code='USD' AND day='2026-01-01'",
            "missing dated quote for USD",
        ),
        (
            "UPDATE transactions SET actual_account_amount=9007199254740992 WHERE id=1",
            "unsafe minor amount",
        ),
        ("UPDATE transactions SET amount=9007199254740992 WHERE id=1", "unsafe minor amount"),
        (
            "UPDATE exchange_rates SET numerator=9223372036854775807 WHERE code='TRY'",
            "conversion overflow",
        ),
    ],
)
def test_ledger_read_rejects_unpriced_history_before_any_window(
    statement: str, reason: str
) -> None:
    with closing(db.connect()) as c:
        c.execute(statement)
        c.commit()
    with (
        pytest.raises(UnpricedLedgerError) as error,
        ledger_read(user_by_id(1), server_ready=True, compatible_client=True),
    ):
        pytest.fail("issued a projection for unresolved history")
    assert str(error.value) == reason


@pytest.mark.usefixtures("ledger")
def test_explicit_posting_bypasses_only_native_conversion() -> None:
    with closing(db.connect()) as c:
        c.execute("UPDATE accounts SET opening_balance=0 WHERE user_id=1")
        c.execute("DELETE FROM exchange_rates WHERE code='USD'")
        c.commit()
    with (
        pytest.raises(UnpricedLedgerError, match="missing dated quote for USD"),
        ledger_read(user_by_id(1), server_ready=True, compatible_client=True),
    ):
        pytest.fail("a null posting still requires a dated quote")
    with closing(db.connect()) as c:
        c.execute("UPDATE transactions SET actual_account_amount=0 WHERE id IN (2,3)")
        c.commit()
    with ledger_read(user_by_id(1), server_ready=True, compatible_client=True) as projection:
        assert projection is not None
        state = projection.snapshot()
        assert [r.account_amount for r in state.transactions] == [-10000, 0, 0, 0]
        assert [r.actual_account_amount for r in state.transactions] == [-10000, 0, 0, 0]
        assert {a.opening_base_amount for a in state.accounts} == {0}


def test_ledger_read_defaults_to_legacy_even_with_unpriced_rows(ledger: list[str]) -> None:
    user = user_by_id(2)
    with ledger_read(user) as projection:
        assert projection is None
    with ledger_read(user, server_ready=True) as projection:
        assert projection is None
    with ledger_read(user, compatible_client=True) as projection:
        assert projection is None
    assert ledger == []


@pytest.mark.usefixtures("ledger")
@pytest.mark.parametrize(
    ("amount", "source", "target", "day"),
    [
        (-17, "USD", "RUB", "2026-01-02"),
        (45, "RUB", "USD", "2026-01-05"),
        (-135, "RUB", "USD", "2026-01-05"),
        (3000, "TRY", "USD", "2026-01-04"),
        (-3000, "USD", "TRY", "2026-01-05"),
        (17, "USD", "RUB", "2025-12-31"),
        (-17, "RUB", "USD", "2025-12-31"),
    ],
)
def test_account_conversion_matches_dated_rates_convert(
    amount: int, source: str, target: str, day: str
) -> None:
    with closing(db.connect()) as c:
        c.execute("UPDATE users SET base_currency=? WHERE id=2", (source,))
        c.execute("UPDATE accounts SET currency=? WHERE id=20", (target,))
        c.execute(
            "UPDATE transactions SET date=?, amount=?, currency=?, base_amount=? WHERE id=5",
            (day, amount, source, amount),
        )
        c.commit()
        read = ledger_read(user_by_id(2), server_ready=True, compatible_client=True)
        if day == "2025-12-31":
            with pytest.raises(rates.RateUnavailableError, match="no exchange rate for USD"):
                rates.convert(c, amount, source, target, day)
            with pytest.raises(UnpricedLedgerError, match="missing dated quote for USD"), read:
                pytest.fail("a future quote cannot price the transaction")
            return
        expected = rates.convert(c, amount, source, target, day)
        with read as projection:
            assert projection is not None
            assert projection.snapshot().transactions[0].account_amount == expected


@pytest.mark.usefixtures("ledger")
def test_same_currency_and_zero_do_not_require_quotes() -> None:
    with closing(db.connect()) as c:
        c.execute("UPDATE transactions SET currency='RUB', amount=0, base_amount=0 WHERE id=5")
        c.execute("UPDATE users SET base_currency='CHF' WHERE id=2")
        c.execute(
            "INSERT INTO transactions"
            " (date,amount,account_id,hash,currency,base_amount,actual_account_amount)"
            " VALUES ('2026-01-02',37,20,'chf','CHF',37,43)"
        )
        c.execute("DELETE FROM exchange_rates")
        c.commit()
        with pytest.raises(rates.RateUnavailableError, match="no exchange rate for CHF"):
            rates.convert(c, 0, "RUB", "CHF", "2026-01-01")
    with ledger_read(user_by_id(2), server_ready=True, compatible_client=True) as projection:
        assert projection is not None
        state = projection.snapshot()
        assert state.transactions[0].base_amount == 0
        assert state.transactions[0].account_amount == 0
        assert state.transactions[0].actual_account_amount is None
        assert state.transactions[1].base_amount == 37
        assert state.transactions[1].account_amount == 43
        assert [quote.code for quote in state.rates] == ["RUB"]


def test_day_preserves_the_posting_calendar_date_without_time_or_offset() -> None:
    assert _day("2026-01-03T23:10:00-03:00") == "2026-01-03"


@pytest.mark.usefixtures("ledger")
def test_exact_money_boundaries_and_ruble_pivot() -> None:
    with closing(db.connect()) as c:
        c.execute("UPDATE transactions SET actual_account_amount=? WHERE id=1", (-MAX_MONEY,))
        c.execute("UPDATE transactions SET actual_account_amount=? WHERE id=2", (MAX_MONEY,))
        c.execute("UPDATE accounts SET currency='RUB' WHERE id=10")
        c.commit()
    with ledger_read(user_by_id(1), server_ready=True, compatible_client=True) as projection:
        assert projection is not None
        state = projection.snapshot()
        assert state.accounts[0].opening_base_amount == 5
        assert [r.account_amount for r in state.transactions] == [-MAX_MONEY, MAX_MONEY, -870, 0]


@pytest.mark.usefixtures("ledger")
def test_read_pins_one_quote_day_with_postgres_column_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def record(
        cursor: sqlite3.Cursor, values: tuple[int | float | str | bytes | None, ...]
    ) -> Record:
        columns = [SimpleNamespace(name=column[0].lower()) for column in cursor.description]
        return record_factory(Mock(description=columns))(values)

    user = user_by_id(1)
    c = db.connect()
    assert isinstance(c, sqlite3.Connection)
    c.row_factory = record
    monkeypatch.setattr(deps, "conn", lambda: c)
    monkeypatch.setattr(rates, "today_iso", Mock(side_effect=["2026-02-01", "2026-02-02"]))
    with ledger_read(user, server_ready=True, compatible_client=True) as projection:
        assert projection is not None
        assert c.in_transaction
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            c.execute("UPDATE transactions SET base_amount=NULL WHERE id=1")
        snapshot = projection.snapshot()
        assert next(q for q in snapshot.rates if q.code == "TRY").day == "2026-01-04"
        assert snapshot.transactions[0].base_amount == -9000
    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        c.execute("SELECT 1")


@pytest.mark.usefixtures("ledger")
def test_read_rejects_an_unverified_page_row(monkeypatch: pytest.MonkeyPatch) -> None:
    filters = TransactionListFilters()
    with closing(db.connect()) as c:
        foreign = read_page(c, user_by_id(2), filters)
    assert [row.id for row in foreign.rows] == [5]
    with ledger_read(user_by_id(1), server_ready=True, compatible_client=True) as projection:
        assert projection is not None
        assert [r.id for r in projection.page(filters).rows] == [4, 3, 2, 1]
        monkeypatch.setattr(ledger_projection, "read_page", Mock(return_value=foreign))
        with pytest.raises(UnpricedLedgerError, match=r"^transaction was not verified$"):
            projection.page(filters)
