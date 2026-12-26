# Copyright (c) 2026
import pytest
from fastapi.testclient import TestClient

from monori.server.tests.conftest import AccountOptions, Api, TransactionOptions

pytestmark = pytest.mark.integration


def test_tracking_account_round_trip_and_scope_change(api: Api, client: TestClient) -> None:
    account = api.account(
        "Long-term savings",
        AccountOptions(account_type="savings", opening_balance=10000, off_budget=True),
    )
    assert api.acct(account).type == "savings"
    assert api.acct(account).off_budget
    assert not api.acct(api.default_account()).off_budget
    assert client.patch(f"/api/accounts/{account}", json={"offBudget": False}).status_code == 200
    assert not api.acct(account).off_budget
    assert client.patch(f"/api/accounts/{account}", json={"offBudget": True}).status_code == 200
    assert api.acct(account).opening_balance == 10000
    category = api.category("Interest", api.group("Income", "income"))
    api.tx("2026-01-01", 100, TransactionOptions(account_id=account, category_id=category))
    assert client.patch(f"/api/accounts/{account}", json={"type": "cash"}).status_code == 200
    assert api.acct(account).type == "cash"
    api.transfer(api.default_account(), account, 500)
    before = api.snapshot()
    basis_url = "/api/budgets/basis?floor=2026-01"
    original_basis = client.get(basis_url)
    assert original_basis.status_code == 200
    for flag in (False, True):
        response = client.patch(f"/api/accounts/{account}", json={"offBudget": flag})
        assert response.status_code == 200, response.text
        assert api.acct(account).off_budget is flag
        assert api.snapshot().transactions == before.transactions
        assert api.snapshot().transfers == before.transfers
        basis = client.get(basis_url)
        assert basis.status_code == 200, basis.text
        if flag:
            assert basis.content == original_basis.content
        else:
            assert basis.content != original_basis.content
    assert client.patch(f"/api/accounts/{account}", json={"name": "Investments"}).status_code == 200
    assert (
        client.delete(f"/api/accounts/{account}?reassignTo={api.default_account()}").status_code
        == 409
    )


@pytest.mark.parametrize("incoming", [False, True])
def test_boundary_transfer_is_uncategorized_on_both_legs(
    api: Api, client: TestClient, *, incoming: bool
) -> None:
    tracking = api.account("Tracking", AccountOptions(off_budget=True))
    budget = api.default_account()
    source, target = (tracking, budget) if incoming else (budget, tracking)
    transfer = api.transfer(source, target, 500)
    rows = [t for t in api.snapshot().transactions if t.transfer_id == transfer]
    assert {t.account_id: t.amount for t in rows} == {source: -500, target: 500}
    for row in rows:
        assert row.category_id is None
        kind = "income" if row.amount > 0 else "expense"
        category = api.category(kind, api.group(kind, kind))
        url = f"/api/transactions/{row.id}"
        assert client.patch(url, json={"categoryId": category}).status_code == 400
        assert client.patch(url, json={"categoryId": 0}).status_code == 200
        for action in ("categorize", "move"):
            body = {"action": action, "ids": [row.id], "categoryId": category}
            assert client.post("/api/transactions/bulk", json=body).status_code == 400
        assert api.tx_by(row.id).category_id is None
    assert (
        client.post(f"/api/accounts/{tracking}/reconcile", json={"actualBalance": 900}).status_code
        == 200
    )


@pytest.mark.parametrize("incoming", [False, True])
def test_budget_transfer_rejects_independent_visibility_changes(
    api: Api, client: TestClient, *, incoming: bool
) -> None:
    tracking = api.account("Tracking", AccountOptions(off_budget=True))
    budget = api.default_account()
    response = client.post(
        "/api/transfers",
        json={
            "fromAccountId": tracking if incoming else budget,
            "toAccountId": budget if incoming else tracking,
            "amount": 500,
            "date": "2026-01-01",
        },
    )
    assert response.status_code == 200, response.text
    before = api.snapshot()
    basis_url = "/api/budgets/basis?floor=2026-01"
    basis = client.get(basis_url)
    assert basis.status_code == 200, basis.text
    for transaction in before.transactions:
        url = f"/api/transactions/{transaction.id}"
        rejected = client.patch(url, json={"hidden": True, "comment": "must not persist"})
        assert rejected.status_code == 400
        assert rejected.json() == {"detail": "split the transfer before changing its visibility"}
        assert api.snapshot() == before
        compiled = client.get(basis_url)
        assert compiled.status_code == 200, compiled.text
        assert compiled.content == basis.content
        assert client.patch(url, json={"hidden": False}).status_code == 200
        assert api.snapshot() == before


@pytest.mark.parametrize("invalid", [42, "investment", "tracking"])
def test_tracking_is_not_an_account_type(api: Api, client: TestClient, invalid: int | str) -> None:
    responses = [
        client.post("/api/accounts", json={"name": "Vault", "type": invalid}),
        client.patch(f"/api/accounts/{api.default_account()}", json={"type": invalid}),
    ]
    for response in responses:
        assert response.status_code == 400
        assert response.json()["detail"] == "type must be one of card, cash, savings, other"


