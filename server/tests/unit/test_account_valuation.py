# Copyright (c) 2026
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from monori.server.app import db, rates
from monori.server.app.account_valuation import AccountValuation, check_openings
from monori.server.app.finance import Balance
from monori.server.app.importer import tx_hash
from monori.server.app.pg_runtime import Record
from monori.server.app.routers import account_reconciliation, accounts
from monori.server.app.routers.accounts import insert_account, remove_account, update_account
from monori.server.app.routers.accounts_models import AccountBody, AccountPatch
from monori.server.app.value_types import MAX_MONEY


@contextmanager
def _rejected(status: int, detail: str) -> Iterator[None]:
    with pytest.raises(HTTPException) as error:
        yield
    assert (error.value.status_code, error.value.detail) == (status, detail)


def test_bounded_opening_and_move_queries(ledger: sqlite3.Connection) -> None:
    """Allow one account read plus two quotes per day, reusing the explicit opening price."""
    ledger.executescript("""
        UPDATE accounts SET opening_date='2020-01-02' WHERE id=11;
        INSERT INTO transactions (id,date,amount,description,account_id,hash,currency)
            VALUES (2,'2020-01-02T11:00:00',3,'Refund',10,'b','TRY'),
                   (3,'2020-01-03',1,'Other',10,'c','TRY');
    """)
    db.begin_write(ledger)
    rates.store_rates(ledger, "2020-01-03", {"TRY": (4, 1)})
    rows = ledger.execute("SELECT * FROM transactions ORDER BY id").fetchall()
    history: list[str] = []
    ledger.set_trace_callback(history.append)
    prices = AccountValuation(ledger, 1, 11)
    assert [prices.moved_base(row) for row in rows] == [-90, 9, 4]
    assert len(history) <= 5
    history.clear()
    prices.check_opening()
    assert not history
    check_openings(ledger, 1, {10})
    assert len(history) <= 2


def test_moved_amount_must_fit_the_native_range_too(ledger: sqlite3.Connection) -> None:
    ledger.execute("UPDATE users SET base_currency='TRY'")
    ledger.execute("UPDATE transactions SET amount=?", (MAX_MONEY,))
    prices = AccountValuation(ledger, 1, 12)
    (row,) = ledger.execute("SELECT * FROM transactions")
    with _rejected(400, "unsafe minor amount"):
        prices.moved_base(row)


@pytest.mark.parametrize("target", [-MAX_MONEY - 1, MAX_MONEY + 1, True])
def test_invalid_reconciliation_balance_is_rejected_before_opening_a_write(
    monkeypatch: pytest.MonkeyPatch, target: int
) -> None:
    connect = Mock()
    monkeypatch.setattr(account_reconciliation, "conn", connect)
    with _rejected(422, "balance exceeds the application money range"):
        account_reconciliation.reconcile(10, 1, target, valued=True)
    connect.assert_not_called()


@pytest.fixture
def ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[sqlite3.Connection]:
    monkeypatch.delenv("MONORI_DATABASE_URL", raising=False)
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "ledger.db"))

    def postgres_row(cursor: sqlite3.Cursor, values: tuple[int | str | None, ...]) -> Record:
        class QueryRow(Record):
            _fields = tuple(column[0] for column in cursor.description)

        return QueryRow(values)

    def write_connection() -> sqlite3.Connection:
        c = db.connect()
        assert isinstance(c, sqlite3.Connection)
        c.row_factory = postgres_row

        def require_lock(action: int, *_: object) -> int:
            if action == sqlite3.SQLITE_READ and not c.in_transaction:
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        c.set_authorizer(require_lock)
        return c

    monkeypatch.setattr(accounts, "conn", write_connection)
    monkeypatch.setattr(account_reconciliation, "conn", write_connection)
    with closing(db.connect()) as c:
        assert isinstance(c, sqlite3.Connection)
        c.row_factory = postgres_row
        c.executescript("""
            INSERT INTO users (id,email,email_canonical,password_hash,created_at)
                VALUES (1,'a@s.t','a@s.t','x','t'), (2,'b@s.t','b@s.t','x','t');
            INSERT INTO accounts (id,user_id,name,currency,opening_balance,off_budget,sort)
                VALUES (10,1,'From','USD',0,0,1), (11,1,'To','USD',100,0,2),
                       (12,1,'Cash','RUB',0,0,3), (13,1,'Reserve','USD',0,1,4);
            INSERT INTO transactions (id,date,amount,description,account_id,hash,currency)
                VALUES (1,'2020-01-02T10:00:00',-30,'Tea',10,'a','TRY');
            INSERT INTO bank_connections (id,user_id,bank,kind,created_at,updated_at)
                VALUES (5,1,'tinkoff','import','t','t');
            UPDATE users SET default_account_id=10 WHERE id=1;
        """)
        rates.store_rates(c, "2020-01-02", {"USD": (90, 1), "TRY": (3, 1)})
        c.commit()
        yield c


