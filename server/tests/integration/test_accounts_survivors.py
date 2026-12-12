# Copyright (c) 2026
"""
Integration tests pinning the account list, reorder and reconcile contracts.

The reconcile receipt is the only place the user sees the adjustment the app
posted on their behalf, so every field of it - the balance they typed, the
balance the ledger computed, the delta, and the adjustment transaction that
delta created - has to come back through the API and stay in step with the
snapshot. Reorder is pinned from both sides: it rewrites ``sort`` for exactly the
accounts listed, and refuses a list that is not a permutation of the user's
accounts with the text the client surfaces.
"""

import pytest
from fastapi.testclient import TestClient

import monori.server.app.db as dbmod
from monori.server.tests.conftest import AccountOptions, Api, TransactionOptions

pytestmark = pytest.mark.integration


def _stored_sort() -> dict[int, int]:
    connection = dbmod.connect()
    try:
        return {row[0]: row[1] for row in connection.execute("SELECT id, sort FROM accounts")}
    finally:
        connection.close()


def test_reorder_rewrites_sort_for_exactly_the_listed_accounts(
    api: Api, client: TestClient
) -> None:
    default = api.default_account()
    first = api.account("First")
    second = api.account("Second")

    assert (
        client.post("/api/accounts/reorder", json={"ids": [second, first, default]}).status_code
        == 200
    )

    sort = _stored_sort()
    assert sort[second] < sort[first] < sort[default]
    assert [account.id for account in api.snapshot().accounts] == [second, first, default]


def test_reorder_detail_demands_every_account_exactly_once(api: Api, client: TestClient) -> None:
    default = api.default_account()
    first = api.account("First")
    second = api.account("Second")

    partial = client.post("/api/accounts/reorder", json={"ids": [first, second]})
    assert (partial.status_code, partial.json()["detail"]) == (
        400,
        "ids must list every existing account exactly once",
    )

    wrong = client.post("/api/accounts/reorder", json={"ids": [first, second, default, 999]})
    assert (wrong.status_code, wrong.json()["detail"]) == (
        400,
        "ids must list every existing account exactly once",
    )

    assert (
        client.post("/api/accounts/reorder", json={"ids": [second, default, first]}).status_code
        == 200
    )
    sort = _stored_sort()
    assert sort[second] < sort[default] < sort[first]


def test_reconcile_receipt_reports_ledger_delta_and_adjustment(
    api: Api, client: TestClient
) -> None:
    account = api.account("Vault", AccountOptions(opening_balance=10000))
    category = api.category("Groceries", api.group("Food"))
    api.tx(
        "2026-03-01T10:00:00",
        -2500,
        TransactionOptions(account_id=account, category_id=category),
    )

    first = client.post(f"/api/accounts/{account}/reconcile", json={"actualBalance": 9000})
    assert first.status_code == 200
    assert first.json() == {"delta": 1500}

    receipts = client.get(f"/api/accounts/{account}/reconciles").json()
    assert len(receipts) == 1
    receipt = receipts[0]
    assert receipt["actualBalance"] == 9000
    assert receipt["computedBalance"] == 7500
    assert receipt["delta"] == 1500
    assert isinstance(receipt["id"], int)
    assert isinstance(receipt["createdAt"], str)

    adjustment = next(
        transaction
        for transaction in api.snapshot().transactions
        if transaction.account_id == account and transaction.source == "adjustment"
    )
    assert receipt["adjustmentTxId"] == adjustment.id
    assert adjustment.amount == 1500
    assert adjustment.description == "Reconcile adjustment"

    again = client.post(f"/api/accounts/{account}/reconcile", json={"actualBalance": 9000})
    assert again.json() == {"delta": 0}

    history = client.get(f"/api/accounts/{account}/reconciles").json()
    assert [entry["delta"] for entry in history] == [0, 1500]
    assert history[1]["adjustmentTxId"] == adjustment.id
    assert history[0]["adjustmentTxId"] is None
    assert history[0]["computedBalance"] == 9000


def test_reconcile_history_is_scoped_to_the_account(api: Api, client: TestClient) -> None:
    first = api.account("First")
    second = api.account("Second")
    assert (
        client.post(f"/api/accounts/{first}/reconcile", json={"actualBalance": 500}).status_code
        == 200
    )

    assert client.get(f"/api/accounts/{second}/reconciles").json() == []
    assert len(client.get(f"/api/accounts/{first}/reconciles").json()) == 1

    missing = client.get("/api/accounts/4242/reconciles")
    assert (missing.status_code, missing.json()["detail"]) == (404, "account not found")


def test_reconcile_rejects_a_body_without_an_actual_balance(api: Api, client: TestClient) -> None:
    account = api.default_account()
    bad = client.post(f"/api/accounts/{account}/reconcile", json={})
    assert bad.status_code == 422
    assert "actualBalance" in bad.text