def test_internal_tracking_transfer_needs_no_category(api: Api) -> None:
    source = api.account("Broker", AccountOptions(off_budget=True))
    target = api.account("Deposit", AccountOptions(account_type="savings", off_budget=True))
    transfer = api.transfer(source, target, 250)
    rows = [t for t in api.snapshot().transactions if t.transfer_id == transfer]
    assert len(rows) == 2
    assert all(t.category_id is None for t in rows)


@pytest.mark.parametrize("tracking_first", [False, True])
def test_confident_pair_without_category_merges_across_budget_boundary(
    api: Api, client: TestClient, *, tracking_first: bool
) -> None:
    tracking = api.account("Vault", AccountOptions(off_budget=True))
    budget = api.default_account()
    source, target = (tracking, budget) if tracking_first else (budget, tracking)
    out = api.tx("2026-01-01", -300, TransactionOptions(account_id=source, description="Move"))
    incoming = api.tx("2026-01-01", 300, TransactionOptions(account_id=target, description="Move"))
    result = client.post("/api/transfers/detect").json()
    assert result["suggested"] == 0
    assert len(result["merged"]) == 1
    for leg in (out, incoming):
        assert api.tx_by(leg).transfer_id == result["merged"][0]["id"]
        assert api.tx_by(leg).category_id is None


def test_linking_bank_rows_restores_category_only_on_split(api: Api, client: TestClient) -> None:
    tracking = api.account("Tracking", AccountOptions(off_budget=True))
    category = api.category("Savings", api.group("Goals"))
    outgoing = api.tx("2026-01-01", -300, TransactionOptions(category_id=category))
    incoming = api.tx("2026-01-01", 300, TransactionOptions(account_id=tracking))
    response = client.post("/api/transfers/link", json={"outTxId": outgoing, "inTxId": incoming})
    assert response.status_code == 200, response.text
    assert api.tx_by(outgoing).category_id is None
    assert api.tx_by(incoming).category_id is None
    transfer_id = response.json()["transfer_id"]
    assert client.delete(f"/api/transfers/{transfer_id}").status_code == 200
    assert api.tx_by(outgoing).category_id == category


def test_refund_links_cannot_bypass_the_budget_boundary(api: Api, client: TestClient) -> None:
    tracking = api.account("Tracking", AccountOptions(off_budget=True))
    category = api.category("Purchase", api.group("Expenses"))
    purchase = api.tx("2026-01-01", -300, TransactionOptions(category_id=category))
    refund = api.tx("2026-01-02", 100, TransactionOptions(account_id=tracking))
    response = client.put(f"/api/transactions/{refund}/refund", json={"originalId": purchase})
    assert response.status_code == 400
    assert "budget boundary" in response.json()["detail"]
    suggestions = client.get(f"/api/transactions/{refund}/refund-suggestions?include_all=true")
    assert suggestions.status_code == 200
    assert suggestions.json()["rows"] == []


def test_transfer_endpoints_reject_category_id(api: Api, client: TestClient) -> None:
    budget = api.default_account()
    tracking = api.account("Tracking", AccountOptions(off_budget=True))
    category = api.category("Savings", api.group("Goals"))
    outgoing = api.tx("2026-01-01", -300)
    incoming = api.tx("2026-01-01", 300, TransactionOptions(account_id=tracking))
    before = api.snapshot()
    create = {"fromAccountId": budget, "toAccountId": tracking, "date": "2026-01-01", "amount": 300}
    for path, body in (
        ("", create),
        ("/link", {"outTxId": outgoing, "inTxId": incoming}),
        (f"/from-transaction/{outgoing}", {"accountId": tracking}),
    ):
        response = client.post(f"/api/transfers{path}", json={**body, "categoryId": category})
        assert response.status_code == 422, response.text
        assert api.snapshot() == before


@pytest.mark.parametrize("same_account", [False, True])
def test_switch_only_blocks_refunds_that_would_cross_the_boundary(
    api: Api, client: TestClient, *, same_account: bool
) -> None:
    account = api.default_account()
    other = account if same_account else api.account("Refunds")
    category = api.category("Purchase", api.group("Expenses"))
    purchase = api.tx("2026-01-01", -300, TransactionOptions(category_id=category))
    refund = api.tx("2026-01-02", 100, TransactionOptions(account_id=other))
    url = f"/api/transactions/{refund}/refund"
    assert client.put(url, json={"originalId": purchase}).status_code == 200
    before = api.snapshot()
    for selected in {account, other}:
        response = client.patch(f"/api/accounts/{selected}", json={"offBudget": True})
        if same_account:
            assert response.status_code == 200, response.text
            assert api.acct(selected).off_budget
            assert api.snapshot().transactions == before.transactions
        else:
            assert response.status_code == 409, response.text
            assert "unlink refunds" in response.json()["detail"]
            assert api.snapshot() == before