def test_guarded_account_insert_and_opening_update(ledger: sqlite3.Connection) -> None:
    body = AccountBody(name="FX", currency="usd", openingBalance=100, openingDate="2020-01-01")
    with pytest.raises(HTTPException, match="no exchange rate for USD"):
        insert_account(body, 1, valued=True)
    body.opening_date = "2020-01-02"
    body.icon_image = "data:image/png;base64,QQ=="
    body.connection_id = 5
    account = insert_account(body, 1, valued=True).id
    assert account is not None
    row = ledger.execute("SELECT * FROM accounts WHERE id=?", (account,)).fetchone()
    assert (row["type"], row["icon"], row["color"]) == ("other", "wallet", "#5b6472")
    assert (row["currency"], row["opening_balance"], row["sort"]) == ("USD", 100, 5)
    assert row["bank_ref"] == row["card_tails"] == ""
    assert (row["icon_image"], row["connection_id"]) == (body.icon_image, 5)
    with pytest.raises(HTTPException, match="already exists"):
        insert_account(body, 1, valued=True)
    with _rejected(409, "account with this name already exists"):
        update_account(account, AccountPatch(name="Cash"), 1, valued=True)
    with _rejected(409, "account currency cannot be changed"):
        update_account(account, AccountPatch(currency="EUR"), 1, valued=True)
    with pytest.raises(HTTPException, match="no exchange rate for USD"):
        update_account(account, AccountPatch(openingDate="2020-01-01"), 1, valued=True)
    with pytest.raises(HTTPException, match="unsafe minor amount"):
        update_account(account, AccountPatch(openingBalance=MAX_MONEY), 1, valued=True)
    patch = AccountPatch(name="Card", currency="USD", openingBalance=0, cardTails=["*1234"])
    assert update_account(account, patch, 1, valued=True) == {"ok": True}
    row = ledger.execute("SELECT * FROM accounts WHERE id=?", (account,)).fetchone()
    assert (row["name"], row["opening_balance"], row["card_tails"]) == ("Card", 0, "1234")
    assert row["opening_date"] == "2020-01-02"


