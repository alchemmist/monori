# Copyright (c) 2026
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from monori.server.app import db
from monori.server.app.importer import tx_hash
from monori.server.app.pg_runtime import Record, record_factory
from monori.server.app.routers import recurring
from monori.server.app.routers.recurring import _now
from monori.server.tests.conftest import AccountOptions, Api, login_as

PATH = "/api/recurring"
PROCESS = f"{PATH}/process"
NOW = datetime(2026, 4, 1, 0, 30, tzinfo=UTC)
TODAY = NOW.date()


def rent_schedule(api: Api) -> dict[str, str | int | bool]:
    return {
        "accountId": api.default_account(),
        "categoryId": api.category("Rent", api.group("Expenses")),
        "amount": -100_000,
        "payee": "Landlord",
        "description": "Apartment rent",
        "startDate": TODAY.isoformat(),
        "frequency": "monthly",
        "autoCreate": True,
    }


@pytest.fixture(autouse=True)
def enable_recurring(monkeypatch: pytest.MonkeyPatch) -> None:
    def record(
        cursor: sqlite3.Cursor, values: tuple[int | float | str | bytes | None, ...]
    ) -> Record:
        columns = [SimpleNamespace(name=column[0].lower()) for column in cursor.description]
        return record_factory(Mock(description=columns))(values)

    def strict_connection() -> db.DatabaseConnection:
        c = db.connect()
        if isinstance(c, sqlite3.Connection):
            c.row_factory = record
        return c

    monkeypatch.setattr(recurring, "conn", strict_connection)
    monkeypatch.setenv("MONORI_RECURRING", "1")
    monkeypatch.setattr(recurring, "_now", lambda: NOW)


def test_audit_clock_uses_utc() -> None:
    assert _now().tzinfo is UTC


def test_process_requires_authentication(anon: TestClient) -> None:
    assert anon.post(PROCESS).status_code == 401


@pytest.mark.parametrize("flag", [None, "0", "true"])
def test_disabled_recurring_preserves_due_schedules(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch, flag: str | None
) -> None:
    body = rent_schedule(api)
    payment = client.post(PATH, json=body).json()["id"]
    reminder = client.post(PATH, json={**body, "autoCreate": False}).json()["id"]
    with monkeypatch.context() as disabled:
        if flag is None:
            disabled.delenv("MONORI_RECURRING")
        else:
            disabled.setenv("MONORI_RECURRING", flag)
        response = client.get(PATH)
        assert response.status_code == 409
        assert response.json()["detail"] == "recurring payments are disabled"
        assert client.post(PATH, json=body).status_code == 409
        assert client.post(PROCESS).status_code == 409
        assert client.put(f"{PATH}/{payment}", json={**body, "amount": -1}).status_code == 409
        assert client.delete(f"{PATH}/{reminder}").status_code == 409
        assert client.delete(f"{PATH}/{reminder}/reminders/{TODAY}").status_code == 409
        assert api.snapshot().transactions == []

    before = client.get(PATH).json()
    assert before["createdTransactionIds"] == before["dueReminders"] == []
    assert all(row["nextDate"] == body["startDate"] for row in before["rows"])
    assert api.snapshot().transactions == []
    snapshot = next(row for row in before["rows"] if row["id"] == reminder)
    result = client.post(PROCESS).json()
    assert result["dueReminders"] == [
        {"recurringId": reminder, "dueDate": body["startDate"], "snapshot": snapshot}
    ]
    (tx_id,) = result["createdTransactionIds"]
    assert api.tx_by(tx_id).amount == body["amount"]


def test_schedule_guards_category_direction_before_first_payment(
    api: Api, client: TestClient
) -> None:
    body = rent_schedule(api)
    category = int(body["categoryId"])
    group = api.cat(category).group_id
    income = api.group("Income", "income")
    client.post(PATH, json=body).raise_for_status()
    client.post(PATH, json={**body, "categoryId": None, "amount": -5}).raise_for_status()
    assert client.patch(f"/api/categories/{category}", json={"groupId": income}).status_code == 409
    assert client.patch(f"/api/groups/{group}", json={"kind": "income"}).status_code == 409
    ids = client.post(PROCESS).json()["createdTransactionIds"]
    assert sorted(api.tx_by(tx).amount for tx in ids) == [-100_000, -5]


