# Copyright (c) 2026
import pytest
from fastapi.testclient import TestClient

from monori.server.tests.conftest import Api

pytestmark = pytest.mark.integration


def test_budget_put_upsert_and_delete(api: Api, client: TestClient) -> None:
    g = api.group("Expenses")
    a = api.category("A", g)
    client.put("/api/budgets", json={"categoryId": a, "year": 2026, "month": 1, "amount": 1000})
    client.put("/api/budgets", json={"categoryId": a, "year": 2026, "month": 1, "amount": 1500})
    budgets = api.snapshot().budgets
    assert len(budgets) == 1
    assert budgets[0].amount == 1500
    client.put("/api/budgets", json={"categoryId": a, "year": 2026, "month": 1, "amount": 0})
    assert api.snapshot().budgets == []
    r = client.put("/api/budgets", json={"categoryId": a, "year": 2026, "month": 13, "amount": 5})
    assert r.status_code == 422


def test_budget_bulk_and_copy_overwrites(api: Api, client: TestClient) -> None:
    g = api.group("Expenses")
    a = api.category("A", g)
    b = api.category("B", g)
    client.post(
        "/api/budgets/bulk",
        json={
            "cells": [
                {"categoryId": a, "year": 2026, "month": 1, "amount": 1000},
                {"categoryId": b, "year": 2026, "month": 1, "amount": 2000},
                {"categoryId": a, "year": 2026, "month": 1, "amount": 0},
            ],
        },
    )
    jan = [budget for budget in api.snapshot().budgets if budget.month == 1]
    assert {budget.category_id for budget in jan} == {b}

    client.put("/api/budgets", json={"categoryId": a, "year": 2026, "month": 2, "amount": 777})
    copy = client.post(
        "/api/budgets/copy",
        json={"fromYear": 2026, "toYear": 2026, "fromMonth": 1, "toMonth": 2},
    )
    assert copy.json()["copied"] == 1
    feb = [budget for budget in api.snapshot().budgets if budget.month == 2]
    assert len(feb) == 1
    assert feb[0].category_id == b
    assert feb[0].amount == 2000

    year_copy = client.post("/api/budgets/copy", json={"fromYear": 2026, "toYear": 2027})
    assert year_copy.json()["copied"] == 2
    assert year_copy.json()["budgets"] == [
        {"categoryId": b, "year": 2027, "month": 1, "amount": 2000},
        {"categoryId": b, "year": 2027, "month": 2, "amount": 2000},
    ]
    assert len([budget for budget in api.snapshot().budgets if budget.year == 2027]) == 2


def test_budget_copy_validation_and_empty_source(api: Api, client: TestClient) -> None:
    assert (
        client.post(
            "/api/budgets/copy",
            json={"fromYear": 2026, "toYear": 2027, "fromMonth": 1},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/budgets/copy",
            json={"fromYear": 2026, "toYear": 2027, "toMonth": 1},
        ).status_code
        == 400
    )

    g = api.group("Expenses")
    a = api.category("A", g)
    client.put("/api/budgets", json={"categoryId": a, "year": 2027, "month": 1, "amount": 500})
    empty = client.post(
        "/api/budgets/copy",
        json={"fromYear": 2026, "toYear": 2027, "fromMonth": 1, "toMonth": 1},
    )
    assert empty.json() == {"copied": 0, "budgets": []}
    assert api.snapshot().budgets == []


def test_budget_rejects_unknown_category(client: TestClient) -> None:
    r = client.put(
        "/api/budgets",
        json={"categoryId": 999, "year": 2026, "month": 1, "amount": 100},
    )
    assert r.status_code == 400
    assert r.json()["detail"] == "unknown category"


def test_stale_assignment_rejects_the_entire_batch(api: Api, client: TestClient) -> None:
    category = api.category("Food", api.group("Expenses"))
    cell = {"categoryId": category, "year": 2026, "month": 1, "amount": 700, "expectedAmount": 0}
    assert client.put("/api/budgets", json=cell).status_code == 200
    stale = {**cell, "amount": 500}
    assert client.put("/api/budgets", json=stale).status_code == 409
    edits = [{**cell, "month": 2}, stale]
    assert client.post("/api/budgets/bulk", json={"cells": edits}).status_code == 409
    assert [(b.month, b.amount) for b in api.snapshot().budgets] == [(1, 700)]
    assert client.put("/api/budgets", json={**stale, "expectedAmount": 700}).status_code == 200


@pytest.mark.parametrize(
    "bad", [{"fromMonth": 13}, {"toMonth": 0}, {"fromYear": 999}, {"toYear": 10000}]
)
def test_invalid_copy_preserves_destination(
    api: Api, client: TestClient, bad: dict[str, int]
) -> None:
    category = api.category("A", api.group("G"))
    cell = {"categoryId": category, "month": 1, "year": 2026, "amount": 123}
    assert client.put("/api/budgets", json=cell).status_code == 200
    before = api.snapshot().budgets
    body = {"fromYear": 2025, "toYear": 2026, "fromMonth": 1, "toMonth": 1, **bad}
    assert client.post("/api/budgets/copy", json=body).status_code == 422
    invalid = {**cell, "year": 20260}
    assert client.put("/api/budgets", json=invalid).status_code == 422
    assert (
        client.post(
            "/api/budgets/bulk", json={"cells": [{**cell, "amount": 0}, invalid]}
        ).status_code
        == 422
    )
    assert api.snapshot().budgets == before
