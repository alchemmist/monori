# Copyright (c) 2026
import sqlite3
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from pydantic import TypeAdapter, ValidationError

from monori.server.app.deps import conn
from monori.server.app.rates import store_rates
from monori.server.app.routers import transactions
from monori.server.app.value_types import Money
from monori.server.tests.conftest import Api, TransactionOptions, login_as

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "date",
    ["2026-02-29", "2026-13-01", "2026-00-01", "2026-01-32", "not-a-date"],
)
def test_create_rejects_invalid_calendar_dates(api: Api, client: TestClient, date: str) -> None:
    response = client.post(
        "/api/transactions",
        json={"date": date, "amount": 1, "accountId": api.default_account()},
    )

    assert response.status_code == 422


@pytest.mark.parametrize(
    "amount",
    [-(2**53), 2**53, 2**63 - 1, -(2**63), 2**63, -(2**63) - 1],
)
def test_create_rejects_money_outside_the_browser_safe_range(
    api: Api,
    client: TestClient,
    amount: int,
) -> None:
    response = client.post(
        "/api/transactions",
        json={"date": "2026-01-01", "amount": amount, "accountId": api.default_account()},
    )

    assert response.status_code == 422


@pytest.mark.parametrize("amount", [-(2**53) + 1, -1, 0, 1, 2**53 - 1])
def test_safe_money_boundaries_round_trip_exactly(
    api: Api,
    client: TestClient,
    amount: int,
) -> None:
    response = client.post(
        "/api/transactions",
        json={
            "date": "2024-02-29T23:59:59+03:00",
            "amount": amount,
            "accountId": api.default_account(),
        },
    )

    assert response.status_code == 200, response.text
    transaction = api.tx_by(response.json()["id"])
    assert transaction.amount == amount
    assert transaction.date == "2024-02-29T23:59:59+03:00"


@pytest.mark.parametrize(
    "date",
    ["2025-12-31T23:59:59-12:00", "2026-01-01T00:00:00+14:00"],
)
def test_timezone_offset_boundaries_round_trip_exactly(
    api: Api,
    client: TestClient,
    date: str,
) -> None:
    response = client.post(
        "/api/transactions",
        json={"date": date, "amount": 1, "accountId": api.default_account()},
    )

    assert response.status_code == 200, response.text
    assert api.tx_by(response.json()["id"]).date == date


@pytest.mark.parametrize("amount", [float("nan"), float("inf"), float("-inf")])
def test_money_boundary_rejects_non_finite_values(amount: float) -> None:
    with pytest.raises(ValidationError, match="finite number"):
        TypeAdapter(Money).validate_python(amount)


def test_transaction_create_variants(api: Api, client: TestClient) -> None:
    g = api.group("Expenses")
    cat = api.category("Food", g)
    manual = api.tx(
        "2026-02-03T10:00:00", -12345, TransactionOptions(description="Lenta", category_id=cat)
    )
    row = api.tx_by(manual)
    assert row.source == "manual"
    assert row.amount == -12345
    assert row.category_id == cat

    uncat = api.tx("2026-02-04T10:00:00", -1, TransactionOptions(category_id=0))
    assert api.tx_by(uncat).category_id is None

    acct = api.default_account()
    bad = client.post(
        "/api/transactions",
        json={"date": "2026-02-04", "amount": 1, "accountId": acct, "categoryId": 999},
    )
    assert bad.status_code == 400
    assert "category" in bad.json()["detail"].lower()

    bad_acct = client.post(
        "/api/transactions",
        json={"date": "2026-02-04", "amount": 1, "accountId": 999},
    )
    assert bad_acct.status_code == 400
    assert "account" in bad_acct.json()["detail"].lower()


def test_transaction_partial_patch_preserves_other_fields(api: Api, client: TestClient) -> None:
    g = api.group("Expenses")
    cat = api.category("Food", g)
    tx = api.tx(
        "2026-02-03T10:00:00",
        -100,
        TransactionOptions(description="Lenta", category_id=cat, comment="a"),
    )
    client.patch(f"/api/transactions/{tx}", json={"comment": "b"})
    row = api.tx_by(tx)
    assert row.comment == "b"
    assert row.amount == -100
    assert row.description == "Lenta"
    assert row.category_id == cat

    client.patch(
        f"/api/transactions/{tx}",
        json={"amount": -999, "date": "2026-05-05T00:00:00", "description": "X", "categoryId": 0},
    )
    row = api.tx_by(tx)
    assert row.amount == -999
    assert row.date == "2026-05-05T00:00:00"
    assert row.category_id is None
    assert client.patch(f"/api/transactions/{tx}", json={"categoryId": 999}).status_code == 400
    assert client.patch("/api/transactions/999", json={"amount": 1}).status_code == 404
    other_account = api.account("Other")
    response = client.patch(f"/api/transactions/{tx}", json={"accountId": other_account})
    assert response.status_code == 200
    assert api.tx_by(tx).account_id == other_account


def test_transaction_category_must_match_amount_direction(api: Api, client: TestClient) -> None:
    expenses = api.group("Expenses")
    income = api.group("Income", "income")
    food = api.category("Food", expenses)
    salary = api.category("Salary", income)
    account = api.default_account()

    response = client.post(
        "/api/transactions",
        json={
            "date": "2026-02-03T10:00:00",
            "amount": -100,
            "accountId": account,
            "categoryId": salary,
        },
    )
    assert response.status_code == 400

    expense = api.tx("2026-02-03T10:00:00", -100, TransactionOptions(category_id=food))
    income_tx = api.tx("2026-02-03T10:00:00", 100, TransactionOptions(category_id=salary))
    assert (
        client.patch(f"/api/transactions/{expense}", json={"categoryId": salary}).status_code == 400
    )
    assert (
        client.patch(f"/api/transactions/{income_tx}", json={"categoryId": food}).status_code == 400
    )
    assert client.patch(f"/api/transactions/{expense}", json={"amount": 100}).status_code == 400

    bulk = client.post(
        "/api/transactions/bulk",
        json={"action": "categorize", "ids": [expense, income_tx], "categoryId": food},
    )
    assert bulk.status_code == 400
    assert api.tx_by(expense).category_id == food
    assert api.tx_by(income_tx).category_id == salary
    assert client.patch(f"/api/groups/{expenses}", json={"kind": "income"}).status_code == 409
    assert client.patch(f"/api/categories/{food}", json={"groupId": income}).status_code == 409