def test_materialize_once(api: Api, client: TestClient) -> None:
    body = rent_schedule(api)
    body["endDate"] = body["startDate"]
    assert client.post(PATH, json=body).status_code == 200
    first = client.post(PROCESS).json()
    assert client.post(PROCESS).json()["createdTransactionIds"] == []
    (tx_id,) = first["createdTransactionIds"]
    tx = api.tx_by(tx_id)
    assert tx.amount == -100_000
    assert tx.category_id == body["categoryId"]
    assert tx.description == "Landlord"
    assert tx.comment == "Apartment rent"
    assert tx.source == "recurring"
    assert tx.date == f"{body['startDate']}T12:00:00"
    with closing(db.connect()) as c:
        row = c.execute("SELECT hash FROM transactions WHERE id=?", (tx_id,)).fetchone()
        assert row is not None
        assert row["hash"] == tx_hash(int(body["accountId"]), tx.date, tx.amount, tx.description)


@pytest.mark.parametrize(
    "case",
    [
        ("Europe/Moscow", "2026-03-31T21:30Z", "2026-04-01", 1),
        ("America/Los_Angeles", "2026-04-01T01:00Z", "2026-04-01", 0),
        ("America/Los_Angeles", "2026-03-08T07:30Z", "2026-03-08", 0),
        ("America/Los_Angeles", "2026-03-09T07:30Z", "2026-03-09", 1),
    ],
)
def test_process_uses_local_calendar_date(
    api: Api, monkeypatch: pytest.MonkeyPatch, case: tuple[str, str, str, int]
) -> None:
    zone, instant, due, expected = case
    client = api.client
    monkeypatch.setattr(recurring, "_now", lambda: datetime.fromisoformat(instant))
    with closing(db.connect()) as c:
        sql = "SELECT time_zone FROM users WHERE email='tester@example.com'"
        (user,) = c.execute(sql).fetchall()
        assert user["time_zone"] == "UTC"
        c.execute("UPDATE users SET time_zone=? WHERE email='tester@example.com'", (zone,))
        c.commit()
    body = {**rent_schedule(api), "startDate": due}
    for auto in (True, False):
        client.post(PATH, json={**body, "autoCreate": auto}).raise_for_status()
    result = client.post(PROCESS).json()
    assert len(result["createdTransactionIds"]) == len(result["dueReminders"]) == expected
    assert client.post(PROCESS).json() == {**result, "createdTransactionIds": []}
    assert len(api.snapshot().transactions) == expected


@pytest.mark.parametrize("zone", ["Invalid/Zone", "../UTC", ""])
def test_invalid_zone_leaves_due_schedule_untouched(
    api: Api, client: TestClient, zone: str
) -> None:
    client.post(PATH, json=rent_schedule(api)).raise_for_status()
    before = client.get(PATH).json()
    with closing(db.connect()) as c:
        c.execute("UPDATE users SET time_zone=? WHERE email='tester@example.com'", (zone,))
        c.commit()
    response = client.post(PROCESS)
    assert response.status_code == 409
    assert response.json()["detail"] == "invalid account time zone"
    assert client.get(PATH).json() == before
    assert api.snapshot().transactions == []


def test_round_trip_preserves_original_day_after_short_month(api: Api, client: TestClient) -> None:
    body = {**rent_schedule(api), "startDate": "2024-01-30", "endDate": "2024-02-29", "interval": 1}
    schedule_id = client.post(PATH, json=body).json()["id"]
    result = client.post(PROCESS).json()
    assert result["rows"] == [
        {**body, "id": schedule_id, "active": False, "nextDate": "2024-03-30"}
    ]
    first, second = result["createdTransactionIds"]
    url = f"{PATH}/{schedule_id}"
    assert client.put(url, json=body).json() == {"ok": True}
    changed = {**body, "interval": 3, "endDate": "2024-05-30"}
    assert client.put(url, json=changed).status_code == 200
    result = client.post(PROCESS).json()
    assert len(result["createdTransactionIds"]) == 1
    assert result["rows"][0]["nextDate"] == "2024-08-30"
    assert not result["rows"][0]["active"]
    assert client.delete(url).json() == {"ok": True}
    for tx_id in (first, second):
        assert api.tx_by(tx_id).category_id == body["categoryId"]


