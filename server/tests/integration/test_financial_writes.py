# Copyright (c) 2026
"""Exercise competing HTTP requests against independent ledger transactions."""

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import monori_mfk
import pytest
from fastapi.testclient import TestClient

from monori.server.app.deps import conn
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


def test_merged_assignment_cannot_exceed_safe_money_range(api: Api, client: TestClient) -> None:
    group = api.group("Costs")
    first, second = api.category("First", group), api.category("Second", group)
    earlier = {"categoryId": first, "year": 2025, "month": 12, "amount": 500}
    assert client.put("/api/budgets", json=earlier).status_code == 200
    for category, amount in ((first, 2**53 - 1), (second, 1)):
        cell = {"categoryId": category, "year": 2026, "month": 1, "amount": amount}
        assert client.put("/api/budgets", json=cell).status_code == 200
    before = api.snapshot()
    result = client.post(f"/api/categories/{first}/merge", json={"into": second})
    assert result.status_code == 422
    assert api.snapshot() == before
    corrected = {"categoryId": first, "year": 2026, "month": 1, "amount": 200}
    assert client.put("/api/budgets", json=corrected).status_code == 200
    assert client.post(f"/api/categories/{first}/merge", json={"into": second}).status_code == 200
    assert sorted((b.category_id, b.year, b.month, b.amount) for b in api.snapshot().budgets) == [
        (second, 2025, 12, 500),
        (second, 2026, 1, 201),
    ]


def test_unbalanced_transfer_does_not_produce_workbook_totals(api: Api, client: TestClient) -> None:
    other = api.account("Savings")
    transfer = api.transfer(api.default_account(), other, 500)
    with closing(conn()) as db:
        db.execute(
            "UPDATE transactions SET amount=501 WHERE transfer_id=? AND amount>0", (transfer,)
        )
        db.commit()
    result = client.get("/api/export/xlsx")
    assert result.status_code == 422
    assert result.json()["detail"] == "transfer_mismatch"


def test_wrong_purchase_part_cannot_be_replayed(api: Api, client: TestClient) -> None:
    group = api.group("Costs")
    first, second = api.category("First", group), api.category("Second", group)
    purchase = api.tx("2026-03-01", -500)
    other = api.tx("2026-03-01", -600)
    refund = api.tx("2026-03-02", 100)
    parts = [{"categoryId": first, "amount": -200}, {"categoryId": second, "amount": -400}]
    target = client.put(f"/api/transactions/{other}/splits", json={"parts": parts}).json()[
        "splits"
    ][0]["uid"]
    with closing(conn()) as db:
        db.execute(
            "INSERT INTO refund_links (refund_tx_id,original_tx_id,part_uid) VALUES (?,?,?)",
            (refund, purchase, target),
        )
        db.commit()
    assert client.patch(f"/api/transactions/{refund}", json={"amount": 120}).status_code == 409
    assert api.tx_by(refund).amount == 100


def test_native_diagnostics_abort_financial_operations(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    group = api.group("Costs")
    first, second = api.category("First", group), api.category("Second", group)
    account = api.default_account()
    credit = api.tx("2026-03-02", 100)
    calculate = monori_mfk.calculate

    def reject(payload: str) -> str:
        if "refund_keys" in payload:
            return calculate(payload)
        return '{"error":{"code":"overflow"}}'

    monkeypatch.setattr(monori_mfk, "calculate", reject)
    results = [
        client.post(f"/api/accounts/{account}/reconcile", json={"actualBalance": 500}),
        client.post(f"/api/categories/{first}/merge", json={"into": second}),
        client.get(f"/api/transactions/{credit}/refund-suggestions"),
    ]
    for result in results:
        assert result.status_code == 422
        assert result.json()["detail"] == "overflow"
    assert client.get(f"/api/accounts/{account}/reconciles").json() == []
    assert api.cat(first).name == "First"


def test_missing_native_delta_cannot_create_a_receipt(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    account = api.default_account()

    def missing_delta(_payload: str) -> str:
        return json.dumps({"value": {str(account): {"accepted": "0", "delta": None}}})

    monkeypatch.setattr(monori_mfk, "calculate", missing_delta)
    with pytest.raises(RuntimeError, match="missing reconciliation result"):
        client.post(f"/api/accounts/{account}/reconcile", json={"actualBalance": 500})
    assert client.get(f"/api/accounts/{account}/reconciles").json() == []


def test_failed_account_patch_releases_the_write_lock(api: Api, client: TestClient) -> None:
    account = api.default_account()
    assert client.patch("/api/accounts/999999", json={"name": "Absent"}).status_code == 404
    result = client.patch(f"/api/accounts/{account}", json={"name": "Renamed"})
    assert result.status_code == 200
    assert api.acct(account).name == "Renamed"
