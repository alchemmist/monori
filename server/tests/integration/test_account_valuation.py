# Copyright (c) 2026
from contextlib import closing

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from monori.server.app import db, rates
from monori.server.app.account_valuation import check_openings
from monori.server.app.auth import user_by_id
from monori.server.app.importer import tx_hash
from monori.server.app.ledger_projection import ledger_read
from monori.server.app.routers.account_reconciliation import reconcile
from monori.server.app.routers.accounts import insert_account, remove_account, update_account
from monori.server.app.routers.accounts_models import AccountBody, AccountPatch
from monori.server.app.value_types import MAX_MONEY
from monori.server.tests.conftest import AccountOptions, Api, TransactionOptions

pytestmark = pytest.mark.integration


@pytest.fixture
def uid(client: TestClient) -> int:
    return int(client.get("/api/auth/me").json()["id"])


def _quotes(day: str, **quotes: int) -> None:
    with closing(db.connect()) as c:
        rates.store_rates(c, day, {code: (value, 1) for code, value in quotes.items()})
        c.commit()


def _movement(client: TestClient, account: int, code: str, amount: int = -125) -> int:
    row = {"accountId": account, "date": "2020-01-01", "amount": amount, "currency": code}
    response = client.post("/api/transactions", json=row)
    assert response.status_code == 200, response.text
    return int(response.json()["id"])


def test_guarded_create_and_patch_roll_back_missing_opening_prices(
    api: Api, uid: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rates, "today_iso", lambda: "2020-01-02")
    _quotes("2020-01-03", USD=90)
    body = AccountBody(name="Checking", currency=" usd ", openingBalance=-100)
    with pytest.raises(HTTPException, match="no exchange rate for USD") as error:
        insert_account(body, uid, valued=True)
    assert error.value.status_code == 400
    assert "Checking" not in {a.name for a in api.snapshot().accounts}
    _quotes("2020-01-02", USD=80)
    account = insert_account(body, uid, valued=True).id
    assert account is not None
    before = api.acct(account)
    assert before.currency == "USD"
    patch = AccountPatch(name="New", openingBalance=250, openingDate="2020-01-01T23:59:59-05:00")
    with pytest.raises(HTTPException, match="no exchange rate for USD"):
        update_account(account, patch, uid, valued=True)
    assert api.acct(account) == before
    _quotes("2020-01-01", USD=75)
    update_account(account, patch, uid, valued=True)
    with ledger_read(user_by_id(uid), server_ready=True, compatible_client=True) as read:
        assert read is not None
        saved = next(a for a in read.snapshot().accounts if a.id == account)
        assert saved.name == "New"
        assert (saved.opening_balance, saved.opening_base_amount) == (250, 18750)


@pytest.mark.parametrize("code", ["BAD", "", "  "])
def test_unknown_account_currency_rejected_even_for_zero_opening(uid: int, code: str) -> None:
    with pytest.raises(HTTPException, match="unknown currency"):
        insert_account(AccountBody(name="Bad", currency=code), uid, valued=True)


def test_opening_follows_first_hidden_transaction_unless_explicit(api: Api, uid: int) -> None:
    account = insert_account(AccountBody(name="Euro", currency="EUR"), uid, valued=True).id
    assert account is not None
    _quotes("2020-02-01", EUR=100)
    api.tx("2020-02-03", 100, TransactionOptions(account_id=account))
    first = api.tx("2020-01-03", -100, TransactionOptions(account_id=account))
    with closing(db.connect()) as c:
        c.execute("UPDATE transactions SET hidden=1 WHERE id=?", (first,))
        c.commit()
    with pytest.raises(HTTPException, match="no exchange rate for EUR"):
        update_account(account, AccountPatch(openingBalance=1), uid, valued=True)
    assert api.acct(account).opening_balance == 0
    patch = AccountPatch(openingBalance=1, openingDate="2020-02-01")
    update_account(account, patch, uid, valued=True)
    assert api.acct(account).opening_balance == 1


def test_owner_reporting_currency_and_safe_range_checked_under_lock(api: Api, uid: int) -> None:
    account = api.account("Checking")
    with closing(db.connect()) as c:
        c.execute("UPDATE users SET base_currency='EUR' WHERE id=?", (uid,))
        c.commit()
    patch = AccountPatch(openingBalance=MAX_MONEY, openingDate="2020-01-01")
    with pytest.raises(HTTPException, match="no exchange rate for EUR"):
        update_account(account, patch, uid, valued=True)
    with closing(db.connect()) as c:
        rates.store_rates(c, "2020-01-01", {"EUR": (1, 2)})
        c.commit()
    with pytest.raises(HTTPException, match="unsafe minor amount"):
        update_account(account, patch, uid, valued=True)
    assert api.acct(account).opening_balance == 0
    euro = AccountBody(name="Euro", currency="EUR", openingBalance=-1, openingDate="2019-01-01")
    assert insert_account(euro, uid, valued=True).id is not None