def test_partial_refunds_link_to_purchase_and_inherit_category(
    api: Api,
    client: TestClient,
) -> None:
    expenses = api.group("Expenses")
    food = api.category("Food", expenses)
    shopping = api.category("Shopping", expenses)
    purchase = api.tx(
        "2026-02-03T10:00:00",
        -100_00,
        TransactionOptions(description="Lenta", category_id=food),
    )
    first = api.tx("2026-02-04T10:00:00", 24_00, TransactionOptions(description="Lenta refund"))
    second = api.tx("2026-02-05T10:00:00", 76_00, TransactionOptions(description="Lenta refund"))

    linked = client.put(f"/api/transactions/{first}/refund", json={"originalId": purchase})
    assert linked.status_code == 200
    assert linked.json()["categoryId"] == food
    assert api.tx_by(first).refund_of_id == purchase
    assert api.tx_by(first).category_id == food
    assert api.tx_by(purchase).refund_ids == [first]

    response = client.put(
        f"/api/transactions/{second}/refund",
        json={"originalId": purchase},
    )
    assert response.status_code == 200
    assert api.tx_by(purchase).refund_ids == [first, second]

    response = client.patch(
        f"/api/transactions/{first}",
        json={"date": "2026-02-02T10:00:00"},
    )
    assert response.status_code == 400
    response = client.patch(
        f"/api/transactions/{purchase}",
        json={"date": "2026-02-05T10:00:00"},
    )
    assert response.status_code == 400
    assert api.tx_by(first).date == "2026-02-04T10:00:00"
    assert api.tx_by(purchase).date == "2026-02-03T10:00:00"

    response = client.patch(
        f"/api/transactions/{first}",
        json={"categoryId": shopping},
    )
    assert response.status_code == 400
    response = client.patch(
        f"/api/transactions/{purchase}",
        json={"categoryId": shopping},
    )
    assert response.status_code == 200
    assert api.tx_by(first).category_id == shopping
    assert api.tx_by(second).category_id == shopping

    response = client.post(
        "/api/transactions/bulk",
        json={"action": "categorize", "ids": [first], "categoryId": food},
    )
    assert response.status_code == 400
    response = client.post(
        "/api/transactions/bulk",
        json={"action": "categorize", "ids": [purchase], "categoryId": food},
    )
    assert response.status_code == 200
    assert api.tx_by(first).category_id == food
    assert api.tx_by(second).category_id == food

    for ids, target in (([first, purchase], shopping), ([purchase, first], food)):
        response = client.post(
            "/api/transactions/bulk",
            json={"action": "categorize", "ids": ids, "categoryId": target},
        )
        assert response.status_code == 200
        assert api.tx_by(purchase).category_id == target
        assert api.tx_by(first).category_id == target
        assert api.tx_by(second).category_id == target

    too_much = api.tx("2026-02-06T10:00:00", 1, TransactionOptions(description="Lenta refund"))
    response = client.put(f"/api/transactions/{too_much}/refund", json={"originalId": purchase})
    assert response.status_code == 400
    assert "exceed" in response.json()["detail"]

    earlier_refund = api.tx("2026-01-01", 1_00)
    assert (
        client.put(
            f"/api/transactions/{earlier_refund}/refund",
            json={"originalId": purchase},
        ).status_code
        == 400
    )


def test_category_sign_enforced_on_patch_and_direct_sql(api: Api, client: TestClient) -> None:
    salary = api.category("Salary", api.group("Income", "income"))
    food = api.category("Food", api.group("Spending", "expense"))
    for amount, wrong in [(-3000, salary), (1000, food)]:
        tx = api.tx("2026-01-01", amount)
        response = client.patch(f"/api/transactions/{tx}", json={"categoryId": wrong})
        assert response.status_code == 400
        c = conn()
        try:
            with pytest.raises(sqlite3.IntegrityError):
                c.execute("UPDATE transactions SET category_id=? WHERE id=?", (wrong, tx))
        finally:
            c.close()


