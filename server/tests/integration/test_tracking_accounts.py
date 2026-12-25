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
    api.tx("2026-01-01", 100, TransactionOptions(account_id=account))
    assert client.patch(f"/api/accounts/{account}", json={"type": "cash"}).status_code == 200
    assert api.acct(account).type == "cash"
    response = client.patch(f"/api/accounts/{account}", json={"offBudget": False})
    assert response.status_code == 400
    assert api.acct(account).off_budget
    assert client.patch(f"/api/accounts/{account}", json={"name": "Investments"}).status_code == 200
    assert (
        client.delete(f"/api/accounts/{account}?reassignTo={api.default_account()}").status_code
        == 409
    )


@pytest.mark.parametrize("incoming", [False, True])
def test_budget_transfer_requires_matching_owned_category(
    api: Api, client: TestClient, *, incoming: bool
) -> None:
    tracking = api.account("Tracking", AccountOptions(off_budget=True))
    budget = api.default_account()
    expense = api.category("Savings", api.group("Expenses"))
    income = api.category("Withdrawal", api.group("Income", "income"))
    correct, wrong = (income, expense) if incoming else (expense, income)
    body = {
        "fromAccountId": tracking if incoming else budget,
        "toAccountId": budget if incoming else tracking,
        "amount": 500,
        "date": "2026-01-01",
    }
    before = len(api.snapshot().transactions)
    for category in (None, wrong, 999999):
        response = client.post("/api/transfers", json={**body, "categoryId": category})
        assert response.status_code == 400
        assert len(api.snapshot().transactions) == before
    response = client.post("/api/transfers", json={**body, "categoryId": correct})
    assert response.status_code == 200, response.text
    rows = [
        t for t in api.snapshot().transactions if t.transfer_id == response.json()["transfer_id"]
    ]
    assert len(rows) == 2
    assert sum(t.amount for t in rows) == 0
    assert next(t for t in rows if t.account_id == budget).category_id == correct
    assert next(t for t in rows if t.account_id == tracking).category_id is None
    transaction = next(t for t in rows if t.account_id == budget)
    url = f"/api/transactions/{transaction.id}"
    cleared = client.patch(url, json={"categoryId": 0})
    assert cleared.status_code == 400
    assert cleared.json() == {"detail": "budget transfers require a category"}
    assert client.delete(f"/api/categories/{correct}").status_code == 409
    other = next(t for t in rows if t.account_id == tracking)
    assert (
        client.post(
            "/api/transactions/bulk",
            json={
                "action": "categorize",
                "ids": [other.id],
                "categoryId": wrong,
            },
        ).status_code
        == 400
    )
    assert api.tx_by(other.id).category_id is None
    assert (
        client.post(
            "/api/transactions/bulk",
            json={
                "action": "categorize",
                "ids": [transaction.id],
                "categoryId": 0,
            },
        ).status_code
        == 400
    )
    assert api.tx_by(transaction.id).category_id == correct
    replacement = api.category("Replacement", api.cat(correct).group_id)
    assert client.patch(url, json={"categoryId": replacement}).status_code == 200
    assert api.tx_by(transaction.id).category_id == replacement
    assert api.tx_by(other.id).category_id is None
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
    category = api.category("Boundary", api.group("Boundary", "income" if incoming else "expense"))
    response = client.post(
        "/api/transfers",
        json={
            "fromAccountId": tracking if incoming else budget,
            "toAccountId": budget if incoming else tracking,
            "amount": 500,
            "date": "2026-01-01",
            "categoryId": category,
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


def test_internal_tracking_transfer_needs_no_category(api: Api, client: TestClient) -> None:
    source = api.account("Broker", AccountOptions(off_budget=True))
    target = api.account("Deposit", AccountOptions(account_type="savings", off_budget=True))
    category = api.category("Investment", api.group("Expenses"))
    response = client.post(
        "/api/transfers",
        json={
            "fromAccountId": source,
            "toAccountId": target,
            "date": "2026-01-01",
            "amount": 250,
            "categoryId": category,
        },
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "only transfers across the budget boundary need a category"
    assert not api.snapshot().transactions
    transfer = api.transfer(source, target, 250)
    rows = [t for t in api.snapshot().transactions if t.transfer_id == transfer]
    assert len(rows) == 2
    assert all(t.category_id is None for t in rows)


@pytest.mark.parametrize("tracking_first", [False, True])
def test_confident_pair_without_category_remains_reviewable(
    api: Api, client: TestClient, *, tracking_first: bool
) -> None:
    tracking = api.account("Vault", AccountOptions(off_budget=True))
    budget = api.default_account()
    source, target = (tracking, budget) if tracking_first else (budget, tracking)
    out = api.tx("2026-01-01", -300, TransactionOptions(account_id=source, description="Move"))
    incoming = api.tx("2026-01-01", 300, TransactionOptions(account_id=target, description="Move"))
    assert client.post("/api/transfers/detect").json() == {"merged": [], "suggested": 1}
    for mode in ("true", "false"):
        response = client.get(f"/api/transfers/suggestions?reviewAccounts={mode}")
        assert {t["id"] for t in response.json()["transactions"]} == {out, incoming}
    kind = "income" if tracking_first else "expense"
    category = api.category("Boundary", api.group("Transfer", kind))
    leg = incoming if tracking_first else out
    assert (
        client.patch(f"/api/transactions/{leg}", json={"categoryId": category}).status_code == 200
    )
    assert len(client.post("/api/transfers/detect").json()["merged"]) == 1
    assert api.tx_by(leg).category_id == category


def test_linking_bank_rows_preserves_budget_category(api: Api, client: TestClient) -> None:
    tracking = api.account("Tracking", AccountOptions(off_budget=True))
    category = api.category("Savings", api.group("Goals"))
    outgoing = api.tx("2026-01-01", -300, TransactionOptions(category_id=category))
    incoming = api.tx("2026-01-01", 300, TransactionOptions(account_id=tracking))
    response = client.post("/api/transfers/link", json={"outTxId": outgoing, "inTxId": incoming})
    assert response.status_code == 200, response.text
    assert api.tx_by(outgoing).category_id == category
    assert api.tx_by(incoming).category_id is None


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
