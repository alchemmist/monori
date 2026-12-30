# Copyright (c) 2026
import pytest
from fastapi.testclient import TestClient
from pydantic import TypeAdapter

import monori.server.app.db as dbmod
from monori.server.app.importer import tx_hash
from monori.server.app.routers.imports import ImportRowResponse
from monori.server.tests.conftest import AccountOptions, Api, TransactionOptions

pytestmark = pytest.mark.integration


def test_default_account_exists(api: Api) -> None:
    accounts = api.snapshot().accounts
    assert [account.name for account in accounts] == ["Cash"]
    assert accounts[0].type == "cash"
    assert accounts[0].currency == "RUB"


def test_create_account_applies_defaults(api: Api, client: TestClient) -> None:
    response = client.post("/api/accounts", json={"name": "Minimal"})

    assert response.status_code == 200
    account = api.acct(response.json()["id"])
    assert account.name == "Minimal"
    assert account.type == "other"
    assert account.icon == "wallet"
    assert account.color == "#5b6472"
    assert account.currency == "RUB"
    assert account.opening_balance == 0
    assert account.bank_ref == ""


@pytest.mark.parametrize("currency", ["USD", " legacy "])
def test_account_currency_is_fixed_at_creation(api: Api, client: TestClient, currency: str) -> None:
    created = client.post("/api/accounts", json={"name": "Vault", "currency": currency})
    assert created.status_code == 200
    account_id = created.json()["id"]
    url = f"/api/accounts/{account_id}"
    original = api.acct(account_id)
    assert original.currency == currency

    for replacement in ("EUR", "", currency.swapcase()):
        rejected = client.patch(url, json={"name": "Changed", "currency": replacement})
        assert rejected.status_code == 409
        assert rejected.json()["detail"] == "account currency cannot be changed"
        assert api.acct(account_id) == original

    for name, patch in [
        ("Same", {"currency": currency}),
        ("Omitted", {}),
        ("Null", {"currency": None}),
    ]:
        assert client.patch(url, json={"name": name, **patch}).status_code == 200
        saved = api.acct(account_id)
        assert (saved.name, saved.currency) == (name, currency)


def test_account_crud_and_uniqueness(api: Api, client: TestClient) -> None:
    cash = api.account(
        "Vault", AccountOptions(account_type="cash", icon="ruble", opening_balance=5000)
    )
    row = api.acct(cash)
    assert row.type == "cash"
    assert row.opening_balance == 5000
    assert row.icon == "ruble"

    client.patch(f"/api/accounts/{cash}", json={"icon": "sack"})
    assert api.acct(cash).icon == "sack"

    dup = client.post(
        "/api/accounts",
        json={
            "name": "Vault",
            "type": "cash",
            "icon": "wallet",
            "color": "#5b6472",
            "currency": "RUB",
            "openingBalance": 0,
            "bankRef": "",
        },
    )
    assert dup.status_code == 409

    bad_type = client.post("/api/accounts", json={"name": "Weird", "type": "crypto"})
    assert bad_type.status_code == 400

    client.patch(f"/api/accounts/{cash}", json={"name": "Wallet", "archived": True})
    row = api.acct(cash)
    assert row.name == "Wallet"
    assert row.archived is True


def test_account_color_and_custom_image(api: Api, client: TestClient) -> None:
    acc = api.account("Broker", AccountOptions(color="#2f6feb"))
    assert api.acct(acc).color == "#2f6feb"

    bad = client.patch(f"/api/accounts/{acc}", json={"color": "blue"})
    assert bad.status_code == 400
    assert bad.json()["detail"] == "color must be a #rrggbb hex string"

    img = "data:image/png;base64,iVBORw0KGgo="
    client.patch(f"/api/accounts/{acc}", json={"iconImage": img})
    assert api.acct(acc).icon_image == img

    client.patch(f"/api/accounts/{acc}", json={"iconImage": ""})
    assert api.acct(acc).icon_image is None

    too_big = client.patch(
        f"/api/accounts/{acc}",
        json={"iconImage": "data:image/png;base64," + "A" * 300001},
    )
    assert too_big.status_code == 400
    assert too_big.json()["detail"] == "icon image must be a data URL image under the size limit"

    not_image = client.patch(f"/api/accounts/{acc}", json={"iconImage": "data:text/plain,hi"})
    assert not_image.status_code == 400