def test_refund_suggestions_validation_and_unlink(api: Api, client: TestClient) -> None:
    expenses = api.group("Expenses")
    income = api.group("Income", "income")
    food = api.category("Food", expenses)
    salary = api.category("Salary", income)
    purchase = api.tx(
        "2026-01-01T10:00:00",
        -100_00,
        TransactionOptions(description="Shop 456", category_id=food),
    )
    other = api.tx(
        "2026-01-02T10:00:00",
        -24_00,
        TransactionOptions(description="Another merchant"),
    )
    refund = api.tx("2026-01-03T10:00:00", 24_00, TransactionOptions(description="Shop RETURN100"))

    assert client.get("/api/transactions/999/refund-suggestions").status_code == 404
    assert client.get(f"/api/transactions/{purchase}/refund-suggestions").status_code == 400
    assert client.delete("/api/transactions/999/refund").status_code == 404
    assert client.delete(f"/api/transactions/{refund}/refund").status_code == 404
    assert (
        client.put(
            f"/api/transactions/{purchase}/refund",
            json={"originalId": refund},
        ).status_code
        == 400
    )

    small = api.tx("2026-01-02T12:00:00", -10_00, TransactionOptions(description="Tiny"))
    unrelated = api.tx("2026-01-02T13:00:00", -50_00, TransactionOptions(description="Elsewhere"))

    suggestions = client.get(f"/api/transactions/{refund}/refund-suggestions").json()["rows"]
    assert [row["id"] for row in suggestions] == [purchase, other]
    assert suggestions[0] == {
        "id": purchase,
        "date": "2026-01-01T10:00:00",
        "amount": -100_00,
        "currency": "RUB",
        "baseAmount": -100_00,
        "accountAmount": -100_00,
        "description": "Shop 456",
        "bankCategory": "",
        "mcc": "",
        "categoryId": food,
        "accountId": api.default_account(),
        "transferId": None,
        "comment": "",
        "source": "manual",
        "hidden": False,
        "splits": [],
        "refundOfId": None,
        "refundIds": [],
        "refundAmounts": {},
    }
    assert small not in [row["id"] for row in suggestions]
    assert unrelated not in [row["id"] for row in suggestions]
    assert (
        client.put(
            f"/api/transactions/{refund}/refund",
            json={"originalId": purchase},
        ).status_code
        == 200
    )
    assert client.patch(f"/api/transactions/{refund}", json={"amount": -1}).status_code == 400
    assert client.patch(f"/api/transactions/{refund}", json={"amount": 10_001}).status_code == 400
    assert client.patch(f"/api/transactions/{purchase}", json={"amount": -1_000}).status_code == 400
    assert (
        client.patch(
            f"/api/transactions/{refund}",
            json={"categoryId": salary},
        ).status_code
        == 400
    )
    assert (
        client.put(
            f"/api/transactions/{refund}/splits",
            json={
                "parts": [
                    {"categoryId": food, "amount": 12_00},
                    {"categoryId": food, "amount": 12_00},
                ]
            },
        ).status_code
        == 400
    )

    chained = api.tx("2026-01-04T10:00:00", 1_00)
    assert (
        client.put(
            f"/api/transactions/{chained}/refund",
            json={"originalId": refund},
        ).status_code
        == 400
    )

    second_account = api.account("Second card")
    transfer = client.post(
        "/api/transfers",
        json={
            "fromAccountId": api.default_account(),
            "toAccountId": second_account,
            "amount": 5_00,
            "date": "2026-01-05",
        },
    )
    assert transfer.status_code == 200
    transfer_rows = [row for row in api.snapshot().transactions if row.transfer_id is not None]
    transfer_in = next(row for row in transfer_rows if row.amount > 0)
    assert client.get(f"/api/transactions/{transfer_in.id}/refund-suggestions").status_code == 400
    assert (
        client.put(
            f"/api/transactions/{transfer_in.id}/refund",
            json={"originalId": purchase},
        ).status_code
        == 400
    )

    split_refund = api.tx("2026-01-06", 10_00)
    assert (
        client.put(
            f"/api/transactions/{split_refund}/splits",
            json={
                "parts": [
                    {"categoryId": salary, "amount": 0},
                    {"categoryId": salary, "amount": 10_00},
                ]
            },
        ).status_code
        == 400
    )
    assert (
        client.put(
            f"/api/transactions/{split_refund}/splits",
            json={
                "parts": [
                    {"categoryId": salary, "amount": 4_00},
                    {"categoryId": salary, "amount": 6_00},
                ]
            },
        ).status_code
        == 200
    )
    assert (
        client.patch(f"/api/transactions/{split_refund}", json={"categoryId": salary}).status_code
        == 400
    )
    assert client.get(f"/api/transactions/{split_refund}/refund-suggestions").status_code == 400
    assert (
        client.put(
            f"/api/transactions/{split_refund}/refund",
            json={"originalId": purchase},
        ).status_code
        == 400
    )

    assert client.delete(f"/api/transactions/{refund}/refund").status_code == 200
    assert api.tx_by(refund).refund_of_id is None
    assert api.tx_by(refund).category_id is None
    assert api.tx_by(purchase).refund_ids == []

    assert client.delete(f"/api/transactions/{refund}/refund").status_code == 404
    assert (
        client.put(f"/api/transactions/{refund}/refund", json={"originalId": 999}).status_code
        == 404
    )


def test_refund_suggestions_filter_before_the_result_cap(api: Api, client: TestClient) -> None:
    old_purchase = api.tx(
        "2025-01-01",
        -50_00,
        TransactionOptions(description="Archived Shop"),
    )
    for index in range(251):
        api.tx(
            f"2025-12-{index % 28 + 1:02d}",
            -50_00,
            TransactionOptions(description=f"Noise {index}"),
        )
    refund = api.tx(
        "2026-01-01",
        10_00,
        TransactionOptions(description="Archived Shop refund"),
    )

    rows = client.get(f"/api/transactions/{refund}/refund-suggestions").json()["rows"]

    assert [row["id"] for row in rows] == [old_purchase]


def test_refund_suggestions_return_every_eligible_purchase(api: Api, client: TestClient) -> None:
    purchases = [
        api.tx(
            f"2025-12-{index + 1:02d}",
            -50_00,
            TransactionOptions(description="Shop"),
        )
        for index in range(21)
    ]
    refund = api.tx("2026-01-01", 10_00, TransactionOptions(description="Shop refund"))

    rows = client.get(f"/api/transactions/{refund}/refund-suggestions").json()["rows"]

    assert {row["id"] for row in rows} == set(purchases)


def test_transaction_patch_recomputes_hash_for_dedup(api: Api, client: TestClient) -> None:
    """
    Editing date/amount/description must recompute the dedup hash: a statement.

    row that matched the old content should stop being a duplicate.
    """
    tx = api.tx("2026-01-05T10:00:00", -10000, TransactionOptions(description="Lenta"))
    assert api.preview(api.statement)[0].duplicate is True

    client.patch(f"/api/transactions/{tx}", json={"description": "Something else"})
    assert api.preview(api.statement)[0].duplicate is False


