# Copyright (c) 2026
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from monori.server.app.db import connect
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.routers import transfers
from monori.server.app.transfer_service import LinkError, LinkRequest
from monori.server.tests.conftest import AccountOptions, Api, TransactionOptions, login_as

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("amount", [15000000, -15000000])
@pytest.mark.parametrize("tracking", [False, True])
def test_convert_preserves_original_and_creates_only_missing_leg(
    api: Api,
    client: TestClient,
    amount: int,
    *,
    tracking: bool,
) -> None:
    account = api.default_account()
    other = api.account("Other bank", AccountOptions(off_budget=tracking))
    category = api.category("Original", api.group("Group", "income" if amount > 0 else "expense"))
    original_id = api.tx(
        "2026-03-10T09:12:34",
        amount,
        TransactionOptions(
            account_id=account,
            category_id=category,
            description="Bank transfer",
            comment="Savings",
            bank_category="Bank category",
            mcc="1234",
        ),
    )
    before = api.tx_by(original_id)
    c = connect()
    try:
        original_hash = c.execute(
            "SELECT hash FROM transactions WHERE id=?", (original_id,)
        ).fetchone()
    finally:
        c.close()
    response = client.post(
        f"/api/transfers/from-transaction/{original_id}", json={"accountId": other}
    )
    assert response.status_code == 200, response.text
    transfer_id = response.json()["transfer_id"]
    snapshot = api.snapshot()
    assert len(snapshot.transactions) == 2
    original = api.tx_by(original_id)
    assert original == replace(before, transfer_id=transfer_id, category_id=None)
    paired = next(t for t in snapshot.transactions if t.id != original_id)
    assert (paired.amount, paired.account_id, paired.date) == (-amount, other, before.date)
    assert (paired.source, paired.description, paired.comment) == (
        "transfer",
        "Transfer",
        "Savings",
    )
    assert paired.category_id is None
    assert paired.transfer_id == transfer_id
    entity = snapshot.transfers[0]
    assert (entity.out_tx_id, entity.in_tx_id) == (
        (paired.id, original_id) if amount > 0 else (original_id, paired.id)
    )
    assert entity.note == "Savings"
    c = connect()
    try:
        assert (
            c.execute("SELECT hash FROM transactions WHERE id=?", (original_id,)).fetchone()
            == original_hash
        )
    finally:
        c.close()
    assert (
        client.post(
            f"/api/transfers/from-transaction/{original_id}", json={"accountId": other}
        ).status_code
        == 400
    )
    assert api.snapshot() == snapshot
    assert client.delete(f"/api/transfers/{transfer_id}").status_code == 200
    assert api.tx_by(original_id).category_id == category


@pytest.mark.parametrize(
    "invalid",
    ["missing", "same", "unknown-account", "zero", "adjustment", "split", "refund", "purchase"],
)
def test_convert_rejects_invalid_state_without_writes(
    api: Api, client: TestClient, invalid: str
) -> None:
    account = api.default_account()
    other = api.account("Other")
    tx_id = api.tx(
        "2026-03-10T09:00:00",
        0 if invalid == "zero" else 100,
        TransactionOptions(account_id=account),
    )
    if invalid == "missing":
        tx_id = 99999
    if invalid == "same":
        other = account
    if invalid == "unknown-account":
        other = 99999
    if invalid == "adjustment":
        c = connect()
        try:
            c.execute("UPDATE transactions SET source='adjustment' WHERE id=?", (tx_id,))
            c.commit()
        finally:
            c.close()
    if invalid == "split":
        category = api.category("Part", api.group("Income", "income"))
        response = client.put(
            f"/api/transactions/{tx_id}/splits",
            json={
                "parts": [
                    {"categoryId": category, "amount": 40},
                    {"categoryId": category, "amount": 60},
                ]
            },
        )
        assert response.status_code == 200, response.text
    if invalid in {"refund", "purchase"}:
        purchase = api.tx("2026-03-09T09:00:00", -100)
        response = client.put(f"/api/transactions/{tx_id}/refund", json={"originalId": purchase})
        assert response.status_code == 200, response.text
        if invalid == "purchase":
            tx_id = purchase
    before = api.snapshot()
    response = client.post(f"/api/transfers/from-transaction/{tx_id}", json={"accountId": other})
    assert response.status_code == (404 if invalid == "missing" else 400), response.text
    assert api.snapshot() == before


def test_convert_enforces_ownership(api: Api, client: TestClient) -> None:
    original = api.tx("2026-03-10T09:00:00", 100)
    other = api.account("Other")
    headers = login_as(client, "another@example.com")
    assert (
        client.post(
            f"/api/transfers/from-transaction/{original}",
            json={"accountId": other},
            headers=headers,
        ).status_code
        == 404
    )
    foreign = client.post("/api/accounts", json={"name": "Foreign"}, headers=headers).json()["id"]
    before = api.snapshot()
    assert (
        client.post(
            f"/api/transfers/from-transaction/{original}", json={"accountId": foreign}
        ).status_code
        == 400
    )
    assert api.snapshot() == before


