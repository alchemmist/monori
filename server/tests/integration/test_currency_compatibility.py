# Copyright (c) 2026
from collections.abc import Iterable
from contextlib import closing

import monori_mfk
import pytest
from fastapi.testclient import TestClient
from pydantic import TypeAdapter

from monori.server.app import db, deps
from monori.server.app.db_types import DatabaseCursor, DatabaseRow
from monori.server.app.ledger_models import TransactionResponse
from monori.server.app.routers import transaction_pages
from monori.server.tests.conftest import AccountOptions, Api, login_as

pytestmark = pytest.mark.integration


def test_currency_storage_does_not_extend_user_responses(
    anon: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    email = "admin@example.com"
    monkeypatch.setenv("MONORI_ADMIN_EMAILS", email)
    user_keys = {"id", "email", "createdAt", "isAdmin", "lastLogin", "defaultAccountId"}
    registered = anon.post("/api/auth/register", json={"email": email, "password": "hunter2pw"})
    assert registered.json().keys() == user_keys
    uid = registered.json()["id"]
    anon.headers.update(login_as(anon, email))
    with closing(db.connect()) as c:
        c.execute("UPDATE users SET base_currency='EUR' WHERE id=?", (uid,))
        c.commit()

    user = anon.get("/api/auth/me").json()
    assert user.keys() == user_keys
    assert anon.get(f"/api/admin/users/{uid}").json()["user"] == user
    assert anon.patch("/api/auth/me", json={"defaultAccountId": None}).json() == user
    assert anon.patch("/api/auth/me", json={"baseCurrency": "USD"}).status_code == 422


def test_legacy_ledger_ignores_staged_amounts(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    account = api.account("Card", AccountOptions(currency="USD", opening_balance=500))
    purchase = {"accountId": account, "date": "2026-01-01", "amount": -300000, "currency": "TRY"}
    refund = {**purchase, "date": "2026-01-02", "amount": 300000}
    debit = client.post("/api/transactions", json=purchase).json()["id"]
    credit = client.post("/api/transactions", json=refund).json()["id"]
    full = client.get("/api/snapshot").json()
    light = "/api/snapshot?light=1&limit=1"
    snapshot_media = {"Accept": "application/vnd.monori.snapshot"}
    frame = client.get(light, headers=snapshot_media).content
    assert frame.startswith(b"MFKS")
    with closing(db.connect()) as c:
        c.execute(
            "INSERT INTO exchange_rates(day, code, numerator, denominator)"
            " VALUES ('2026-01-01', 'TRY', 3, 1)"
        )
        c.execute(
            "UPDATE transactions SET base_amount=-900000, actual_account_amount=-10000 WHERE id=?",
            (debit,),
        )
        c.execute(
            "UPDATE transactions SET base_amount=870000, actual_account_amount=9700 WHERE id=?",
            (credit,),
        )
        c.commit()

    serialize = deps.serialize_transactions

    def legacy_rows(cur: DatabaseCursor, rows: Iterable[DatabaseRow]) -> list[TransactionResponse]:
        records = list(rows)
        for row in records:
            assert {"base_amount", "actual_account_amount"}.isdisjoint(row.keys())
        return serialize(cur, records)

    monkeypatch.setattr(deps, "serialize_transactions", legacy_rows)
    monkeypatch.setattr(transaction_pages, "serialize_transactions", legacy_rows)
    monkeypatch.setattr(transaction_pages, "_PAGE_TAGS", {})
    assert client.get("/api/snapshot").json() == full
    assert client.get("/api/accounts").json() == full["accounts"]
    assert all("openingBaseAmount" not in row for row in full["accounts"])
    assert {"rates", "baseCurrency"}.isdisjoint(full)
    rows = full["transactions"]
    assert [(row["id"], row["amount"], row["currency"]) for row in rows] == [
        (debit, -300000, "TRY"),
        (credit, 300000, "TRY"),
    ]
    assert client.get(light).json() == {**full, "transactions": rows[-1:]}
    assert client.get(light, headers=snapshot_media).content == frame
    for offset, row in enumerate(reversed(rows)):
        assert {"baseAmount", "accountAmount", "actualAccountAmount"}.isdisjoint(row)
        url = f"/api/transactions?limit=1&offset={offset}"
        assert client.get(url).json() == {"total": 2, "rows": [row]}
        binary = client.get(url, headers={"Accept": "application/vnd.monori.ledger"})
        expected = TypeAdapter(TransactionResponse).validate_python(row)
        assert binary.content == monori_mfk.ledger_page(2, [expected])


def test_legacy_transactions_reject_valuation_inputs(api: Api, client: TestClient) -> None:
    purchase = {"accountId": api.default_account(), "date": "2026-01-01", "amount": -300000}
    debit = client.post("/api/transactions", json=purchase).json()["id"]
    assert "currency" not in client.get("/api/transactions").json()["rows"][0]
    for field in ("actualAccountAmount", "accountAmount", "baseAmount"):
        assert client.post("/api/transactions", json={**purchase, field: -10000}).status_code == 422
        assert client.patch(f"/api/transactions/{debit}", json={field: -10000}).status_code == 422
