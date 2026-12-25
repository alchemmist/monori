# Copyright (c) 2026
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from monori.server.app import db
from monori.server.app.db_records import CategoryOwnershipRecord
from monori.server.app.routers import categories as categories_router
from monori.server.tests.conftest import Api, TransactionOptions

pytestmark = pytest.mark.integration


def test_category_create_sort_and_conflicts(api: Api, client: TestClient) -> None:
    g = api.group("Expenses")
    a = api.category("A", g)
    b = api.category("B", g)
    assert [category.sort for category in api.snapshot().categories] == [1, 2]
    assert client.post("/api/categories", json={"name": "A", "groupId": g}).status_code == 409
    assert client.post("/api/categories", json={"name": "X", "groupId": 999}).status_code == 400
    assert client.post("/api/categories", json={"name": "", "groupId": g}).status_code == 422
    assert a != b


def test_category_patch_move_group_and_name(api: Api, client: TestClient) -> None:
    g1 = api.group("Expenses", "expense")
    g2 = api.group("Income", "income")
    a = api.category("A", g1)
    api.category("B", g1)
    assert client.patch(f"/api/categories/{a}", json={"name": "A"}).status_code == 200
    assert client.patch(f"/api/categories/{a}", json={"groupId": g2}).status_code == 200
    assert api.cat(a).group_id == g2
    assert client.patch(f"/api/categories/{a}", json={"groupId": 999}).status_code == 400
    assert client.patch(f"/api/categories/{a}", json={"name": "B"}).status_code == 200
    api.category("Taken", g2)
    assert client.patch(f"/api/categories/{a}", json={"name": "Taken"}).status_code == 409
    assert api.cat(a).name == "B"
    assert client.patch("/api/categories/999", json={"name": "z"}).status_code == 404
    assert client.patch(f"/api/categories/{a}", json={"keywords": "x|y"}).status_code == 200
    assert api.cat(a).keywords == "x|y"


