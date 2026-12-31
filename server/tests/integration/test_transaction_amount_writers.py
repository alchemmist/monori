# Copyright (c) 2026
import sqlite3
from contextlib import closing
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from monori.server.app.deps import conn
from monori.server.app.importer import tx_hash
from monori.server.tests.conftest import AccountOptions, Api, TransactionOptions

pytestmark = pytest.mark.integration

DAY = "2026-01-03"


type StoredTransaction = dict[str, int | str | UUID | None]


def _stored(tx_id: int) -> StoredTransaction:
    with closing(conn()) as db:
        row = db.execute("SELECT * FROM transactions WHERE id=?", (tx_id,)).fetchone()
        assert row is not None
        stored: StoredTransaction = {}
        for column, value in zip(row.keys(), row, strict=True):
            assert isinstance(value, int | str | UUID | None)
            stored[column] = value
        return stored


def _seed_import(
    tx_id: int, base: int, currency: str = "", actual: int | None = None
) -> StoredTransaction:
    with closing(conn()) as db:
        db.execute(
            "UPDATE transactions SET source='import', import_account_id=account_id,"
            " import_hash=hash, currency=?, base_amount=?, actual_account_amount=? WHERE id=?",
            (currency, base, actual, tx_id),
        )
        db.commit()
    return _stored(tx_id)


@pytest.mark.parametrize("field", ["amount", "date", "accountId"])
def test_patch_invalidates_only_reporting_amount(api: Api, client: TestClient, field: str) -> None:
    source = api.default_account()
    tx = api.tx(DAY, -100, TransactionOptions(account_id=source, description="Shop"))
    before = _seed_import(tx, -9200, "USD", actual=-9300)
    amount = -200 if field == "amount" else -100
    date = "2026-01-04" if field == "date" else DAY
    target = api.account("Vault") if field == "accountId" else source
    changes = {"amount": amount, "date": date, "accountId": target}
    response = client.patch(f"/api/transactions/{tx}", json={field: changes[field]})
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert _stored(tx) == {
        **before,
        "amount": amount,
        "date": date,
        "account_id": target,
        "base_amount": None,
        "hash": tx_hash(target, date, amount, "Shop"),
    }


def test_patch_preserves_zero_on_metadata_or_rejection(api: Api, client: TestClient) -> None:
    account = api.default_account()
    tx = api.tx(DAY, -1)
    url = f"/api/transactions/{tx}"
    before = _seed_import(tx, 0, "USD", actual=0)
    assert client.patch(url, json={"accountId": -1, "amount": -5}).status_code == 400
    assert client.patch(url, json={"actualAccountAmount": 1}).status_code == 422
    assert _stored(tx) == before
    body = {
        "accountId": account,
        "amount": -1,
        "date": DAY,
        "description": "Edited",
        "comment": "x",
    }
    assert client.patch(url, json=body).status_code == 200
    assert _stored(tx) == {
        **before,
        "description": "Edited",
        "comment": "x",
        "hash": tx_hash(account, DAY, -1, "Edited"),
    }


@pytest.mark.parametrize("from_currency", ["RUB", "USD"])
def test_move_blank_currency_preserves_import_identity(
    api: Api, client: TestClient, from_currency: str
) -> None:
    rub = api.default_account()
    usd = api.account("Dollar", AccountOptions(currency="USD"))
    source, target = (rub, usd) if from_currency == "RUB" else (usd, rub)
    tx = api.tx(DAY, 100, TransactionOptions(account_id=source))
    before = _seed_import(tx, 100)
    response = client.patch(f"/api/transactions/{tx}", json={"accountId": target})
    assert response.status_code == 200
    assert _stored(tx) == {
        **before,
        "account_id": target,
        "hash": tx_hash(target, DAY, 100, ""),
        "base_amount": None,
    }


def test_income_edit_preserves_the_bank_credit(api: Api, client: TestClient) -> None:
    account = api.account("Dollar", AccountOptions(currency="USD"))
    tx = api.tx(DAY, 300_000, TransactionOptions(account_id=account))
    before = _seed_import(tx, 900_000, "TRY", actual=10_200)
    date = "2026-01-04"
    assert client.patch(f"/api/transactions/{tx}", json={"date": date}).status_code == 200
    assert _stored(tx) == {
        **before,
        "date": date,
        "base_amount": None,
        "hash": tx_hash(account, date, 300_000, ""),
    }


def test_whole_refund_preserves_independent_bank_postings(api: Api, client: TestClient) -> None:
    account = api.account("Dollar", AccountOptions(currency="USD"))
    options = TransactionOptions(account_id=account)
    purchase = api.tx(DAY, -300_000, options)
    credit = api.tx(DAY, 300_000, options)
    debit = _seed_import(purchase, -900_000, "TRY", actual=-10_000)
    refund = _seed_import(credit, 900_000, "TRY", actual=9700)
    url = f"/api/transactions/{credit}/refund"
    assert client.put(url, json={"originalId": purchase}).status_code == 200
    edit = client.patch(f"/api/transactions/{purchase}", json={"amount": -299_999})
    assert edit.status_code == 400
    assert _stored(purchase) == debit
    assert _stored(credit) == refund
    assert api.tx_by(credit).refund_of_id == purchase
    assert client.delete(url).status_code == 200
    assert _stored(purchase) == debit
    assert _stored(credit) == refund