@pytest.mark.parametrize("affected", ["source", "destination"])
def test_move_checks_both_openings(api: Api, uid: int, affected: str) -> None:
    opening = AccountOptions(currency="USD", opening_balance=1)
    source = api.account("From", opening if affected == "source" else None)
    target = api.account("To", opening if affected == "destination" else None)
    tx = api.tx("2020-01-01", -100, TransactionOptions(account_id=source))
    api.tx("2020-02-01", 100, TransactionOptions(account_id=source))
    api.tx("2020-02-01", 100, TransactionOptions(account_id=target))
    if affected == "source":
        _quotes("2020-01-01", USD=80)
        _quotes("2020-02-01", USD=MAX_MONEY + 1)
        reason = "unsafe minor amount"
    else:
        _quotes("2020-02-01", USD=80)
        reason = "no exchange rate for USD"
    with closing(db.connect()) as c:
        db.begin_write(c)
        check_openings(c, uid, {source, target})
        c.execute("UPDATE transactions SET account_id=? WHERE id=?", (target, tx))
        with pytest.raises(HTTPException, match=reason):
            check_openings(c, uid, {source, target})
    assert api.tx_by(tx).account_id == source


def test_reassignment_rolls_back_on_unsafe_opening(client: TestClient, api: Api, uid: int) -> None:
    source = api.account("From", AccountOptions(currency="USD"))
    target = api.account("To", AccountOptions(currency="USD", opening_balance=MAX_MONEY))
    tx = _movement(client, source, "USD", MAX_MONEY // 2)
    _quotes("2020-01-01", USD=2)
    _quotes("2021-01-01", USD=1)
    with closing(db.connect()) as c:
        c.execute("UPDATE transactions SET base_amount=12 WHERE id=?", (tx,))
        c.execute("UPDATE users SET default_account_id=? WHERE id=?", (source, uid))
        c.commit()
    before = api.snapshot()
    with pytest.raises(HTTPException, match="unsafe minor amount"):
        remove_account(source, uid, target, valued=True)
    assert api.snapshot() == before
    assert user_by_id(uid).default_account_id == source
    with closing(db.connect()) as c:
        (row,) = c.execute("SELECT base_amount, hash FROM transactions WHERE id=?", (tx,))
        assert row["base_amount"] == 12
        assert row["hash"] == tx_hash(source, "2020-01-01", MAX_MONEY // 2, "")


@pytest.mark.parametrize("missing", ["USD", "TRY"])
def test_reassignment_checks_both_native_and_reporting_then_reprices_moved_rows(
    client: TestClient, api: Api, uid: int, missing: str
) -> None:
    source = api.account("From", AccountOptions(currency="USD"))
    target = api.account("To", AccountOptions(currency="USD"))
    tx = _movement(client, source, "TRY")
    unrelated = _movement(client, target, "EUR")
    quotes = {"USD": 90, "TRY": 3}
    _quotes("2020-01-01", **{k: v for k, v in quotes.items() if k != missing})
    with pytest.raises(HTTPException, match=f"no exchange rate for {missing}"):
        remove_account(source, uid, target, valued=True)
    assert api.tx_by(tx).account_id == source
    _quotes("2020-01-01", **quotes)
    remove_account(source, uid, target, valued=True)
    assert source not in {a.id for a in api.snapshot().accounts}
    with closing(db.connect()) as c:
        (row,) = c.execute("SELECT * FROM transactions WHERE id=?", (tx,))
        assert (row["account_id"], row["amount"], row["currency"]) == (target, -125, "TRY")
        assert (row["base_amount"], row["actual_account_amount"]) == (-375, None)
        assert row["hash"] == tx_hash(target, "2020-01-01", -125, "")
        (untouched,) = c.execute("SELECT base_amount FROM transactions WHERE id=?", (unrelated,))
        assert untouched[0] is None


@pytest.mark.parametrize("sign", [-1, 1])
def test_reconcile_rejects_unsafe_target_even_when_delta_is_one_minor_unit(
    client: TestClient, api: Api, uid: int, sign: int
) -> None:
    opening = sign * MAX_MONEY
    account = api.account("Boundary", AccountOptions(opening_balance=opening))
    with pytest.raises(HTTPException) as error:
        reconcile(account, uid, opening + sign, valued=True)
    assert error.value.status_code == 422
    assert client.get(f"/api/accounts/{account}/reconciles").json() == []
    assert api.snapshot().transactions == []
    assert reconcile(account, uid, opening, valued=True) == {"delta": 0}


def test_reconcile_prices_adjustment_and_keeps_receipts(
    client: TestClient, api: Api, uid: int
) -> None:
    account = api.account("Checking", AccountOptions(currency="USD", opening_balance=500))
    url = f"/api/accounts/{account}/reconciles"
    with pytest.raises(HTTPException, match="no exchange rate for USD"):
        reconcile(account, uid, 400, valued=True)
    assert client.get(url).json() == []
    assert api.snapshot().transactions == []
    update_account(account, AccountPatch(name="Renamed", currency="USD"), uid, valued=True)
    assert api.acct(account).name == "Renamed"
    with pytest.raises(HTTPException, match="no exchange rate for USD"):
        update_account(account, AccountPatch(openingDate="2020-01-01"), uid, valued=True)
    assert api.acct(account).opening_date is None
    _quotes("2020-01-01", USD=90)
    assert reconcile(account, uid, 400, valued=True) == {"delta": -100}
    assert reconcile(account, uid, 400, valued=True) == {"delta": 0}
    exact, adjustment = client.get(url).json()
    assert exact["delta"] == 0
    assert exact["adjustmentTxId"] is None
    assert (adjustment["computedBalance"], adjustment["actualBalance"]) == (500, 400)
    with ledger_read(user_by_id(uid), server_ready=True, compatible_client=True) as read:
        assert read is not None
        (row,) = read.snapshot().transactions
        assert row.id == adjustment["adjustmentTxId"]
        assert (row.currency, row.amount, row.base_amount) == ("USD", -100, -9000)
        assert row.actual_account_amount is None
    before = api.acct(account)
    with pytest.raises(HTTPException, match="account currency cannot be changed") as error:
        update_account(account, AccountPatch(name="Invalid", currency="RUB"), uid, valued=True)
    assert error.value.status_code == 409
    assert api.acct(account) == before
    assert client.get(url).json() == [exact, adjustment]


@pytest.mark.parametrize("actual", [400, 500])
def test_reconcile_rolls_back_even_after_priced_adjustment_if_opening_is_unpriced(
    client: TestClient, api: Api, uid: int, actual: int
) -> None:
    account = api.account("Checking", AccountOptions(currency="USD", opening_balance=500))
    update_account(account, AccountPatch(openingDate="2019-01-01"), uid)
    _quotes("2020-01-01", USD=90)
    with pytest.raises(HTTPException, match="no exchange rate for USD"):
        reconcile(account, uid, actual, valued=True)
    assert client.get(f"/api/accounts/{account}/reconciles").json() == []
    assert api.snapshot().transactions == []


@pytest.mark.parametrize(
    ("code", "posting", "move_error"),
    [
        ("USD", None, "no exchange rate for USD"),
        ("", None, "missing or unconfirmed currency"),
        ("RUB", 0, "explicit bank posting"),
        ("USD", -100, "explicit bank posting"),
    ],
)
def test_unsafe_history_blocks_reconciliation_and_reassignment(
    api: Api, uid: int, code: str, posting: int | None, move_error: str
) -> None:
    source, target = api.account("From"), api.default_account()
    tx = _movement(api.client, source, code)
    with closing(db.connect()) as c:
        c.execute("UPDATE transactions SET actual_account_amount=? WHERE id=?", (posting, tx))
        c.commit()
    with pytest.raises(HTTPException, match="requires native account movements") as error:
        reconcile(source, uid, 25, valued=True)
    assert error.value.status_code == 409
    assert api.client.get(f"/api/accounts/{source}/reconciles").json() == []
    with pytest.raises(HTTPException, match=move_error) as error:
        remove_account(source, uid, target, valued=True)
    assert error.value.status_code == (400 if posting is None else 409)
    assert [(t.id, t.account_id) for t in api.snapshot().transactions] == [(tx, source)]


def test_public_account_writes_ignore_valuation_switch(client: TestClient, api: Api) -> None:
    response = client.post(
        "/api/accounts?valued=true",
        json={"name": "From", "currency": "USD", "openingBalance": 500},
    )
    assert response.status_code == 200
    source = response.json()["id"]
    url = f"/api/accounts/{source}"
    assert client.patch(f"{url}?valued=true", json={"openingBalance": 400}).status_code == 200
    receipt = client.post(f"{url}/reconcile?valued=true", json={"actualBalance": 300})
    assert receipt.json() == {"delta": -100}
    target = api.account("To", AccountOptions(currency="USD"))
    with closing(db.connect()) as c:
        c.execute("UPDATE transactions SET base_amount=7 WHERE account_id=?", (source,))
        c.commit()
    assert client.delete(f"{url}?valued=true&reassignTo={target}").status_code == 200
    with closing(db.connect()) as c:
        (row,) = c.execute("SELECT account_id, currency, base_amount FROM transactions")
        assert (row["account_id"], row["currency"], row["base_amount"]) == (target, "", None)


def test_conversion_overflow_aborts_the_account_write(api: Api, uid: int) -> None:
    _quotes("2020-01-01", USD=2**63 - 1)
    body = AccountBody(name="Overflow", currency="USD", openingBalance=2, openingDate="2020-01-01")
    with pytest.raises(HTTPException, match="conversion overflow"):
        insert_account(body, uid, valued=True)
    assert "Overflow" not in {a.name for a in api.snapshot().accounts}