def test_transaction_list_filters_combined_and_pagination(api: Api, client: TestClient) -> None:
    g = api.group("Expenses")
    inc = api.group("Income", "income")
    food = api.category("Food", g)
    salary = api.category("Salary", inc)
    api.tx("2026-01-05T00:00:00", -100, TransactionOptions(description="Lenta", category_id=food))
    api.tx(
        "2026-02-05T00:00:00", -200, TransactionOptions(description="Pyaterochka", category_id=food)
    )
    api.tx(
        "2026-03-05T00:00:00", 500000, TransactionOptions(description="Payroll", category_id=salary)
    )
    api.tx("2026-03-06T00:00:00", -50, TransactionOptions(description="Cash"))

    assert client.get("/api/transactions").json()["total"] == 4
    assert client.get("/api/transactions?from=2026-02-01&to=2026-02-28").json()["total"] == 1
    assert client.get(f"/api/transactions?categoryId={food}").json()["total"] == 2
    assert client.get("/api/transactions?uncategorized=true").json()["total"] == 1
    assert client.get("/api/transactions?q=PAYROLL").json()["total"] == 1
    assert client.get(f"/api/transactions?categoryId={food}&from=2026-02-01").json()["total"] == 1
    assert (
        client.get(f"/api/transactions?uncategorized=true&categoryId={food}").json()["total"] == 1
    )

    page = client.get("/api/transactions?limit=2&offset=0").json()
    assert len(page["rows"]) == 2
    assert page["total"] == 4
    assert page["rows"][0]["date"] >= page["rows"][1]["date"]
    tail = client.get("/api/transactions?limit=2&offset=2").json()
    assert tail["rows"][0]["date"] < page["rows"][1]["date"]
    assert client.get("/api/transactions?limit=0").status_code == 422
    assert client.get("/api/transactions?limit=99999").status_code == 422


def test_account_history_totals_include_unloaded_pages(api: Api, client: TestClient) -> None:
    source = api.default_account()
    other = api.account("Other")
    for account_id in (source, other):
        for index in range(5):
            transaction = api.tx(
                f"2026-01-0{index + 1}",
                -100,
                TransactionOptions(account_id=account_id),
            )
            if index >= 2:
                assert (
                    client.patch(
                        f"/api/transactions/{transaction}", json={"hidden": True}
                    ).status_code
                    == 200
                )
    for hidden, total in (("false", 2), ("true", 3)):
        response = client.get(f"/api/transactions?accountId={source}&hidden={hidden}&limit=1")
        assert response.status_code == 200
        page = response.json()
        assert page["total"] == total
        assert len(page["rows"]) == 1
        assert page["rows"][0]["accountId"] == source


def test_transaction_to_filter_covers_the_whole_boundary_day(api: Api, client: TestClient) -> None:
    api.tx("2026-02-28T23:59:59", -100)
    api.tx("2026-03-01T00:00:00", -200)
    assert client.get("/api/transactions?to=2026-02-28").json()["total"] == 1
    assert client.get("/api/transactions?from=2026-02-28&to=2026-02-28").json()["total"] == 1
    assert client.get("/api/transactions?from=2026-03-01").json()["total"] == 1


def test_transaction_bulk_actions(api: Api, client: TestClient) -> None:
    g = api.group("Expenses")
    food = api.category("Food", g)
    ids = [api.tx(f"2026-01-0{i}T00:00:00", -i) for i in range(1, 4)]

    r = client.post(
        "/api/transactions/bulk",
        json={"action": "categorize", "ids": ids, "categoryId": food},
    )
    assert r.json()["affected"] == 3
    assert client.get(f"/api/transactions?categoryId={food}").json()["total"] == 3

    for expected, status in (([None], 400), ([None, "old", None], 409)):
        stale = client.post(
            "/api/transactions/bulk",
            json={"action": "delete", "ids": ids, "expected": expected},
        )
        assert stale.status_code == status
        assert client.get("/api/transactions").json()["total"] == 3

    for action, count in (("hide", 2), ("hide", 2), ("unhide", 0)):
        result = client.post(
            "/api/transactions/bulk",
            json={"action": action, "ids": [*ids[:2], ids[0], 999]},
        )
        assert result.json() == {"affected": 2}
        assert client.get("/api/transactions?hidden=true").json()["total"] == count
        assert client.get("/api/transactions").json()["total"] == 3 - count

    moved = client.post(
        "/api/transactions/bulk",
        json={"action": "move", "ids": [ids[0], 999], "categoryId": 0},
    )
    assert moved.json()["affected"] == 1
    assert client.get("/api/transactions?uncategorized=true").json()["total"] == 1

    bad_cat = client.post(
        "/api/transactions/bulk",
        json={"action": "categorize", "ids": ids, "categoryId": 999},
    )
    assert bad_cat.status_code == 400
    assert (
        client.post("/api/transactions/bulk", json={"action": "bad", "ids": ids}).status_code == 400
    )
    assert (
        client.post("/api/transactions/bulk", json={"action": "delete", "ids": []}).json()[
            "affected"
        ]
        == 0
    )
    assert (
        client.post(
            "/api/transactions/bulk",
            json={"action": "delete", "ids": [*ids, ids[0]], "expected": [None] * 4},
        ).json()["affected"]
        == 3
    )
    assert client.get("/api/transactions").json()["total"] == 0


def test_transaction_delete(api: Api, client: TestClient) -> None:
    tx = api.tx("2026-01-01T00:00:00", -1)
    assert client.delete(f"/api/transactions/{tx}").status_code == 200
    assert client.delete(f"/api/transactions/{tx}").status_code == 404