@pytest.mark.parametrize("remaining", [(600,), (100, 500)])
def test_partial_refund_invalidates_remainder_without_rehashing(
    api: Api, client: TestClient, remaining: tuple[int, ...]
) -> None:
    account = api.default_account()
    salary = api.category("Salary", api.group("Income", "income"))
    purchase = api.tx(DAY, -400)
    too_small = api.tx(DAY, -399)
    credit = api.tx(DAY, 1000, TransactionOptions(description="Shop"))
    before = _seed_import(credit, 90000, "USD", actual=91_000)
    url = f"/api/transactions/{credit}"
    parts = [{"categoryId": salary, "amount": n, "comment": str(n)} for n in (400, *remaining)]
    saved = client.put(f"{url}/splits", json={"parts": parts}).json()["splits"]
    assert _stored(credit) == before
    body = {"sourceUid": saved[0]["uid"], "sourceAmount": 400}
    snapshot = api.snapshot()
    failed = client.put(f"{url}/refund", json={**body, "originalId": too_small})
    assert failed.status_code == 400
    assert api.snapshot().transactions == snapshot.transactions
    assert _stored(credit) == before

    assert client.put(f"{url}/refund", json={**body, "originalId": purchase}).status_code == 200
    assert _stored(credit) == {
        **before,
        "amount": 600,
        "base_amount": None,
        "category_id": salary if len(remaining) == 1 else None,
        "comment": "600" if len(remaining) == 1 else "",
    }
    (child_id,) = api.tx_by(purchase).refund_ids
    child = _stored(child_id)
    assert child["amount"] == 400
    assert child["currency"] == "USD"
    assert child["source"] == "manual"
    assert child["hash"] == tx_hash(account, DAY, 400, "Shop")
    assert child["import_account_id"] is child["import_hash"] is None
    assert child["base_amount"] is child["actual_account_amount"] is None


def test_reassignment_invalidates_only_moved_rows(api: Api, client: TestClient) -> None:
    source = api.account("Old")
    target = api.default_account()
    moved = api.tx(DAY, -100, TransactionOptions(account_id=source))
    other = api.tx(DAY, 100, TransactionOptions(account_id=source))
    before = _seed_import(moved, -9000, "USD", actual=-9100)
    _seed_import(other, 100)
    assert client.patch(f"/api/transactions/{other}", json={"accountId": target}).status_code == 200
    with closing(conn()) as db:
        db.execute("UPDATE transactions SET base_amount=100 WHERE id=?", (other,))
        db.execute("CREATE TABLE block_delete (account_id INTEGER REFERENCES accounts(id))")
        db.execute("INSERT INTO block_delete VALUES (?)", (source,))
        db.commit()
    already_moved = _stored(other)
    url = f"/api/accounts/{source}?reassignTo={target}"
    with pytest.raises(sqlite3.IntegrityError):
        client.delete(url)
    assert _stored(moved) == before
    assert _stored(other) == already_moved
    with closing(conn()) as db:
        db.execute("DROP TABLE block_delete")
        db.commit()
    assert client.delete(url).status_code == 200
    assert _stored(moved) == {
        **before,
        "account_id": target,
        "import_account_id": None,
        "base_amount": None,
        "hash": tx_hash(target, DAY, -100, ""),
    }
    assert _stored(other) == {**already_moved, "import_account_id": None}


def test_transfer_review_invalidates_only_corrected_leg(api: Api, client: TestClient) -> None:
    source = api.default_account()
    target = api.account("Vault")
    existing = api.transfer(source, target, 50)
    out = api.tx(DAY, -100)
    incoming = api.tx(DAY, 100)
    unchanged = _seed_import(out, -100)
    moved = _seed_import(incoming, 100)
    body = {
        "outTxId": out,
        "inTxId": incoming,
        "toAccountId": target,
        "originalAccounts": [source, source],
        "accountNames": [api.acct(source).name, "Vault"],
    }
    with patch("monori.server.app.transfer_service.uuid") as ids:
        ids.uuid4.return_value.hex = existing
        assert client.post("/api/transfers/link", json=body).status_code == 400
    assert _stored(out) == unchanged
    assert _stored(incoming) == moved

    linked = client.post("/api/transfers/link", json=body)
    assert linked.status_code == 200
    transfer_id = linked.json()["transfer_id"]
    corrected = {
        **moved,
        "account_id": target,
        "hash": tx_hash(target, DAY, 100, ""),
        "base_amount": None,
    }
    assert _stored(out) == {**unchanged, "transfer_id": transfer_id}
    assert _stored(incoming) == {**corrected, "transfer_id": transfer_id}
    assert client.delete(f"/api/transfers/{transfer_id}").status_code == 200
    assert _stored(out) == unchanged
    assert _stored(incoming) == corrected