def test_legacy_insert_and_patch_do_not_require_prices(
    ledger: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = AccountBody(name="Old", currency="CHF", bankRef=" a ", offBudget=True, openingBalance=2)
    with monkeypatch.context() as legacy:
        legacy.setattr(accounts, "conn", db.connect)
        account = insert_account(body, 1).id
    assert account is not None
    update_account(account, AccountPatch(openingBalance=1, connectionId=5), 1)
    row = ledger.execute("SELECT * FROM accounts WHERE id=?", (account,)).fetchone()
    assert row["connection_id"] == 5
    assert (row["bank_ref"], row["off_budget"], row["opening_balance"]) == ("a", 1, 1)
    assert insert_account(AccountBody(name="Default"), 1, valued=True).id is not None
    row = ledger.execute("SELECT * FROM accounts WHERE name='Default'").fetchone()
    assert (row["currency"], row["opening_balance"]) == ("RUB", 0)
    remove_account(10, 1, 11)
    row = ledger.execute("SELECT account_id, base_amount FROM transactions").fetchone()
    assert tuple(row) == (11, None)


def test_opening_requires_owned_canonical_denominations_and_calendar_days(
    ledger: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rates, "today_iso", lambda: "2020-01-01")
    with _rejected(404, "account not found"):
        check_openings(ledger, 2, {11})
    with _rejected(400, "no exchange rate for USD"):
        check_openings(ledger, 1, {11})
    ledger.execute("UPDATE accounts SET opening_balance=2 WHERE id=10")
    check_openings(ledger, 1, {10})
    ledger.execute("UPDATE accounts SET opening_date='', opening_balance=0 WHERE id=10")
    with pytest.raises(HTTPException, match="date must be ISO"):
        check_openings(ledger, 1, {10})
    ledger.execute("UPDATE users SET base_currency='EUR'")
    rates.store_rates(ledger, "2020-01-02", {"EUR": (5, 1)})
    prices = AccountValuation(ledger, 1, 11)
    assert prices.to_base(2, "2020-01-02") == 36
    assert prices.moved_base(ledger.execute("SELECT * FROM transactions").fetchone()) == -18
    ledger.execute("UPDATE users SET base_currency='XXX'")
    with pytest.raises(HTTPException, match="missing or unconfirmed currency"):
        check_openings(ledger, 1, {11})


@pytest.mark.parametrize("preference", [b"", b"RUB"])
def test_blob_reporting_preference_aborts_valued_writes(
    ledger: sqlite3.Connection, preference: bytes
) -> None:
    ledger.execute("UPDATE users SET base_currency=? WHERE id=1", (preference,))
    ledger.commit()
    with _rejected(400, "missing or unconfirmed currency"):
        update_account(12, AccountPatch(name="Renamed", openingBalance=6), 1, valued=True)
    (row,) = ledger.execute("SELECT name, opening_balance FROM accounts WHERE id=12")
    assert tuple(row) == ("Cash", 0)
    with _rejected(400, "missing or unconfirmed currency"):
        account_reconciliation.reconcile(12, 1, 6, valued=True)
    assert ledger.execute("SELECT id FROM transactions WHERE account_id=12").fetchone() is None
    assert ledger.execute("SELECT id FROM reconcile_events").fetchone() is None


def test_guarded_move_only_rehashes_owned_rows_and_clears_source_default(
    ledger: sqlite3.Connection,
) -> None:
    ledger.execute("UPDATE transactions SET actual_account_amount=0")
    ledger.commit()
    with _rejected(409, "cannot reassign an explicit bank posting"):
        remove_account(10, 1, 11, valued=True)
    ledger.executescript("""
        UPDATE transactions SET actual_account_amount=NULL;
        INSERT INTO accounts (id,user_id,name,currency) VALUES (20,2,'Private','USD');
        INSERT INTO transactions (id,date,amount,description,account_id,hash,currency)
            VALUES (2,'2010-01-01',5,'Other',20,'private','USD');
        UPDATE users SET default_account_id=20 WHERE id=2;
    """)
    with _rejected(400, "unknown reassign target"):
        remove_account(10, 1, 20, valued=True)
    assert remove_account(10, 1, 11, valued=True) == {"ok": True}
    row = ledger.execute("SELECT * FROM transactions WHERE id=1").fetchone()
    assert row["hash"] == tx_hash(11, "2020-01-02T10:00:00", -30, "Tea")
    assert (row["account_id"], row["currency"], row["base_amount"]) == (11, "TRY", -90)
    assert dict(ledger.execute("SELECT id,default_account_id FROM users")) == {1: None, 2: 20}
    other = ledger.execute("SELECT * FROM transactions WHERE id=2").fetchone()
    assert (other["account_id"], other["hash"], other["base_amount"]) == (20, "private", None)
    assert ledger.execute("SELECT id FROM accounts WHERE id=10").fetchone() is None


@pytest.mark.parametrize(
    ("target", "status", "message"),
    [
        (None, 400, "account has transactions; a reassign target is required"),
        (10, 400, "unknown reassign target"),
        (12, 409, "cannot reassign transactions across currencies"),
        (13, 409, "cannot reassign transactions across the budget boundary"),
    ],
)
def test_valued_reassignment_still_requires_a_compatible_destination(
    ledger: sqlite3.Connection, target: int | None, status: int, message: str
) -> None:
    with _rejected(status, message):
        remove_account(10, 1, target, valued=True)
    assert ledger.execute("SELECT account_id FROM transactions").fetchone()[0] == 10


def test_reconcile_native_adjustment_and_receipt_fields(ledger: sqlite3.Connection) -> None:
    assert account_reconciliation.reconcile(11, 1, 80, valued=True) == {"delta": -20}
    adjustment = ledger.execute("SELECT * FROM transactions WHERE account_id=11").fetchone()
    assert (adjustment["amount"], adjustment["currency"]) == (-20, "USD")
    assert adjustment["base_amount"] == -1800
    assert adjustment["description"] == "Reconcile adjustment"
    assert adjustment["source"] == "adjustment"
    assert adjustment["hash"] == tx_hash(11, adjustment["date"], -20, "Reconcile adjustment")
    receipt = ledger.execute("SELECT * FROM reconcile_events").fetchone()
    assert (receipt["user_id"], receipt["account_id"]) == (1, 11)
    assert (receipt["actual_balance"], receipt["computed_balance"]) == (80, 100)
    assert receipt["delta"] == -20
    assert receipt["adjustment_tx_id"] == adjustment["id"]
    when = datetime.fromisoformat(receipt["created_at"])
    assert when.tzinfo == UTC
    assert when.strftime("%Y-%m-%dT%H:%M:%S") == adjustment["date"]
    assert account_reconciliation.reconcile(11, 1, 80, valued=True) == {"delta": 0}
    latest = ledger.execute("SELECT * FROM reconcile_events ORDER BY id DESC").fetchone()
    assert latest["adjustment_tx_id"] is None
    assert latest["delta"] == 0


def test_legacy_reconcile_keeps_raw_units(ledger: sqlite3.Connection) -> None:
    with _rejected(409, "reconciliation requires native account movements"):
        account_reconciliation.reconcile(10, 1, -1, valued=True)
    with _rejected(404, "account not found"):
        account_reconciliation.reconcile(10, 2, -1)
    assert account_reconciliation.reconcile(10, 1, -1) == {"delta": -1}
    row = ledger.execute("SELECT * FROM transactions WHERE source='adjustment'").fetchone()
    assert (row["currency"], row["base_amount"]) == ("", None)
    assert account_reconciliation.reconcile(11, 1, 100) == {"delta": 0}
    assert ledger.execute("SELECT COUNT(*) FROM reconcile_events").fetchone()[0] == 2


def test_guarded_updates_respect_refunds_and_transfers(ledger: sqlite3.Connection) -> None:
    ledger.executescript("""
        INSERT INTO transactions (id,date,amount,description,account_id,hash,currency)
            VALUES (2,'2020-01-03',30,'Refund',11,'b','TRY');
        INSERT INTO refund_links (refund_tx_id,original_tx_id) VALUES (2,1);
    """)
    update_account(11, AccountPatch(offBudget=False), 1, valued=True)
    with _rejected(409, "unlink refunds between accounts before changing budget participation"):
        update_account(11, AccountPatch(offBudget=True), 1, valued=True)
    ledger.executescript("""
        DELETE FROM refund_links;
        INSERT INTO transfers (id,user_id,out_tx_id,in_tx_id,origin,note,created_at)
            VALUES ('t',1,1,2,'manual','','2020-01-04');
        UPDATE transactions SET transfer_id='t';
    """)
    with _rejected(409, "split transfers between these accounts first"):
        remove_account(10, 1, 11, valued=True)


def test_opening_and_conversion_limits(ledger: sqlite3.Connection) -> None:
    cash = AccountValuation(ledger, 1, 12)
    for value in (MAX_MONEY, -MAX_MONEY):
        assert cash.to_base(value, "2020-01-01") == value
    dollars = AccountValuation(ledger, 1, 11)
    assert dollars.to_base(0, "2019-01-01") == 0
    rates.store_rates(ledger, "2020-01-03", {"USD": (2**63 - 1, 1)})
    with _rejected(400, "conversion overflow"):
        dollars.to_base(-2, "2020-01-03")
    ledger.execute("UPDATE transactions SET currency=''")
    with _rejected(400, "missing or unconfirmed currency"):
        dollars.moved_base(ledger.execute("SELECT * FROM transactions").fetchone())


def test_guarded_creation_rejects_invalid_input(ledger: sqlite3.Connection) -> None:
    with pytest.raises(HTTPException, match="unknown currency ''; known currencies:"):
        insert_account(AccountBody(name="Bad", currency=""), 1, valued=True)
    with pytest.raises(HTTPException, match="icon image must be"):
        insert_account(AccountBody(name="Bad", iconImage="bad"), 1, valued=True)
    assert ledger.execute("SELECT id FROM accounts WHERE name='Bad'").fetchone() is None


def test_missing_insert_id_aborts_before_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    c = Mock()
    c.execute.return_value.fetchone.return_value = None
    c.execute.return_value.lastrowid = None
    monkeypatch.setattr(accounts, "conn", lambda: c)
    with pytest.raises(TypeError, match="SQL column 'account id' must be an int"):
        insert_account(AccountBody(name="Other"), 1, valued=True)
    c.commit.assert_not_called()


def test_missing_balance_result_never_posts_a_receipt(
    ledger: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        account_reconciliation, "balances", Mock(return_value={11: Balance(100, None)})
    )
    with pytest.raises(RuntimeError, match=r"^missing reconciliation result$"):
        account_reconciliation.reconcile(11, 1, 99, valued=True)
    assert ledger.execute("SELECT id FROM reconcile_events").fetchone() is None
