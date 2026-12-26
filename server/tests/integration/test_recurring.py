# Copyright (c) 2026
import sqlite3
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from monori.server.app import db
from monori.server.app.pg_runtime import Record, record_factory
from monori.server.app.routers import recurring
from monori.server.tests.conftest import Api, login_as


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


@pytest.fixture(autouse=True)
def enable_recurring(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MONORI_RECURRING", "1")


@pytest.mark.parametrize("flag", [None, "0", "true"])
def test_disabled_recurring_preserves_due_schedules(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch, flag: str | None
) -> None:
    body = rent_schedule(api)
    path = "/api/recurring"
    payment = client.post(path, json=body).json()["id"]
    reminder = client.post(path, json={**body, "autoCreate": False}).json()["id"]
    with monkeypatch.context() as disabled:
        if flag is None:
            disabled.delenv("MONORI_RECURRING")
        else:
            disabled.setenv("MONORI_RECURRING", flag)
        response = client.get(path)
        assert response.status_code == 409
        assert response.json()["detail"] == "recurring payments are disabled"
        assert client.post(path, json=body).status_code == 409
        assert client.put(f"{path}/{payment}", json={**body, "amount": -1}).status_code == 409
        assert client.delete(f"{path}/{reminder}").status_code == 409
        assert client.delete(f"{path}/{reminder}/reminders/{today()}").status_code == 409
        assert api.snapshot().transactions == []

    result = client.get(path).json()
    assert result["dueReminders"] == [{"recurringId": reminder, "dueDate": body["startDate"]}]
    (tx_id,) = result["createdTransactionIds"]
    assert api.tx_by(tx_id).amount == body["amount"]


def test_schedule_guards_category_direction_before_first_payment(
    api: Api, client: TestClient
) -> None:
    body = rent_schedule(api)
    category = int(body["categoryId"])
    group = api.cat(category).group_id
    income = api.group("Income", "income")
    path = "/api/recurring"
    client.post(path, json=body).raise_for_status()
    client.post(path, json={**body, "categoryId": None, "amount": -5}).raise_for_status()
    assert client.patch(f"/api/categories/{category}", json={"groupId": income}).status_code == 409
    assert client.patch(f"/api/groups/{group}", json={"kind": "income"}).status_code == 409
    ids = client.get(path).json()["createdTransactionIds"]
    assert sorted(api.tx_by(tx).amount for tx in ids) == [-100_000, -5]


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
    assert tx.date == f"{body['startDate']}T12:00:00"


def test_recurring_round_trip_with_postgres_records(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = {**rent_schedule(api), "startDate": "2024-01-30", "endDate": "2024-02-29", "interval": 1}
    connect = db.connect

    def record(
        cursor: sqlite3.Cursor, values: tuple[int | float | str | bytes | None, ...]
    ) -> Record:
        description = [SimpleNamespace(name=column[0].lower()) for column in cursor.description]
        return record_factory(Mock(description=description))(values)

    def strict_connection() -> db.DatabaseConnection:
        c = connect()
        if isinstance(c, sqlite3.Connection):
            c.row_factory = record
        return c

    monkeypatch.setattr(db, "connect", strict_connection)
    schedule_id = client.post("/api/recurring", json=body).json()["id"]
    result = client.get("/api/recurring").json()
    assert result["rows"] == [
        {**body, "id": schedule_id, "active": False, "nextDate": "2024-03-30"}
    ]
    first, second = result["createdTransactionIds"]
    url = f"/api/recurring/{schedule_id}"
    assert client.put(url, json=body).json() == {"ok": True}
    assert client.delete(url).json() == {"ok": True}
    for tx_id in (first, second):
        assert api.tx_by(tx_id).category_id == body["categoryId"]


def test_validate_and_delete(api: Api, client: TestClient) -> None:
    body = rent_schedule(api)
    for invalid, detail in (
        ({"amount": 100}, "category does not match transaction direction"),
        ({"amount": 0}, "category does not match transaction direction"),
        ({"accountId": 99999}, "unknown account"),
        ({"categoryId": 99999}, "unknown category"),
        ({"endDate": "2000-01-01"}, "end date must not precede start date"),
    ):
        response = client.post("/api/recurring", json={**body, **invalid})
        assert response.status_code == 400
        assert response.json()["detail"] == detail
    income = api.category("Salary", api.group("Income", "income"))
    created = client.post("/api/recurring", json={**body, "categoryId": income, "amount": 100})
    assert created.status_code == 200
    url = f"/api/recurring/{created.json()['id']}"
    assert client.delete(url).status_code == 200
    for response in (client.delete(url), client.put(url, json=body)):
        assert response.status_code == 404
        assert response.json()["detail"] == "recurring transaction not found"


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
    rejected = client.put(url, json={**changed, "startDate": yesterday})
    assert rejected.status_code == 400
    assert rejected.json()["detail"] == "new start date must follow the last processed occurrence"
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


def test_reminders_survive_retry_until_owner_acknowledges(api: Api, client: TestClient) -> None:
    path = "/api/recurring"
    dates = ["2025-01-01", "2025-02-01"]
    body = {**rent_schedule(api), "autoCreate": False, "startDate": dates[0], "endDate": dates[1]}
    rid = client.post(path, json=body).json()["id"]
    client.get(path).raise_for_status()
    retry = client.get(path).json()
    assert retry["createdTransactionIds"] == []
    assert api.snapshot().transactions == []
    assert not retry["rows"][0]["active"]
    pending = [{"recurringId": rid, "dueDate": day} for day in dates]
    assert retry["dueReminders"] == pending
    url = f"{path}/{rid}/reminders/{dates[0]}"
    other = login_as(client, "other@example.com")
    assert client.get(path, headers=other).json()["dueReminders"] == []
    client.delete(url, headers=other).raise_for_status()
    assert client.get(path).json()["dueReminders"] == pending
    for _ in range(2):
        client.delete(url).raise_for_status()
        assert client.get(path).json()["dueReminders"] == pending[1:]
    client.delete(f"{path}/{rid}/reminders/{dates[1]}").raise_for_status()
    assert client.get(path).json()["dueReminders"] == []


def test_month_end_anchor() -> None:
    anchor = date(2025, 1, 31)
    due = recurring.advance(anchor, "monthly", 1, anchor=anchor)
    assert due == date(2025, 2, 28)
    assert recurring.advance(due, "monthly", 1, anchor=anchor) == date(2025, 3, 31)
    assert recurring.advance(due, "weekly", 2, anchor=anchor) == date(2025, 3, 14)
    assert recurring.advance(due, "yearly", 3, anchor=anchor) == date(2028, 2, 29)
    assert recurring.advance(due, "monthly", 1, anchor=due) == date(2025, 3, 31)


def test_materialization_caps_backlog_per_request(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recurring, "MAX_MATERIALIZED_OCCURRENCES", 2)
    body = {
        **rent_schedule(api),
        "frequency": "daily",
        "startDate": (today() - timedelta(days=2)).isoformat(),
        "endDate": today().isoformat(),
    }
    assert client.post("/api/recurring", json=body).status_code == 200
    reminder = {**body, "startDate": today().isoformat(), "autoCreate": False}
    reminder_id = client.post("/api/recurring", json=reminder).json()["id"]
    first = client.get("/api/recurring").json()
    second = client.get("/api/recurring").json()
    assert len(first["createdTransactionIds"]) == 2
    assert first["dueReminders"] == [{"recurringId": reminder_id, "dueDate": body["endDate"]}]
    assert first["materializationTruncated"] is True
    assert len(second["createdTransactionIds"]) == 1
    assert second["materializationTruncated"] is False
    assert first["rows"][0]["active"] is True
    assert first["rows"][0]["nextDate"] == today().isoformat()
    assert second["rows"][0]["active"] is False
    assert second["rows"][0]["nextDate"] == (today() + timedelta(days=1)).isoformat()
    assert client.get("/api/recurring").json()["createdTransactionIds"] == []