def test_validate_and_delete(api: Api, client: TestClient) -> None:
    body = rent_schedule(api)
    for invalid, detail in (
        ({"amount": 100}, "category does not match transaction direction"),
        ({"accountId": 99999}, "unknown account"),
        ({"categoryId": 99999}, "unknown category"),
        ({"endDate": "2000-01-01"}, "end date must not precede start date"),
    ):
        response = client.post(PATH, json={**body, **invalid})
        assert response.status_code == 400
        assert response.json()["detail"] == detail
    income = api.category("Salary", api.group("Income", "income"))
    created = client.post(PATH, json={**body, "categoryId": income, "amount": 100})
    assert created.status_code == 200
    url = f"{PATH}/{created.json()['id']}"
    assert client.delete(url).status_code == 200
    for response in (client.delete(url), client.put(url, json=body)):
        assert response.status_code == 404
        assert response.json()["detail"] == "recurring transaction not found"


@pytest.mark.parametrize("auto_create", [True, False])
def test_zero_amount_rejected_on_create_and_edit(
    api: Api, client: TestClient, *, auto_create: bool
) -> None:
    body = {**rent_schedule(api), "categoryId": None, "autoCreate": auto_create}
    zero = {**body, "amount": 0}
    rejected = client.post(PATH, json=zero)
    assert rejected.status_code == 422
    assert rejected.json()["detail"] == "amount must not be zero"
    rid = client.post(PATH, json=body).json()["id"]
    assert client.put(f"{PATH}/{rid}", json=zero).status_code == 422
    assert [row["amount"] for row in client.get(PATH).json()["rows"]] == [body["amount"]]


def test_schedule_edit_preserves_posted_shadow_until_transaction_edit(
    api: Api, client: TestClient
) -> None:
    account = api.account("Rent", AccountOptions(currency="USD"))
    body = {**rent_schedule(api), "accountId": account}
    rid = client.post(PATH, json=body).json()["id"]
    (tx_id,) = client.post(PROCESS).json()["createdTransactionIds"]
    posted = f"{TODAY}T12:00:00"
    lookup = (
        "SELECT t.amount,t.currency,t.hash,t.base_amount,t.actual_account_amount"
        " FROM transactions t JOIN recurring_occurrences o ON o.transaction_id=t.id"
        " WHERE t.id=? AND o.recurring_id=? AND t.source='recurring'"
    )
    original = (-100_000, "USD", tx_hash(account, posted, -100_000, "Landlord"))
    with closing(db.connect()) as c:
        (row,) = c.execute(lookup, (tx_id, rid)).fetchall()
        assert tuple(row) == (*original, None, None)
        c.execute("UPDATE transactions SET base_amount=-9000000 WHERE id=?", (tx_id,))
        c.commit()
    client.put(f"{PATH}/{rid}", json={**body, "amount": -700}).raise_for_status()
    assert client.post(PROCESS).json()["createdTransactionIds"] == []
    with closing(db.connect()) as c:
        (row,) = c.execute(lookup, (tx_id, rid)).fetchall()
        assert tuple(row) == (*original, -9_000_000, None)
    client.patch(f"/api/transactions/{tx_id}", json={"amount": -800}).raise_for_status()
    with closing(db.connect()) as c:
        (row,) = c.execute(lookup, (tx_id, rid)).fetchall()
        assert tuple(row) == (-800, "USD", tx_hash(account, posted, -800, "Landlord"), None, None)


def test_edit_preserves_history_and_reschedules_payments(api: Api, client: TestClient) -> None:
    body = rent_schedule(api)
    url = f"{PATH}/{client.post(PATH, json=body).json()['id']}"
    original = client.post(PROCESS).json()
    changed = {**body, "amount": -700}
    assert client.put(url, json=changed).status_code == 200
    result = client.post(PROCESS).json()
    assert result["createdTransactionIds"] == []
    assert result["rows"][0]["amount"] == -700
    assert result["rows"][0]["nextDate"] == original["rows"][0]["nextDate"]
    assert api.tx_by(original["createdTransactionIds"][0]).amount == -100_000
    yesterday = (TODAY - timedelta(days=1)).isoformat()
    rejected = client.put(url, json={**changed, "startDate": yesterday})
    assert rejected.status_code == 400
    assert rejected.json()["detail"] == "new start date must follow the last processed occurrence"
    next_date = (TODAY + timedelta(days=2)).isoformat()
    assert client.put(url, json={**changed, "startDate": next_date}).status_code == 200
    for interval in (1, 2):
        edited = {**changed, "startDate": next_date, "interval": interval, "payee": "New landlord"}
        assert client.put(url, json=edited).status_code == 200
        assert client.get(PATH).json()["rows"][0]["nextDate"] == next_date