def test_splits_are_atomic_and_visible_in_snapshot(api: Api, client: TestClient) -> None:
    expenses = api.group("Expenses")
    groceries = api.category("Groceries", expenses)
    household = api.category("Household", expenses)
    tx = api.tx("2026-01-01T00:00:00", -10_00, TransactionOptions(description="Mixed receipt"))

    response = client.put(
        f"/api/transactions/{tx}/splits",
        json={
            "parts": [
                {"categoryId": groceries, "amount": -6_01, "comment": "food"},
                {"categoryId": household, "amount": -3_99, "comment": "soap"},
            ],
        },
    )
    assert response.status_code == 200
    row = api.tx_by(tx)
    assert row.category_id is None
    assert sum(part.amount for part in row.splits) == row.amount
    assert [part.comment for part in row.splits] == ["food", "soap"]
    assert client.get(f"/api/transactions?categoryId={groceries}").json()["total"] == 1
    assert client.get("/api/transactions?uncategorized=true").json()["total"] == 0

    bad = client.put(
        f"/api/transactions/{tx}/splits",
        json={
            "parts": [
                {"categoryId": groceries, "amount": -5_00},
                {"categoryId": household, "amount": -4_99},
            ],
        },
    )
    assert bad.status_code == 400
    assert api.tx_by(tx).splits == row.splits
    parts = response.json()["splits"]
    for part in parts:
        del part["id"]
    url = f"/api/transactions/{tx}/splits"
    assert client.put(url, json={"parts": list(reversed(parts))}).status_code == 200
    assert api.tx_by(tx).splits == list(reversed(row.splits))
    parts[0]["uid"] = parts[1]["uid"]
    assert client.put(url, json={"parts": parts}).status_code == 409
    assert api.tx_by(tx).splits == list(reversed(row.splits))
    assert client.patch(f"/api/transactions/{tx}", json={"amount": -11_00}).status_code == 400

    assert client.put(f"/api/transactions/{tx}/splits", json={"parts": []}).status_code == 200
    assert api.tx_by(tx).splits == []


def test_transaction_split_validates_owner_kind_and_sign(api: Api, client: TestClient) -> None:
    expenses = api.group("Expenses")
    income = api.group("Income", "income")
    food = api.category("Food", expenses)
    salary = api.category("Salary", income)
    tx = api.tx("2026-01-01T00:00:00", -10_00)

    for parts in (
        [{"categoryId": food, "amount": -10_00}],
        [{"categoryId": food, "amount": -5_00}, {"categoryId": salary, "amount": -5_00}],
        [{"categoryId": food, "amount": -11_00}, {"categoryId": food, "amount": 1_00}],
    ):
        assert (
            client.put(f"/api/transactions/{tx}/splits", json={"parts": parts}).status_code == 400
        )


def test_hidden_transaction_disappears_from_list_and_snapshot(api: Api, client: TestClient) -> None:
    keep = api.tx("2026-01-01T00:00:00", -100, TransactionOptions(description="Keep"))
    junk = api.tx("2026-01-02T00:00:00", -200, TransactionOptions(description="Junk"))

    assert client.patch(f"/api/transactions/{junk}", json={"hidden": True}).status_code == 200

    listed = client.get("/api/transactions").json()
    assert listed["total"] == 1
    assert [r["id"] for r in listed["rows"]] == [keep]

    snap = api.snapshot()
    assert [transaction.id for transaction in snap.transactions] == [keep]
    assert snap.transactions_total == 1

    hidden = client.get("/api/transactions?hidden=true").json()
    assert hidden["total"] == 1
    assert [r["id"] for r in hidden["rows"]] == [junk]
    assert hidden["rows"][0]["hidden"] is True

    assert client.patch(f"/api/transactions/{junk}", json={"hidden": False}).status_code == 200
    assert client.get("/api/transactions").json()["total"] == 2
    assert client.get("/api/transactions?hidden=true").json()["total"] == 0


def test_patch_without_hidden_keeps_the_flag(api: Api, client: TestClient) -> None:
    tx = api.tx("2026-01-01T00:00:00", -100, TransactionOptions(description="Junk"))
    client.patch(f"/api/transactions/{tx}", json={"hidden": True})
    client.patch(f"/api/transactions/{tx}", json={"comment": "still junk"})
    hidden = client.get("/api/transactions?hidden=true").json()
    assert hidden["total"] == 1
    assert hidden["rows"][0]["comment"] == "still junk"


def test_hidden_transaction_still_blocks_reimport(api: Api, client: TestClient) -> None:
    tx = api.tx("2026-01-05T10:00:00", -10000, TransactionOptions(description="Lenta"))
    assert client.patch(f"/api/transactions/{tx}", json={"hidden": True}).status_code == 200
    assert client.get("/api/transactions").json()["total"] == 0
    assert client.get("/api/transactions?hidden=true").json()["total"] == 1

    assert api.preview(api.statement)[0].duplicate is True


def test_manual_refund_selection_includes_unmatched_eligible_purchases(
    api: Api,
    client: TestClient,
) -> None:
    purchase = api.tx("2026-01-01", -1000, TransactionOptions(description="OZON"))
    refund = api.tx("2026-01-02", 400, TransactionOptions(description="Card adjustment"))
    api.tx("2026-01-03", -1000, TransactionOptions(description="Future"))
    exhausted = api.tx("2026-01-01", -1000, TransactionOptions(description="Exhausted"))
    previous = api.tx("2026-01-02", 700)
    assert (
        client.put(
            f"/api/transactions/{previous}/refund",
            json={"originalId": exhausted},
        ).status_code
        == 200
    )

    path = f"/api/transactions/{refund}/refund-suggestions"
    assert client.get(path).json()["rows"] == []
    response = client.get(path, params={"include_all": "true"})
    assert response.status_code == 200
    assert [row["id"] for row in response.json()["rows"]] == [purchase]
    assert (
        client.put(
            f"/api/transactions/{refund}/refund",
            json={"originalId": purchase},
        ).status_code
        == 200
    )
    assert api.tx_by(refund).refund_of_id == purchase


