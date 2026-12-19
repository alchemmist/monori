# Copyright (c) 2026
"""Exercise competing HTTP requests against independent ledger transactions."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from monori.server.tests.conftest import Api

pytestmark = pytest.mark.integration


def _race(write: Callable[[int], int]) -> list[int]:
    start = Barrier(2, timeout=10)

    def attempt(index: int) -> int:
        start.wait()
        return write(index)

    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(attempt, (0, 1)))


def test_concurrent_assignments_commit_only_the_winning_batch(api: Api, client: TestClient) -> None:
    category = api.category("Food", api.group("Expenses"))
    cell = {"categoryId": category, "year": 2026, "expectedAmount": 0}

    def assign(index: int) -> int:
        # The losing request must roll back its uncontested edit, too.
        edits = [{**cell, "month": month, "amount": 100 + index} for month in (2 + index, 1)]
        return client.post("/api/budgets/bulk", json={"cells": edits}).status_code

    results = _race(assign)
    assert sorted(results) == [200, 409]
    winner = results.index(200)
    assert sorted((b.month, b.amount) for b in api.snapshot().budgets) == [
        (1, 100 + winner),
        (2 + winner, 100 + winner),
    ]


def test_concurrent_credits_cannot_overdraw_one_split_part(api: Api, client: TestClient) -> None:
    group = api.group("Shopping")
    first, second = api.category("Food", group), api.category("Supplies", group)
    purchase = api.tx("2026-03-01", -1000)
    credit_ids = [api.tx("2026-03-02", 300), api.tx("2026-03-03", 250)]
    parts = [{"categoryId": first, "amount": -400}, {"categoryId": second, "amount": -600}]
    response = client.put(f"/api/transactions/{purchase}/splits", json={"parts": parts})
    target = response.json()["splits"][0]["uid"]

    def link(index: int) -> int:
        return client.put(
            f"/api/transactions/{credit_ids[index]}/refund",
            json={"originalId": purchase, "partUid": target},
        ).status_code

    results = _race(link)
    assert sorted(results) == [200, 400]
    winner, loser = (api.tx_by(credit_ids[results.index(status)]) for status in (200, 400))
    assert winner.refund_part_id == target
    assert winner.category_id == first
    assert loser.refund_of_id is None
    assert loser.refund_part_id is None
    assert loser.category_id is None
    assert api.tx_by(purchase).refund_ids == [winner.id]


def test_concurrent_reconciliations_post_one_adjustment(api: Api, client: TestClient) -> None:
    account = api.default_account()
    url = f"/api/accounts/{account}/reconcile"

    def reconcile(_index: int) -> int:
        response = client.post(url, json={"actualBalance": 900})
        assert response.status_code == 200
        return int(response.json()["delta"])

    assert sorted(_race(reconcile)) == [0, 900]
    events = client.get(f"{url}s").json()
    assert sorted(event["delta"] for event in events) == [0, 900]
    assert len([event for event in events if event["adjustmentTxId"] is not None]) == 1
    assert reconcile(0) == 0


def test_competing_part_replacement_and_refund_never_retarget(api: Api, client: TestClient) -> None:
    group = api.group("Shopping")
    first, second = api.category("Food", group), api.category("Supplies", group)
    purchase = api.tx("2026-03-01", -1000)
    credit = api.tx("2026-03-02", 350)
    url = f"/api/transactions/{purchase}/splits"
    parts = [{"categoryId": first, "amount": -400}, {"categoryId": second, "amount": -600}]
    target = client.put(url, json={"parts": parts}).json()["splits"][0]["uid"]

    def write(index: int) -> int:
        if index == 0:
            # A legacy editor submits no identities, replacing even identical allocations.
            return client.put(url, json={"parts": parts}).status_code
        return client.put(
            f"/api/transactions/{credit}/refund", json={"originalId": purchase, "partUid": target}
        ).status_code

    results = _race(write)
    assert sorted(results) == [200, 409]
    retained = results[1] == 200
    assert (api.tx_by(purchase).splits[0].uid == target) is retained
    assert api.tx_by(credit).refund_part_id == (target if retained else None)
    assert api.tx_by(credit).category_id == (first if retained else None)