def test_reorder_accounts(api: Api, client: TestClient) -> None:
    a = api.account("A")
    b = api.account("B")
    default = api.default_account()
    r = client.post("/api/accounts/reorder", json={"ids": [b, a, default]})
    assert r.status_code == 200
    order = [account.id for account in api.snapshot().accounts]
    assert order == [b, a, default]

    bad = client.post("/api/accounts/reorder", json={"ids": [b, a]})
    assert bad.status_code == 400


def test_delete_reassigns_transactions(api: Api, client: TestClient) -> None:
    default = api.default_account()
    cash = api.account("Vault")
    tx = api.tx("2026-03-01T10:00:00", -1000, TransactionOptions(account_id=cash))

    no_target = client.delete(f"/api/accounts/{cash}")
    assert no_target.status_code == 400

    for invalid in (cash, -1):
        assert client.delete(f"/api/accounts/{cash}?reassignTo={invalid}").status_code == 400
    ok = client.delete(f"/api/accounts/{cash}?reassignTo={default}")
    assert ok.status_code == 200
    assert api.tx_by(tx).account_id == default
    assert cash not in [account.id for account in api.snapshot().accounts]

    c = dbmod.connect()
    stored = c.execute("SELECT hash FROM transactions WHERE id=?", (tx,)).fetchone()[0]
    c.close()
    assert stored == tx_hash(default, "2026-03-01T10:00:00", -1000, "")


def test_cannot_delete_last_account(api: Api, client: TestClient) -> None:
    default = api.default_account()
    r = client.delete(f"/api/accounts/{default}")
    assert r.status_code == 400


def test_empty_account_deletes_without_target(api: Api, client: TestClient) -> None:
    acc = api.account("Scratch")
    r = client.delete(f"/api/accounts/{acc}")
    assert r.status_code == 200


def test_transactions_filter_by_account(api: Api, client: TestClient) -> None:
    default = api.default_account()
    cash = api.account("Vault")
    api.tx("2026-03-01T10:00:00", -1000, TransactionOptions(account_id=default))
    api.tx("2026-03-02T10:00:00", -2000, TransactionOptions(account_id=cash))
    only_cash = client.get(f"/api/transactions?accountId={cash}").json()
    assert only_cash["total"] == 1
    assert only_cash["rows"][0]["accountId"] == cash


def test_reconcile_posts_adjustment_for_the_delta(api: Api, client: TestClient) -> None:
    acc = api.account("Vault", AccountOptions(opening_balance=10000))
    cat = api.category("Misc", api.group("Stuff"))
    api.tx("2026-03-01T10:00:00", -2500, TransactionOptions(account_id=acc, category_id=cat))

    r = client.post(f"/api/accounts/{acc}/reconcile", json={"actualBalance": 9000})
    assert r.status_code == 200
    assert r.json()["delta"] == 1500

    rows = [
        transaction for transaction in api.snapshot().transactions if transaction.account_id == acc
    ]
    adjustment = next(transaction for transaction in rows if transaction.source == "adjustment")
    assert adjustment.amount == 1500

    again = client.post(f"/api/accounts/{acc}/reconcile", json={"actualBalance": 9000})
    assert again.json()["delta"] == 0
    latest, previous = client.get(f"/api/accounts/{acc}/reconciles").json()
    assert latest["adjustmentTxId"] is None
    assert latest["computedBalance"] == latest["actualBalance"] == 9000
    assert previous["computedBalance"] == 7500
    assert previous["actualBalance"] == 9000
    assert previous["delta"] == 1500
    assert previous["adjustmentTxId"] == adjustment.id
    assert client.delete(f"/api/transactions/{adjustment.id}").status_code == 200
    assert client.get(f"/api/accounts/{acc}/reconciles").json()[1] == {
        **previous,
        "adjustmentTxId": None,
    }