def test_convert_rolls_back_insert_when_linking_fails(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = api.tx("2026-03-10T09:00:00", 100)
    other = api.account("Other")
    before = api.snapshot()

    link_original = transfers.link_pair

    def fail(c: DatabaseConnection, uid: int, request: LinkRequest) -> str:
        link_original(c, uid, request)
        msg = "injected failure"
        raise LinkError(msg)

    monkeypatch.setattr(transfers, "link_pair", fail)
    response = client.post(f"/api/transfers/from-transaction/{original}", json={"accountId": other})
    assert response.status_code == 400
    assert response.json()["detail"] == "injected failure"
    assert api.snapshot() == before


def test_converted_import_is_not_inserted_again(api: Api, client: TestClient) -> None:
    account = api.default_account()
    other = api.account("Other bank")
    statement = (
        "05.01.2026 10:00:00\t05.01.2026\t*1\tOK\t150000,00\tRUB\t150000,00\tRUB\t\t"
        "Transfer\t\tTransfer to myself\t0\t0\t150000,00\n"
    )
    preview = client.post("/api/import/preview", json={"text": statement, "accountId": account})
    payload = {"accountId": account, "rows": preview.json()["rows"]}
    response = client.post("/api/import/commit", json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["inserted"] == 1
    original = api.snapshot().transactions[0]
    assert original.source == "import"
    response = client.post(
        f"/api/transfers/from-transaction/{original.id}",
        json={"accountId": other},
    )
    assert response.status_code == 200, response.text
    before = api.snapshot()
    preview = client.post("/api/import/preview", json={"text": statement, "accountId": account})
    assert preview.json()["rows"][0]["duplicate"] is True
    response = client.post("/api/import/commit", json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["inserted"] == 0
    assert response.json()["skipped"] == 1
    assert api.snapshot() == before


@pytest.mark.parametrize("amount", [100, -100])
def test_linked_leg_rejects_late_amount_edits(api: Api, client: TestClient, amount: int) -> None:
    original_id = api.tx("2026-03-10T09:00:00", amount)
    other = api.account("Other bank")
    response = client.post(
        f"/api/transfers/from-transaction/{original_id}",
        json={"accountId": other},
    )
    assert response.status_code == 200, response.text
    before = api.snapshot()
    for leg in before.transactions:
        response = client.patch(f"/api/transactions/{leg.id}", json={"amount": leg.amount * 2})
        assert response.status_code == 400
        assert response.json()["detail"] == "split the transfer before changing its amount"
        assert api.snapshot() == before
    original = api.tx_by(original_id)
    response = client.patch(f"/api/transactions/{original_id}", json={"amount": original.amount})
    assert response.status_code == 200
    assert api.snapshot() == before


@pytest.mark.parametrize("amount", [100, -100])
def test_linked_legs_reject_account_and_category_edits_but_allow_comments(
    api: Api,
    client: TestClient,
    amount: int,
) -> None:
    original_id = api.tx("2026-03-10T09:00:00", amount)
    other = api.account("Other bank")
    income = api.category("Income", api.group("Income", "income"))
    expense = api.category("Expense", api.group("Expense", "expense"))
    response = client.post(
        f"/api/transfers/from-transaction/{original_id}",
        json={"accountId": other},
    )
    assert response.status_code == 200, response.text
    rows = api.snapshot().transactions
    for leg in rows:
        opposite = next(row for row in rows if row.id != leg.id)
        before = api.snapshot()
        for patch, detail in (
            ({"accountId": opposite.account_id}, "split the transfer before changing its account"),
            (
                {"categoryId": income if leg.amount > 0 else expense},
                "transfers must stay uncategorized",
            ),
        ):
            rejected = client.patch(f"/api/transactions/{leg.id}", json=patch)
            assert rejected.status_code == 400, rejected.text
            assert rejected.json()["detail"] == detail
            assert api.snapshot() == before
        accepted = client.patch(
            f"/api/transactions/{leg.id}",
            json={
                "accountId": leg.account_id,
                "amount": leg.amount,
                "categoryId": 0,
                "comment": "Updated",
            },
        )
        assert accepted.status_code == 200, accepted.text
        saved = api.tx_by(leg.id)
        assert (saved.account_id, saved.amount, saved.category_id, saved.transfer_id) == (
            leg.account_id,
            leg.amount,
            None,
            leg.transfer_id,
        )
        assert saved.comment == "Updated"


def test_conversion_rejects_an_account_archived_after_selection(
    api: Api, client: TestClient
) -> None:
    original_id = api.tx("2026-03-10T09:00:00", 100)
    selected = api.account("Selected bank")
    assert client.patch(f"/api/accounts/{selected}", json={"archived": True}).status_code == 200
    before = api.snapshot()
    response = client.post(
        f"/api/transfers/from-transaction/{original_id}",
        json={"accountId": selected},
    )
    assert response.status_code == 400, response.text
    assert api.snapshot() == before
