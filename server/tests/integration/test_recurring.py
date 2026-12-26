# Copyright (c) 2026
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from monori.server.app.routers import recurring
from monori.server.tests.conftest import Api


def today() -> date:
    return datetime.now(UTC).date()


def rent_schedule(api: Api) -> dict[str, str | int | bool]:
    return {
        "accountId": api.default_account(),
        "categoryId": api.category("Rent", api.group("Expenses")),
        "amount": -100_000,
        "payee": "Landlord",
        "description": "Apartment rent",
        "startDate": today().isoformat(),
        "frequency": "monthly",
        "autoCreate": True,
    }


def test_materialize_once(api: Api, client: TestClient) -> None:
    body = rent_schedule(api)
    assert client.post("/api/recurring", json=body).status_code == 200
    first = client.get("/api/recurring").json()
    assert client.get("/api/recurring").json()["createdTransactionIds"] == []
    (tx_id,) = first["createdTransactionIds"]
    tx = api.tx_by(tx_id)
    assert tx.amount == -100_000
    assert tx.category_id == body["categoryId"]
    assert tx.description == "Landlord"
    assert tx.comment == "Apartment rent"
    assert tx.source == "recurring"


def test_bank_import_reconciles_materialized_occurrence(api: Api, client: TestClient) -> None:
    body = rent_schedule(api)
    client.post("/api/recurring", json=body)
    synthetic_id = client.get("/api/recurring").json()["createdTransactionIds"][0]
    imported = client.post(
        "/api/import/commit",
        json={
            "accountId": body["accountId"],
            "rows": [
                {
                    "date": f"{today()}T09:34:12",
                    "amount": -100_000,
                    "description": "ARENDA KVARTIRY / SBP",
                    "bank_category": "Housing",
                    "mcc": "",
                    "currency": "RUB",
                }
            ],
        },
    )
    assert imported.status_code == 200
    assert imported.json()["inserted"] == 1
    tx = api.tx_by(synthetic_id)
    assert tx.description == "ARENDA KVARTIRY / SBP"
    assert tx.source == "import"
    assert tx.category_id == body["categoryId"]
    assert client.get("/api/transactions").json()["total"] == 1


def test_validate_and_delete(api: Api, client: TestClient) -> None:
    body = rent_schedule(api)
    for invalid in (
        {"amount": 100},
        {"accountId": 99999},
        {"categoryId": 99999},
        {"endDate": "2000-01-01"},
    ):
        assert client.post("/api/recurring", json={**body, **invalid}).status_code == 400
    created = client.post("/api/recurring", json=body)
    url = f"/api/recurring/{created.json()['id']}"
    assert client.delete(url).status_code == 200
    assert client.delete(url).status_code == 404
    assert client.put(url, json=body).status_code == 404


def test_edit_preserves_history_and_reschedules_payments(api: Api, client: TestClient) -> None:
    body = rent_schedule(api)
    url = f"/api/recurring/{client.post('/api/recurring', json=body).json()['id']}"
    original = client.get("/api/recurring").json()
    changed = {**body, "amount": -700}
    assert client.put(url, json=changed).status_code == 200
    result = client.get("/api/recurring").json()
    assert result["createdTransactionIds"] == []
    assert result["rows"][0]["amount"] == -700
    assert result["rows"][0]["nextDate"] == original["rows"][0]["nextDate"]
    assert api.tx_by(original["createdTransactionIds"][0]).amount == -100_000
    yesterday = (today() - timedelta(days=1)).isoformat()
    assert client.put(url, json={**changed, "startDate": yesterday}).status_code == 400
    next_date = (today() + timedelta(days=2)).isoformat()
    assert client.put(url, json={**changed, "startDate": next_date}).status_code == 200
    for interval in (1, 2):
        edited = {**changed, "startDate": next_date, "interval": interval, "payee": "New landlord"}
        assert client.put(url, json=edited).status_code == 200
        assert client.get("/api/recurring").json()["rows"][0]["nextDate"] == next_date


def test_interval_edit_uses_original_day_after_short_month(api: Api, client: TestClient) -> None:
    body = {**rent_schedule(api), "startDate": "2024-01-30", "endDate": "2024-02-29"}
    url = f"/api/recurring/{client.post('/api/recurring', json=body).json()['id']}"
    assert len(client.get("/api/recurring").json()["createdTransactionIds"]) == 2
    changed = {**body, "interval": 3, "endDate": "2024-05-30"}
    assert client.put(url, json=changed).status_code == 200
    result = client.get("/api/recurring").json()
    assert len(result["createdTransactionIds"]) == 1
    assert result["rows"][0]["nextDate"] == "2024-08-30"
    assert not result["rows"][0]["active"]


def test_manual_schedule_reminds_once(api: Api, client: TestClient) -> None:
    body = {**rent_schedule(api), "autoCreate": False, "endDate": today().isoformat()}
    created = client.post("/api/recurring", json=body)
    first = client.get("/api/recurring").json()
    assert first["createdTransactionIds"] == []
    assert first["dueReminderIds"] == [created.json()["id"]]
    assert not first["rows"][0]["active"]
    assert client.get("/api/recurring").json()["dueReminderIds"] == []


def test_month_end_anchor() -> None:
    anchor = date(2025, 1, 31)
    due = recurring.advance(anchor, "monthly", 1, anchor=anchor)
    assert due == date(2025, 2, 28)
    assert recurring.advance(due, "monthly", 1, anchor=anchor) == date(2025, 3, 31)
    assert recurring.advance(due, "weekly", 2, anchor=anchor) == date(2025, 3, 14)
    assert recurring.advance(due, "yearly", 3, anchor=anchor) == date(2028, 2, 29)


def test_materialization_caps_backlog_per_request(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recurring, "MAX_MATERIALIZED_OCCURRENCES", 2)
    body = {
        **rent_schedule(api),
        "frequency": "daily",
        "startDate": (today() - timedelta(days=3)).isoformat(),
        "endDate": today().isoformat(),
    }
    assert client.post("/api/recurring", json=body).status_code == 200
    first = client.get("/api/recurring").json()
    second = client.get("/api/recurring").json()
    assert len(first["createdTransactionIds"]) == 2
    assert first["materializationTruncated"] is True
    assert len(second["createdTransactionIds"]) == 2
    assert second["materializationTruncated"] is False
    assert first["rows"][0]["active"] is True
    assert first["rows"][0]["nextDate"] == (today() - timedelta(days=1)).isoformat()
    assert second["rows"][0]["active"] is False
    assert second["rows"][0]["nextDate"] == (today() + timedelta(days=1)).isoformat()
    assert client.get("/api/recurring").json()["createdTransactionIds"] == []