def test_reminders_survive_retry_until_owner_acknowledges(api: Api, client: TestClient) -> None:
    dates = ["2025-01-01", "2025-02-01"]
    body = {**rent_schedule(api), "autoCreate": False, "startDate": dates[0], "endDate": dates[1]}
    rid = client.post(PATH, json=body).json()["id"]
    pending = client.post(PROCESS).json()["dueReminders"]
    assert [(r["recurringId"], r["dueDate"]) for r in pending] == [(rid, day) for day in dates]
    assert all(r["snapshot"]["amount"] == body["amount"] for r in pending)
    client.put(f"{PATH}/{rid}", json={**body, "amount": -900}).raise_for_status()
    retry = client.post(PROCESS).json()
    assert retry["rows"][0]["amount"] == -900
    assert retry["createdTransactionIds"] == []
    assert api.snapshot().transactions == []
    assert not retry["rows"][0]["active"]
    assert retry["dueReminders"] == pending
    url = f"{PATH}/{rid}/reminders/{dates[0]}"
    other = login_as(client, "other@example.com")
    assert client.get(PATH, headers=other).json()["dueReminders"] == []
    client.delete(url, headers=other).raise_for_status()
    assert client.get(PATH).json()["dueReminders"] == pending
    for _ in range(2):
        client.delete(url).raise_for_status()
        assert client.get(PATH).json()["dueReminders"] == pending[1:]
    client.delete(f"{PATH}/{rid}/reminders/{dates[1]}").raise_for_status()
    assert client.get(PATH).json()["dueReminders"] == []


def test_month_end_anchor() -> None:
    anchor = date(2025, 1, 31)
    due = recurring.advance(anchor, "monthly", 1, anchor=anchor)
    assert due == date(2025, 2, 28)
    assert recurring.advance(due, "monthly", 1, anchor=anchor) == date(2025, 3, 31)
    assert recurring.advance(due, "weekly", 2, anchor=anchor) == date(2025, 3, 14)
    assert recurring.advance(due, "yearly", 3, anchor=anchor) == date(2028, 2, 29)
    assert recurring.advance(due, "monthly", 1, anchor=due) == date(2025, 3, 31)


@pytest.mark.parametrize("budget", [2, 3])
def test_materialization_caps_backlog_per_request(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch, budget: int
) -> None:
    monkeypatch.setattr(recurring, "MAX_MATERIALIZED_OCCURRENCES", budget)
    dates = ["2026-03-30", "2026-03-31", "2026-04-01"]
    body = {**rent_schedule(api), "frequency": "daily", "startDate": dates[0], "endDate": dates[-1]}
    assert client.post(PATH, json=body).status_code == 200
    reminder_id = client.post(PATH, json={**body, "autoCreate": False}).json()["id"]
    assert [r["nextDate"] for r in client.get(PATH).json()["rows"]] == [dates[0], dates[0]]
    created: list[int] = []
    for total in range(budget, 7, budget):
        result = client.post(PROCESS).json()
        created.extend(result["createdTransactionIds"])
        pending = result["dueReminders"]
        assert len(created) + len(pending) == total
        assert result["materializationTruncated"] is (total < 6)
        for row in result["rows"]:
            count = len(pending) if row["id"] == reminder_id else len(created)
            assert row["active"] is (count < 3)
            assert row["nextDate"] == (dates[count] if count < 3 else "2026-04-02")
    assert sorted(api.tx_by(tx).date for tx in created) == [f"{day}T12:00:00" for day in dates]
    final = client.get(PATH).json()
    pending = final["dueReminders"]
    assert [(r["recurringId"], r["dueDate"]) for r in pending] == [(reminder_id, d) for d in dates]
    assert client.post(PROCESS).json() == final