def test_manual_refund_selection_remains_scoped_to_the_owner(
    api: Api,
    client: TestClient,
) -> None:
    purchase = api.tx("2026-01-01", -1000, TransactionOptions(description="OZON"))
    refund = api.tx("2026-01-02", 400, TransactionOptions(description="Card adjustment"))
    owner_headers = dict(client.headers)
    client.headers.update(login_as(client, "other@example.com"))
    foreign_purchase = api.tx("2026-01-01", -1000)
    foreign_refund = api.tx("2026-01-02", 400)
    client.headers.update(owner_headers)

    path = f"/api/transactions/{refund}/refund-suggestions"
    rows = client.get(path, params={"include_all": "true"}).json()["rows"]
    assert [row["id"] for row in rows] == [purchase]
    assert (
        client.get(
            f"/api/transactions/{foreign_refund}/refund-suggestions",
            params={"include_all": "true"},
        ).status_code
        == 404
    )
    assert (
        client.put(
            f"/api/transactions/{refund}/refund",
            json={"originalId": foreign_purchase},
        ).status_code
        == 404
    )


def test_refund_amounts_include_hidden_and_unloaded_rows(api: Api, client: TestClient) -> None:
    purchase = api.tx("2026-01-01", -50000_00, TransactionOptions(description="Purchase"))
    refunds = [api.tx("2026-01-02", 10000_00) for _ in range(5)]
    for refund in refunds:
        response = client.put(f"/api/transactions/{refund}/refund", json={"originalId": purchase})
        assert response.status_code == 200
    assert client.patch(f"/api/transactions/{refunds[0]}", json={"hidden": True}).status_code == 200

    response = client.get("/api/transactions", params={"q": "Purchase", "limit": 1})
    assert response.status_code == 200
    rows = response.json()["rows"]
    assert len(rows) == 1
    assert rows[0]["id"] == purchase
    assert rows[0]["refundAmounts"] == {str(refund): 10000_00 for refund in refunds}

    assert client.delete(f"/api/transactions/{refunds[1]}/refund").status_code == 200
    assert client.delete(f"/api/transactions/{refunds[2]}").status_code == 200
    assert api.tx_by(purchase).refund_amounts == {
        refunds[0]: 10000_00,
        refunds[3]: 10000_00,
        refunds[4]: 10000_00,
    }


def test_private_transaction_links(api: Api, client: TestClient) -> None:
    path = "/api/transaction-links"
    first = api.tx("2026-03-01", -200)
    second = api.tx("2026-03-02", -400)
    single = client.post(path, json={"ids": [first]}).json()["link"]
    assert len(single) == 36
    assert single[14] == "7"
    group = client.post(path, json={"ids": [first, second]}).json()["link"]
    assert len(group) == 22
    assert client.post(path, json={"ids": [second, first, first]}).json()["link"] == group
    assert client.get(f"{path}/{single}").json() == {"ids": [first], "size": 1}
    assert set(client.get(f"{path}/{group}").json()["ids"]) == {first, second}
    assert client.delete(f"/api/transactions/{first}").is_success
    assert client.get(f"{path}/{single}").status_code == 404
    assert client.get(f"{path}/{group}").json() == {"ids": [second], "size": 2}
    client.headers.update(login_as(client, "outsider@example.com"))
    assert client.get(f"{path}/{group}").status_code == 404
    assert client.post(path, json={"ids": [second]}).status_code == 404


def test_invalid_transaction_links(client: TestClient) -> None:
    for link in ("short", "!" * 22, "z" * 36):
        assert client.get(f"/api/transaction-links/{link}").status_code == 404
    assert client.post("/api/transaction-links", json={"ids": []}).status_code == 422


def test_refund_part_survives_reorder_and_rejects_stale_or_excess_writes(
    api: Api, client: TestClient
) -> None:
    group = api.group("Shopping")
    one, two = api.category("Food", group), api.category("Supplies", group)
    purchase = api.tx("2026-03-01", -1000)
    first = api.tx("2026-03-02", 350)
    second = api.tx("2026-04-02", 100)
    url = f"/api/transactions/{purchase}/splits"
    parts = client.put(
        url,
        json={"parts": [{"categoryId": one, "amount": -400}, {"categoryId": two, "amount": -600}]},
    ).json()["splits"]
    for part in parts:
        del part["id"]
    target = {"originalId": purchase, "partUid": parts[0]["uid"]}
    link = f"/api/transactions/{first}/refund"
    assert client.put(link, json={"originalId": purchase}).status_code == 400
    assert client.put(link, json={**target, "partUid": "stale"}).status_code == 409
    assert client.put(link, json=target).json() == {
        "ok": True,
        "categoryId": one,
        "refundOfId": purchase,
        "refundPartId": parts[0]["uid"],
    }
    assert api.tx_by(first).refund_part_id == parts[0]["uid"]
    assert client.patch(f"/api/transactions/{first}", json={"amount": 401}).status_code == 400
    assert api.tx_by(first).amount == 350
    assert client.put(url, json={"parts": parts[::-1]}).status_code == 200
    assert api.tx_by(purchase).splits[1].uid == api.tx_by(first).refund_part_id
    assert client.put(url, json={"parts": []}).status_code == 409
    assert (
        client.put(
            url, json={"parts": [{**parts[0], "amount": -300}, {**parts[1], "amount": -700}]}
        ).status_code
        == 400
    )
    assert api.tx_by(purchase).splits[1].amount == -400
    assert client.patch(f"/api/transactions/{first}", json={"hidden": True}).status_code == 200
    assert client.put(f"/api/transactions/{second}/refund", json=target).status_code == 400
    choices = client.get(f"/api/transactions/{second}/refund-suggestions?include_all=true").json()[
        "rows"
    ]
    assert [p["uid"] for row in choices if row["id"] == purchase for p in row["splits"]] == [
        parts[1]["uid"]
    ]
    target["partUid"] = parts[1]["uid"]
    assert client.put(f"/api/transactions/{second}/refund", json=target).status_code == 200
    assert api.tx_by(second).category_id == two
    assert client.delete(link).status_code == 200
    assert client.delete(f"/api/transactions/{second}/refund").status_code == 200
    assert client.put(url, json={"parts": []}).status_code == 200