def test_reconcile_ignores_hidden_transactions(api: Api, client: TestClient) -> None:
    acc = api.account("Vault", AccountOptions(opening_balance=10000))
    junk = api.tx("2026-03-01T10:00:00", -2500, TransactionOptions(account_id=acc))
    client.patch(f"/api/transactions/{junk}", json={"hidden": True})

    r = client.post(f"/api/accounts/{acc}/reconcile", json={"actualBalance": 10000})
    assert r.status_code == 200
    assert r.json()["delta"] == 0


def test_reconcile_skips_rows_the_balance_does_not_count(api: Api, client: TestClient) -> None:
    """
    An uncategorized row that is no transfer is money the ledger has not.

    accepted: the account pages leave it out of the balance, so reconciling.
    against the bank must not fold it in and post a phantom adjustment.
    """
    acc = api.account("Vault", AccountOptions(opening_balance=10000))
    api.tx("2026-03-01T10:00:00", -2500, TransactionOptions(account_id=acc))

    r = client.post(f"/api/accounts/{acc}/reconcile", json={"actualBalance": 10000})
    assert r.status_code == 200
    assert r.json()["delta"] == 0


def test_import_targets_account(api: Api, client: TestClient) -> None:
    cash = api.account("Vault")
    rows = api.preview(api.statement)
    payload = TypeAdapter(list[ImportRowResponse]).dump_python(rows, mode="json")
    client.post("/api/import/commit", json={"accountId": cash, "rows": payload})
    imported = client.get(f"/api/transactions?accountId={cash}").json()
    assert imported["total"] == 2

    bad = client.post("/api/import/commit", json={"accountId": 999, "rows": payload})
    assert bad.status_code == 400


def test_card_tails_stored_normalized_and_validated(api: Api, client: TestClient) -> None:
    acc = api.account("Card", AccountOptions(card_tails=["*8181", "8181", "29-47"]))
    row = api.acct(acc)
    assert row.card_tails == ["8181", "2947"]

    client.patch(f"/api/accounts/{acc}", json={"cardTails": ["*1111"]})
    assert api.acct(acc).card_tails == ["1111"]

    client.patch(f"/api/accounts/{acc}", json={"cardTails": []})
    assert api.acct(acc).card_tails == []

    bad = client.patch(f"/api/accounts/{acc}", json={"cardTails": ["no-digits"]})
    assert bad.status_code == 400


def test_reconcile_rejects_unsafe_target_or_delta_before_posting(
    api: Api, client: TestClient
) -> None:
    limit = 2**53 - 1
    account = api.account("Boundary", AccountOptions(opening_balance=limit))
    url = f"/api/accounts/{account}/reconcile"
    for actual in (limit + 1, -1):
        assert client.post(url, json={"actualBalance": actual}).status_code == 422
    assert client.get(f"{url}s").json() == []
    assert client.post(url, json={"actualBalance": limit}).json()["delta"] == 0


def test_reassignment_preserves_transfer_endpoints(api: Api, client: TestClient) -> None:
    source = api.account("Vault")
    peer = api.default_account()
    other = api.account("Reserve")
    transfer = api.transfer(source, peer, 5000)
    before = api.snapshot()
    for left, right in ((source, peer), (peer, source)):
        result = client.delete(f"/api/accounts/{left}?reassignTo={right}")
        assert result.status_code == 409
        assert api.snapshot() == before
    assert client.delete(f"/api/accounts/{source}?reassignTo={other}").status_code == 200
    assert {t.account_id for t in api.snapshot().transactions if t.transfer_id == transfer} == {
        other,
        peer,
    }


def test_reassignment_does_not_relabel_money(api: Api, client: TestClient) -> None:
    source = api.account("Foreign", AccountOptions(currency="USD"))
    api.tx("2026-03-01T10:00:00", -1000, TransactionOptions(account_id=source))
    before = api.snapshot()
    result = client.delete(f"/api/accounts/{source}?reassignTo={api.default_account()}")
    assert result.status_code == 409
    assert api.snapshot() == before