def test_category_constraints_win_preflight_races(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    group = api.group("Expenses")
    first = api.category("First", group)
    api.category("Taken", group)
    monkeypatch.setattr(categories_router, "_name_taken", lambda *_args, **_kwargs: False)

    response = client.post("/api/categories", json={"name": "Taken", "groupId": group})
    assert response.status_code == 409
    assert client.patch(f"/api/categories/{first}", json={"name": "Taken"}).status_code == 409
    categories = [category for category in api.snapshot().categories if category.group_id == group]
    assert [category.name for category in categories] == ["First", "Taken"]


def test_category_move_rejects_a_duplicate_name(api: Api, client: TestClient) -> None:
    source = api.group("Source")
    target = api.group("Target")
    category = api.category("Taken", source)
    api.category("Taken", target)

    assert client.patch(f"/api/categories/{category}", json={"groupId": target}).status_code == 409
    assert api.cat(category).group_id == source


@pytest.mark.parametrize("patch_kind", ["name", "group"])
def test_category_patch_rejects_a_row_removed_after_ownership_check(
    api: Api,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    patch_kind: str,
) -> None:
    source = api.group("Source")
    target = api.group("Target")
    patch = {"name": "Renamed"} if patch_kind == "name" else {"groupId": target}
    category = api.category("Category", source)
    original = vars(categories_router)["_owned_category"]

    def remove_after_lookup(
        c: sqlite3.Connection, cat_id: int, uid: int
    ) -> CategoryOwnershipRecord | None:
        record = original(c, cat_id, uid)
        c.execute("DELETE FROM categories WHERE id=?", (cat_id,))
        return record

    monkeypatch.setattr(categories_router, "_owned_category", remove_after_lookup)

    assert client.patch(f"/api/categories/{category}", json=patch).status_code == 404


def test_category_reorder_and_archive_roundtrip(api: Api, client: TestClient) -> None:
    g = api.group("Expenses")
    a = api.category("A", g)
    b = api.category("B", g)
    assert client.post("/api/categories/reorder", json={"ids": [b, a]}).status_code == 200
    assert [category.id for category in api.snapshot().categories] == [b, a]
    assert client.post("/api/categories/reorder", json={"ids": [a]}).status_code == 400

    assert client.patch(f"/api/categories/{a}", json={"archived": True}).status_code == 200
    assert api.cat(a).archived is True
    client.patch(f"/api/categories/{a}", json={"archived": False})
    assert api.cat(a).archived is False


def test_category_delete_never_reassigns(api: Api, client: TestClient) -> None:

    g = api.group("Expenses")
    a = api.category("A", g)
    b = api.category("B", g)
    tx = api.tx("2026-01-01T00:00:00", -500, TransactionOptions(category_id=a))
    client.put("/api/budgets", json={"categoryId": a, "year": 2026, "month": 1, "amount": 1000})
    client.put("/api/budgets", json={"categoryId": b, "year": 2026, "month": 1, "amount": 2000})

    assert client.delete(f"/api/categories/{a}?reassignTo={b}").status_code == 200
    snap = api.snapshot()
    assert api.tx_by(tx).category_id is None
    assert {budget.category_id: budget.amount for budget in snap.budgets} == {b: 2000}


def test_category_delete_without_reassign_uncategorizes(api: Api, client: TestClient) -> None:
    g = api.group("Expenses")
    a = api.category("A", g)
    tx = api.tx("2026-01-01T00:00:00", -500, TransactionOptions(category_id=a))
    assert client.delete(f"/api/categories/{a}").status_code == 200
    assert api.tx_by(tx).category_id is None
    assert client.delete("/api/categories/999").status_code == 404


def _link_categorized_pair(api: Api, client: TestClient, expense: int, income: int) -> str:
    outgoing = api.tx("2026-01-01", -500, TransactionOptions(category_id=expense))
    incoming = api.tx(
        "2026-01-01", 500, TransactionOptions(account_id=api.account("Vault"), category_id=income)
    )
    pair = {"outTxId": outgoing, "inTxId": incoming}
    assert client.post("/api/transfers/link", json=pair).status_code == 200
    return api.snapshot().transfers[0].id


@pytest.mark.parametrize("kind", ["expense", "income"])
def test_category_delete_clears_saved_transfer_category_before_id_reuse(
    api: Api, client: TestClient, kind: str
) -> None:
    group = api.group("To delete", kind)
    other = api.category("Keep", api.group("Other", "income" if kind == "expense" else "expense"))
    deleted = api.category("Delete", group)
    expense, income = (deleted, other) if kind == "expense" else (other, deleted)
    transfer = _link_categorized_pair(api, client, expense, income)

    assert client.delete(f"/api/categories/{deleted}").status_code == 200
    with closing(db.connect()) as c:
        saved = c.execute(
            "SELECT out_category_id, in_category_id FROM transfers WHERE id=?", (transfer,)
        ).fetchone()
        assert saved is not None
        assert tuple(saved) == ((None, other) if kind == "expense" else (other, None))
        is_sqlite = isinstance(c, sqlite3.Connection)

    replacement = api.category("Unrelated", group)
    if is_sqlite:
        assert replacement == deleted
    assert client.delete(f"/api/transfers/{transfer}").status_code == 200
    assert {tx.category_id for tx in api.snapshot().transactions} == {None, other}


def test_category_merge_retargets_both_saved_transfer_categories(
    api: Api, client: TestClient
) -> None:
    expenses = api.group("Expenses")
    incomes = api.group("Income", "income")
    expense = api.category("Food", expenses)
    income = api.category("Salary", incomes)
    transfer = _link_categorized_pair(api, client, expense, income)
    new_expense = api.category("Living", expenses)
    new_income = api.category("Pay", incomes)

    for source, target in [(expense, new_expense), (income, new_income)]:
        url = f"/api/categories/{source}/merge"
        assert client.post(url, json={"into": target}).status_code == 200
    assert all(tx.category_id is None for tx in api.snapshot().transactions)
    assert client.delete(f"/api/transfers/{transfer}").status_code == 200
    assert {tx.amount: tx.category_id for tx in api.snapshot().transactions} == {
        -500: new_expense,
        500: new_income,
    }


def test_saved_transfer_categories_cannot_change_direction(api: Api, client: TestClient) -> None:
    expenses = api.group("Expenses")
    incomes = api.group("Income", "income")
    expense = api.category("Food", expenses)
    income = api.category("Salary", incomes)
    transfer = _link_categorized_pair(api, client, expense, income)

    for category, group, opposite, kind in [
        (expense, expenses, incomes, "income"),
        (income, incomes, expenses, "expense"),
    ]:
        url = f"/api/categories/{category}"
        assert client.patch(url, json={"groupId": opposite}).status_code == 409
        assert client.patch(f"/api/groups/{group}", json={"kind": kind}).status_code == 409
    assert client.patch(f"/api/groups/{expenses}", json={"kind": "goal"}).status_code == 200
    move = {"groupId": api.group("Living")}
    assert client.patch(f"/api/categories/{expense}", json=move).status_code == 200
    assert client.delete(f"/api/transfers/{transfer}").status_code == 200
    assert {tx.amount: tx.category_id for tx in api.snapshot().transactions} == {
        -500: expense,
        500: income,
    }


def test_category_merge_moves_tx_and_unions_keywords(api: Api, client: TestClient) -> None:
    g = api.group("Expenses")
    src = api.category("Coffee", g, "cofix|STARBUCKS")
    dst = api.category("Cafe", g, "starbucks|shokoladnitsa")
    tx = api.tx("2026-01-01T00:00:00", -500, TransactionOptions(category_id=src))
    client.put("/api/budgets", json={"categoryId": src, "year": 2026, "month": 1, "amount": 900})
    client.put("/api/budgets", json={"categoryId": src, "year": 2026, "month": 2, "amount": 200})
    client.put("/api/budgets", json={"categoryId": dst, "year": 2026, "month": 1, "amount": 100})

    assert client.post(f"/api/categories/{src}/merge", json={"into": src}).status_code == 400
    assert client.post(f"/api/categories/{src}/merge", json={"into": 999}).status_code == 400
    assert client.post("/api/categories/999/merge", json={"into": dst}).status_code == 404

    assert client.post(f"/api/categories/{src}/merge", json={"into": dst}).status_code == 200
    snap = api.snapshot()
    assert [category.id for category in snap.categories] == [dst]
    assert api.tx_by(tx).category_id == dst
    assert api.cat(dst).keywords.split("|") == ["starbucks", "shokoladnitsa", "cofix"]

    assert sorted((budget.year, budget.month, budget.amount) for budget in snap.budgets) == [
        (2026, 1, 1000),
        (2026, 2, 200),
    ]
    assert {budget.category_id for budget in snap.budgets} == {dst}


def test_merge_across_income_and_expense_is_refused(api: Api, client: TestClient) -> None:

    salary = api.category("Salary", api.group("Income", kind="income"))
    rent = api.category("Rent", api.group("Fixed", kind="expense"))
    tx = api.tx("2026-01-01T00:00:00", 90000, TransactionOptions(category_id=salary))
    client.put("/api/budgets", json={"categoryId": salary, "year": 2026, "month": 1, "amount": 700})

    assert client.post(f"/api/categories/{salary}/merge", json={"into": rent}).status_code == 400
    assert client.post(f"/api/categories/{rent}/merge", json={"into": salary}).status_code == 400

    snap = api.snapshot()
    assert sorted(category.id for category in snap.categories) == sorted([salary, rent])
    assert api.tx_by(tx).category_id == salary
    assert [(budget.category_id, budget.amount) for budget in snap.budgets] == [(salary, 700)]


def test_merge_with_empty_keywords(api: Api, client: TestClient) -> None:
    g = api.group("Expenses")
    src = api.category("Src", g, "")
    dst = api.category("Dst", g, "coffee")
    client.post(f"/api/categories/{src}/merge", json={"into": dst})
    assert api.cat(dst).keywords == "coffee"

    src2 = api.category("Src2", g, "tea")
    dst2 = api.category("Dst2", g, "")
    client.post(f"/api/categories/{src2}/merge", json={"into": dst2})
    assert api.cat(dst2).keywords == "tea"


def test_keyword_history(api: Api, client: TestClient) -> None:
    group = api.group("Food")
    target = api.category("Fastfood", group, " cafe | |Теремок ")
    other = api.category("Other", group)
    url = f"/api/categories/{target}/keyword-history"
    empty = api.tx("2020-01-01", -100, TransactionOptions(description="Теремок Moscow".upper()))
    assigned = api.tx("2025-01-02", -200, TransactionOptions(description="Cafe", category_id=other))
    api.tx("2025-01-03", 100, TransactionOptions(description="Cafe"))
    api.tx("2025-01-04", -100, TransactionOptions(description="Market"))
    preview = client.post(url, json={}).json()
    assert preview == {
        "conflicts": [],
        "uncategorized": 1,
        "other": 1,
        "current": 0,
        "token": preview["token"],
    }
    assert api.tx_by(empty).category_id is None
    assert client.post(url, json={"token": preview["token"]}).json() == preview
    assert api.tx_by(empty).category_id == target
    assert client.post(url, json={"token": preview["token"], "overwrite": True}).status_code == 409
    assert api.tx_by(assigned).category_id == other
    fresh = client.post(url, json={}).json()
    assert fresh["current"] == 1
    assert client.post(url, json={"token": fresh["token"], "overwrite": True}).json() == fresh
    assert api.tx_by(assigned).category_id == target


def test_keyword_history_excludes_transfers_and_splits(api: Api, client: TestClient) -> None:
    group = api.group("Food")
    target = api.category("Fastfood", group, "Cafe")
    other = api.category("Other", group)
    split = api.tx("2025-01-02", -200, TransactionOptions(description="Cafe"))
    parts = [{"categoryId": cat, "amount": -100} for cat in (other, target)]
    assert client.put(f"/api/transactions/{split}/splits", json={"parts": parts}).status_code == 200
    outgoing = api.tx("2025-01-03", -200, TransactionOptions(description="Cafe"))
    incoming = api.tx("2025-01-03", 200, TransactionOptions(account_id=api.account("Vault")))
    pair = {"outTxId": outgoing, "inTxId": incoming}
    assert client.post("/api/transfers/link", json=pair).status_code == 200
    purchase = api.tx("2025-01-04", -300, TransactionOptions(description="Cafe", category_id=other))
    refund = api.tx("2025-01-05", 100, TransactionOptions(description="Cafe"))
    assert (
        client.put(f"/api/transactions/{refund}/refund", json={"originalId": purchase}).status_code
        == 200
    )
    preview = client.post(f"/api/categories/{target}/keyword-history", json={}).json()
    assert preview["uncategorized"] == preview["other"] == preview["current"] == 0


def test_history_uses_saved_keywords_after_edit(api: Api, client: TestClient) -> None:
    assert client.post("/api/categories/999/keyword-history", json={}).status_code == 404
    target = api.category("Food", api.group("Expenses"), " | ")
    url = f"/api/categories/{target}"
    history = f"{url}/keyword-history"
    tx = api.tx("2026-01-01", -100, TransactionOptions(description="Cafe"))
    empty = client.post(history, json={}).json()
    assert empty["uncategorized"] == 0
    assert client.patch(url, json={"keywords": "Shop|Cafe"}).status_code == 200
    saved = client.post(history, json={}).json()
    assert saved["uncategorized"] == 1
    assert client.post(history, json={}).json() == saved
    assert client.post(history, json={"token": saved["token"]}).json() == saved
    assert api.tx_by(tx).category_id == target


def test_history_conflicts_require_separate_permissions(api: Api, client: TestClient) -> None:
    group = api.group("Expenses")
    target = api.category("Fastfood", group, "Теремок")
    other = api.category("Restaurants", group, "Burger")
    api.category("Salary", api.group("Income", "income"), "Теремок")
    archived = api.category("Old", group, "Теремок")
    assert client.patch(f"/api/categories/{archived}", json={"archived": True}).status_code == 200
    desc = "Теремок в Бургерной"
    empty = api.tx("2020-03-01", -100, TransactionOptions(description=desc))
    assigned = api.tx("2025-03-02", -200, TransactionOptions(description=desc, category_id=other))
    current = api.tx("2025-03-03", -300, TransactionOptions(description=desc, category_id=target))
    safe = api.tx("2025-03-04", -400, TransactionOptions(description="Теремок"))
    url = f"/api/categories/{target}/keyword-history"
    old = client.post(url, json={}).json()
    assert old["conflicts"] == []
    rules = {"keywords": " Бургерной |Бургер".upper()}
    assert client.patch(f"/api/categories/{other}", json=rules).status_code == 200
    assert client.post(url, json={"token": old["token"]}).status_code == 409
    preview = client.post(url, json={}).json()
    assert preview["conflicts"] == [
        {"id": tx, "description": desc, "categories": ["Restaurants"], "categoryId": cat}
        for tx, cat in [(empty, None), (assigned, other), (current, target)]
    ]
    assert client.post(url, json={"token": preview["token"], "overwrite": True}).json() == preview
    assert api.tx_by(safe).category_id == target
    assert api.tx_by(empty).category_id is None
    assert api.tx_by(assigned).category_id == other
    fresh = client.post(url, json={}).json()
    assert (
        client.post(url, json={"token": fresh["token"], "includeConflicts": True}).json() == fresh
    )
    assert api.tx_by(empty).category_id == target
    assert api.tx_by(assigned).category_id == other
    latest = client.post(url, json={}).json()
    both = {"token": latest["token"], "includeConflicts": True, "overwrite": True}
    assert client.post(url, json=both).json() == latest
    assert api.tx_by(assigned).category_id == target