def test_transaction_page_limit(client: TestClient) -> None:
    assert client.get("/api/transactions?limit=5000").status_code == 200
    assert client.get("/api/transactions?limit=5001").status_code == 422


def test_binary_ledger_page(api: Api, client: TestClient) -> None:
    api.tx("2026-01-01", -125)
    media = "application/vnd.monori.ledger"
    url = "/api/transactions?limit=1"
    response = client.get(url, headers={"Accept": media})
    assert response.status_code == 200
    assert response.headers["content-type"] == media
    assert response.headers["cache-control"] == "private, no-store"
    assert "Accept" in response.headers["vary"]
    assert response.content.startswith(b"MFKL\x02\x01\x01")
    empty = client.get(url + "&offset=1", headers={"Accept": media})
    assert empty.content == b"MFKL\x02\x01\x00"
    conditional = {"Accept": media, "If-None-Match": response.headers["etag"]}
    unchanged = client.get(url, headers=conditional)
    assert unchanged.status_code == 304
    assert unchanged.content == b""
    api.tx("2026-01-02", -126)
    changed = client.get(url, headers=conditional)
    assert changed.status_code == 200
    assert changed.headers["etag"] != response.headers["etag"]
    assert client.get(url).json()["total"] == 2


def test_ledger_delta_requires_an_exact_retained_base(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transactions, "_BASES", {})
    url = "/api/transactions?limit=100"
    headers = {"Accept": "application/vnd.monori.ledger", "X-Monori-Delta": "1"}
    api.tx("2026-01-01", -125)
    base = client.get(url, headers=headers)
    headers["If-None-Match"] = base.headers["etag"]
    api.tx("2026-01-02", -126)
    monkeypatch.setattr(transactions, "_BASE_BYTES", len(base.content) * 2)
    patch = client.get(url, headers=headers)
    assert patch.headers["content-type"] == "application/vnd.monori.delta"
    assert patch.content.startswith(b"MFKD\x02")
    full = client.get(url, headers=headers)
    assert full.headers["content-type"] == headers["Accept"]
    assert patch.headers["x-monori-target"] == full.headers["etag"]
    assert len(patch.content) < len(full.content)


def test_ledger_revision_fences_same_count_writes(api: Api, client: TestClient) -> None:
    tx_id = api.tx("2026-03-01", -125)
    seed = {"Accept": "application/vnd.monori.snapshot"}
    page = {"Accept": "application/vnd.monori.ledger"}
    url = "/api/transactions?limit=1"
    header = "X-Monori-Ledger"
    original = client.get("/api/snapshot?light=1&limit=1", headers=seed).headers[header]
    first = client.get(url, headers=page)
    assert first.headers[header] == original
    db = conn()
    try:
        db.execute("UPDATE transactions SET comment='temporary' WHERE id=?", (tx_id,))
        db.rollback()
        assert client.get(url, headers=page).headers[header] == original
        db.execute("UPDATE transactions SET comment='committed' WHERE id=?", (tx_id,))
        db.commit()
        changed = client.get(url, headers=page)
        assert changed.headers[header] != original
        assert changed.content != first.content
        db.execute("UPDATE accounts SET name='Updated' WHERE id=?", (api.default_account(),))
        db.commit()
        unchanged = client.get(url, headers={**page, "If-None-Match": changed.headers["etag"]})
        assert unchanged.status_code == 304
        assert unchanged.headers[header] != changed.headers[header]
    finally:
        db.close()


def test_ledger_tag_skips_hydration_only_for_the_exact_revision_and_window(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transactions, "_PAGE_TAGS", {})
    monkeypatch.setattr(transactions, "_TAG_LIMIT", 1)
    tx_id = api.tx("2026-03-01", -125)
    url = "/api/transactions?limit=1"
    media = {"Accept": "application/vnd.monori.ledger"}
    first = client.get(url, headers=media)
    conditional = {**media, "If-None-Match": first.headers["etag"]}
    with monkeypatch.context() as patch:
        patch.setattr(
            transactions, "serialize_transactions", lambda *_: pytest.fail("rehydrated page")
        )
        cached = client.get(url, headers=conditional)
        assert cached.status_code == 304
        assert cached.headers["x-monori-ledger"] == first.headers["x-monori-ledger"]
    assert client.get(url + "&hidden=true", headers=conditional).status_code == 200
    assert client.get(url + "&offset=1", headers=conditional).status_code == 200
    assert client.get(url, headers=conditional).status_code == 304
    db = conn()
    try:
        db.execute("UPDATE transactions SET amount=-126 WHERE id=?", (tx_id,))
        db.commit()
    finally:
        db.close()
    assert client.get(url, headers=conditional).status_code == 200


def test_ledger_seek_preserves_tied_dates_and_invalidates_after_edit(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transactions, "_PAGE_TAGS", {})
    for i in range(5):
        api.tx("2026-03-01", -125 - i)
    media = {"Accept": "application/vnd.monori.ledger"}
    url = "/api/transactions?limit=2&offset="
    expected = client.get(url + "2", headers=media)
    client.get(url + "0", headers=media)
    with monkeypatch.context() as patch:
        patch.setattr(transactions, "_read_page", lambda *_: pytest.fail("repeated deep offset"))
        assert client.get(url + "2", headers=media).content == expected.content
        assert client.get(url + "4", headers=media).content.startswith(b"MFKL\x02\x05\x01")
    api.tx("2026-03-02", -500)
    assert client.get(url + "2", headers=media).content != expected.content


