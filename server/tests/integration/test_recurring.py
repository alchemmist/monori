# Copyright (c) 2026
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from monori.server.app import db
from monori.server.app.connectors.base import SyncRow
from monori.server.app.domain_types import TransactionSource
from monori.server.app.importer import tx_hash
from monori.server.app.ingest import PeriodDelta, commit_rows, existing_hash_counts
from monori.server.app.pg_runtime import Record, record_factory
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
    assert tx.date == f"{body['startDate']}T12:00:00"
    with closing(db.connect()) as c:
        key = tx_hash(tx.account_id, tx.date, tx.amount, tx.description)
        assert existing_hash_counts(c, tx.account_id, reconcile=False) == {key: 1}
        assert existing_hash_counts(c, tx.account_id) == {}


def _use_postgres_records(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use PostgreSQL's case-sensitive column names with the offline SQLite ledger."""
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


def test_recurring_round_trip_with_postgres_records(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = {**rent_schedule(api), "startDate": "2024-01-30", "endDate": "2024-02-29", "interval": 1}
    _use_postgres_records(monkeypatch)
    rows = [
        {"date": day, "amount": body["amount"], "description": day, "currency": "RUB"}
        for day in ("2024-01-27", "2024-01-31", "2024-01-29")
    ]
    payload = {"accountId": body["accountId"], "rows": rows}
    assert client.post("/api/import/commit", json=payload).json()["inserted"] == 3
    schedule_id = client.post("/api/recurring", json=body).json()["id"]
    result = client.get("/api/recurring").json()
    assert result["rows"] == [
        {**body, "id": schedule_id, "active": False, "nextDate": "2024-03-30"}
    ]
    (synthetic,) = result["createdTransactionIds"]
    matched = [
        tx.description
        for tx in api.snapshot().transactions
        if tx.category_id and tx.source == "import"
    ]
    assert matched == ["2024-01-29"]
    url = f"/api/recurring/{schedule_id}"
    assert client.put(url, json=body).json() == {"ok": True}
    rows.append({**rows[0], "date": "2024-02-29", "description": "February"})
    assert client.post("/api/import/commit", json=payload).json()["inserted"] == 1
    assert api.tx_by(synthetic).description == "February"
    assert client.delete(url).json() == {"ok": True}
    assert api.tx_by(synthetic).category_id == body["categoryId"]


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
                    "date": f"{today() - timedelta(days=3)}T09:34:12",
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
    assert tx.comment == "Apartment rent"
    assert tx.category_id == body["categoryId"]
    with closing(db.connect()) as c:
        identity = c.execute(
            "SELECT import_account_id, import_hash FROM transactions WHERE id=?", (synthetic_id,)
        ).fetchone()
        assert identity is not None
        assert tuple(identity) == (
            tx.account_id,
            tx_hash(tx.account_id, tx.date, tx.amount, tx.description),
        )
    assert client.get("/api/transactions").json()["total"] == 1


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


def test_manual_schedule_reminds_once(api: Api, client: TestClient) -> None:
    body = {**rent_schedule(api), "autoCreate": False, "endDate": today().isoformat()}
    created = client.post("/api/recurring", json=body)
    first = client.get("/api/recurring").json()
    assert first["createdTransactionIds"] == []
    assert first["dueReminderIds"] == [created.json()["id"]]
    assert not first["rows"][0]["active"]
    assert client.get("/api/recurring").json()["dueReminderIds"] == []


def test_period_sync_attaches_only_the_first_in_window_payment_to_a_reminder(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = {
        **rent_schedule(api),
        "autoCreate": False,
        "startDate": "2024-01-01",
        "endDate": "2024-01-01",
    }
    late_category = api.category("Fees", api.group("Bank charges"), "late")
    _use_postgres_records(monkeypatch)
    reminder = client.post("/api/recurring", json=body).json()["id"]
    assert client.get("/api/recurring").json()["dueReminderIds"] == [reminder]
    account = api.default_account()
    payments = [
        SyncRow(
            day,
            -100_000,
            description,
            "",
            "",
            "****1234",
            currency="RUB",
            bank_operation=description,
        )
        for day, description in (
            ("2023-12-28", "Early"),
            ("2024-01-05", "Late"),
            ("2024-01-04", "Rent"),
            ("2024-01-04", "Other"),
        )
    ]
    with closing(db.connect()) as c:
        delta = PeriodDelta(payments, skipped=2)
        assert commit_rows(c, account, delta, TransactionSource.SYNC) == (4, 2)
        linked = c.execute(
            "SELECT t.bank_operation, t.category_id, t.card, t.import_account_id, t.import_hash"
            " FROM transactions t JOIN recurring_occurrences o ON o.transaction_id=t.id"
            " WHERE o.recurring_id=?",
            (reminder,),
        ).fetchall()
        assert [tuple(row) for row in linked] == [("Rent", body["categoryId"], "*1234", None, None)]
        categorized = c.execute("SELECT description, category_id FROM transactions")
        assert {row[0]: row[1] for row in categorized} == {
            "Early": None,
            "Late": late_category,
            "Rent": body["categoryId"],
            "Other": None,
        }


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
    assert first["dueReminderIds"] == [reminder_id]
    assert first["materializationTruncated"] is True
    assert len(second["createdTransactionIds"]) == 1
    assert second["materializationTruncated"] is False
    assert first["rows"][0]["active"] is True
    assert first["rows"][0]["nextDate"] == today().isoformat()
    assert second["rows"][0]["active"] is False
    assert second["rows"][0]["nextDate"] == (today() + timedelta(days=1)).isoformat()
    assert client.get("/api/recurring").json()["createdTransactionIds"] == []