def test_delete_detail_explains_the_last_account_rule(api: Api, client: TestClient) -> None:
    default = api.default_account()
    blocked = client.delete(f"/api/accounts/{default}")
    assert (blocked.status_code, blocked.json()["detail"]) == (
        400,
        "cannot delete the last account",
    )


def test_delete_detail_explains_the_reassign_requirement(api: Api, client: TestClient) -> None:
    account = api.account("Vault")
    api.tx("2026-03-01T10:00:00", -2500, TransactionOptions(account_id=account))

    refused = client.delete(f"/api/accounts/{account}")
    assert (refused.status_code, refused.json()["detail"]) == (
        400,
        "account has transactions; a reassign target is required",
    )

    self_target = client.delete(f"/api/accounts/{account}?reassignTo={account}")
    assert (self_target.status_code, self_target.json()["detail"]) == (
        400,
        "unknown reassign target",
    )

    missing = client.delete("/api/accounts/4242")
    assert (missing.status_code, missing.json()["detail"]) == (404, "account not found")


def test_create_detail_text_is_the_contract_the_client_shows(api: Api, client: TestClient) -> None:
    duplicate = api.account("Vault")
    name = "Vault"

    clash = client.post("/api/accounts", json={"name": name})
    assert (clash.status_code, clash.json()["detail"]) == (
        409,
        "account with this name already exists",
    )
    assert duplicate == api.acct(duplicate).id

    bad_color = client.post("/api/accounts", json={"name": "Nope", "color": "blue"})
    assert (bad_color.status_code, bad_color.json()["detail"]) == (
        400,
        "color must be a #rrggbb hex string",
    )

    bad_tail = client.post("/api/accounts", json={"name": "Nope", "cardTails": ["none"]})
    assert (bad_tail.status_code, bad_tail.json()["detail"]) == (
        400,
        "card tail must be 1-8 digits",
    )

    big_image = client.post(
        "/api/accounts",
        json={"name": "Nope", "iconImage": "data:image/png;base64," + "A" * 300_001},
    )
    assert (big_image.status_code, big_image.json()["detail"]) == (
        400,
        "icon image must be a data URL image under the size limit",
    )

    foreign = client.post("/api/accounts", json={"name": "Nope", "connectionId": 999})
    assert (foreign.status_code, foreign.json()["detail"]) == (400, "unknown connection")


def test_patch_detail_text_matches_the_create_detail_text(api: Api, client: TestClient) -> None:
    """
    Renaming an account onto its own name is allowed; only another account's.

    name is a clash.
    """
    keep = api.account("Keep")
    account = api.account("Editable")

    clash = client.patch(f"/api/accounts/{account}", json={"name": "Keep"})
    assert (clash.status_code, clash.json()["detail"]) == (
        409,
        "account with this name already exists",
    )
    assert client.patch(f"/api/accounts/{account}", json={"name": "Editable"}).status_code == 200
    assert api.acct(account).name == "Editable"
    assert api.acct(keep).name == "Keep"

    bad_color = client.patch(f"/api/accounts/{account}", json={"color": "blue"})
    assert (bad_color.status_code, bad_color.json()["detail"]) == (
        400,
        "color must be a #rrggbb hex string",
    )

    bad_image = client.patch(
        f"/api/accounts/{account}", json={"iconImage": "data:text/plain;base64,AAAA"}
    )
    assert bad_image.json()["detail"] == (
        "icon image must be a data URL image under the size limit"
    )

    bad_tail = client.patch(f"/api/accounts/{account}", json={"cardTails": ["123456789"]})
    assert bad_tail.json()["detail"] == "card tail must be 1-8 digits"

    missing = client.patch("/api/accounts/4242", json={"name": "Ghost"})
    assert (missing.status_code, missing.json()["detail"]) == (404, "account not found")


def test_account_list_reads_back_every_column_a_create_can_set(
    api: Api, client: TestClient
) -> None:
    image = "data:image/png;base64,QUJD"
    created = client.post(
        "/api/accounts",
        json={
            "name": "Broker",
            "type": "other",
            "icon": "chart",
            "color": "#2f6feb",
            "iconImage": image,
            "currency": "EUR",
            "openingBalance": -12345,
            "openingDate": "2026-02-01",
            "bankRef": "broker-ref",
            "cardTails": ["*8181"],
        },
    )
    assert created.status_code == 200, created.text
    account = next(item for item in api.snapshot().accounts if item.id == created.json()["id"])
    assert account.icon == "chart"
    assert account.color == "#2f6feb"
    assert account.icon_image == image
    assert account.currency == "EUR"
    assert account.opening_balance == -12345
    assert account.opening_date == "2026-02-01"
    assert account.bank_ref == "broker-ref"
    assert account.card_tails == ["8181"]
    assert account.archived is False