def test_ledger_revision_is_private_and_tracks_both_sides_of_reassignment(
    api: Api, client: TestClient
) -> None:
    tx_id = api.tx("2026-03-01", -125)
    headers = {"Accept": "application/vnd.monori.ledger"}
    owner = dict(client.headers)
    first = client.get("/api/transactions", headers=headers)
    other = login_as(client, "another@example.com")
    client.headers.update(other)
    account = api.default_account()
    api.tx("2026-03-02", -126)
    second = client.get(
        "/api/transactions", headers={**headers, "If-None-Match": first.headers["etag"]}
    )
    assert second.status_code == 200
    client.headers.update(owner)
    header = "X-Monori-Ledger"
    assert client.get("/api/transactions", headers=headers).headers[header] == first.headers[header]
    db = conn()
    try:
        db.execute("UPDATE transactions SET account_id=? WHERE id=?", (account, tx_id))
        db.commit()
    finally:
        db.close()
    assert client.get("/api/transactions", headers=headers).headers[header] != first.headers[header]
    client.headers.update(other)
    assert (
        client.get("/api/transactions", headers=headers).headers[header] != second.headers[header]
    )


def test_missing_transaction_count_is_not_an_empty_ledger(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = Mock()
    connection.execute.return_value.fetchone.return_value = None
    monkeypatch.setattr(transactions, "conn", lambda: connection)
    with pytest.raises(RuntimeError, match="transaction count query returned no row"):
        client.get("/api/transactions")
    connection.close.assert_called_once_with()


def test_refund_extraction_preserves_the_original_reporting_total(
    api: Api, client: TestClient
) -> None:
    salary = api.category("Salary", api.group("Income", "income"))
    db = conn()
    try:
        store_rates(db, "2026-01-03", {"USD": 80.5}, source="manual")
        db.commit()
    finally:
        db.close()
    purchase = api.tx("2026-01-03", -1, TransactionOptions(currency="USD"))
    credit = api.tx("2026-01-04", 2, TransactionOptions(currency="USD"))
    url = f"/api/transactions/{credit}"
    parts = [{"categoryId": salary, "amount": 1} for _ in range(2)]
    saved = client.put(f"{url}/splits", json={"parts": parts}).json()["splits"]
    body = {"originalId": purchase, "sourceUid": saved[0]["uid"], "sourceAmount": 1}
    response = client.put(f"{url}/refund", json=body)
    assert response.status_code == 200, response.text
    (refund_id,) = api.tx_by(purchase).refund_ids
    refund = api.tx_by(refund_id)
    assert refund.currency == "USD"
    assert refund.base_amount == 80
    assert api.tx_by(credit).base_amount == 81


def test_refund_one_income_part(api: Api, client: TestClient) -> None:
    """Only the selected amount counts against the purchase."""
    salary = api.category("Salary", api.group("Income", "income"))
    purchase = api.tx("2026-01-03", -400)
    credit = api.tx("2026-01-04", 1000, TransactionOptions(comment="parent", description="Shop"))
    url = f"/api/transactions/{credit}"
    parts = [{"categoryId": salary, "amount": n, "comment": str(n)} for n in (400, 600)]
    saved = client.put(f"{url}/splits", json={"parts": parts}).json()["splits"]
    uid = saved[0]["uid"]
    rows = client.get(f"{url}/refund-suggestions?source_uid={uid}").json()["rows"]
    assert purchase in [row["id"] for row in rows]
    body = {"originalId": purchase, "sourceUid": uid, "sourceAmount": 400}
    assert (
        client.put(f"{url}/refund", json={"originalId": purchase, "sourceAmount": 400}).status_code
        == 400
    )
    assert (
        client.put(f"{url}/refund", json={"originalId": purchase, "sourceUid": uid}).status_code
        == 409
    )
    db = conn()
    try:
        db.execute("UPDATE transactions SET amount=1001 WHERE id=?", (credit,))
        db.commit()
        assert client.put(f"{url}/refund", json=body).status_code == 409
        db.execute("UPDATE transactions SET amount=1000 WHERE id=?", (credit,))
        db.commit()
    finally:
        db.close()
    too_small = api.tx("2026-01-02", -399)
    assert client.put(f"{url}/refund", json={**body, "originalId": too_small}).status_code == 400
    assert api.tx_by(credit).amount == 1000
    assert client.put(f"{url}/refund", json=body).status_code == 200
    remainder = api.tx_by(credit)
    assert remainder.amount == 600
    assert remainder.comment == "parent\n600"
    assert remainder.category_id == salary
    assert not remainder.splits
    (refund_id,) = api.tx_by(purchase).refund_ids
    extracted = api.tx_by(refund_id)
    assert extracted.amount == 400
    assert extracted.comment == "400"
    assert extracted.description == "Shop"
    assert extracted.account_id == remainder.account_id
    assert extracted.date == remainder.date
    assert client.put(f"{url}/refund", json=body).status_code == 409


def test_split_refund_preserves_other_allocations(api: Api, client: TestClient) -> None:
    """A stale amount cannot extract a different credit."""
    salary = api.category("Salary", api.group("Income", "income"))
    food = api.category("Food", api.group("Expenses"))
    purchase = api.tx("2026-01-03", -400, TransactionOptions(category_id=food))
    credit = api.tx("2026-01-04", 1000)
    url = f"/api/transactions/{credit}"
    parts = [{"categoryId": salary, "amount": n} for n in (100, 400, 500)]
    saved = client.put(f"{url}/splits", json={"parts": parts}).json()["splits"]
    body = {"originalId": purchase, "sourceUid": saved[1]["uid"], "sourceAmount": 399}
    assert client.put(f"{url}/refund", json=body).status_code == 409
    body["sourceAmount"] = 400
    assert client.put(f"{url}/refund", json=body).status_code == 200
    assert [p.amount for p in api.tx_by(credit).splits] == [100, 500]
    (refund_id,) = api.tx_by(purchase).refund_ids
    assert api.tx_by(refund_id).category_id == food
