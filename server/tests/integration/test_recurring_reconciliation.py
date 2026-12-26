# Copyright (c) 2026
from contextlib import closing
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from monori.server.app import db
from monori.server.app.connectors.base import SyncRow
from monori.server.app.db_records import row_int
from monori.server.app.domain_types import TransactionSource
from monori.server.app.importer import tx_hash
from monori.server.app.ingest import PeriodDelta, commit_rows, period_deltas
from monori.server.app.recurring_reconciliation import pending_occurrences, take_occurrence
from monori.server.tests.conftest import Api

pytestmark = pytest.mark.integration


def _schedule(api: Api, due: date, *, auto: bool = True) -> int:
    rent = api.category("Rent", api.group("Expenses"))
    response = api.client.post(
        "/api/recurring",
        json={
            "accountId": api.default_account(),
            "categoryId": rent,
            "payee": "Landlord",
            "description": "Lease",
            "amount": -100_000,
            "frequency": "monthly",
            "startDate": due.isoformat(),
            "autoCreate": auto,
        },
    )
    assert response.status_code == 200, response.text
    return rent


@pytest.mark.parametrize("auto", [True, False])
@pytest.mark.parametrize("bank_first", [True, False])
def test_import_links_only_one_payment_in_either_order(
    api: Api, client: TestClient, *, auto: bool, bank_first: bool
) -> None:
    due = datetime.now(UTC).date()
    rent = _schedule(api, due, auto=auto)
    if not bank_first:
        client.get("/api/recurring").raise_for_status()
    early = due - timedelta(days=3)
    rows = [
        {
            "date": f"{early}T09:00:00",
            "amount": -100_000,
            "description": "Rent by bank",
            "currency": "RUB",
        },
        {
            "date": f"{early}T10:00:00",
            "amount": -100_000,
            "description": "Second payment",
            "currency": "RUB",
        },
    ]
    payload = {"accountId": api.default_account(), "rows": rows}
    assert client.post("/api/import/commit", json=payload).json()["inserted"] == 2
    for _ in range(2):
        result = client.get("/api/recurring").json()
        assert result["createdTransactionIds"] == result["dueReminderIds"] == []
    assert client.post("/api/import/commit", json=payload).json()["skipped"] == 2
    payments = {t.description: t for t in api.snapshot().transactions}
    assert {name: t.category_id for name, t in payments.items()} == {
        "Rent by bank": rent,
        "Second payment": None,
    }
    with closing(db.connect()) as c:
        occurrence = c.execute("SELECT transaction_id FROM recurring_occurrences").fetchone()
        assert occurrence is not None
        assert occurrence["transaction_id"] == payments["Rent by bank"].id


def test_exact_hash_replaces_synthetic_before_replay(api: Api, client: TestClient) -> None:
    due = datetime.now(UTC).date()
    _schedule(api, due)
    synthetic = client.get("/api/recurring").json()["createdTransactionIds"][0]
    row = {
        "date": f"{due}T12:00:00",
        "amount": -100_000,
        "description": "Landlord",
        "currency": "RUB",
    }
    payload = {"accountId": api.default_account(), "rows": [row, row]}
    assert client.post("/api/import/commit", json=payload).json()["inserted"] == 2
    assert client.post("/api/import/commit", json=payload).json()["skipped"] == 2
    assert len(api.snapshot().transactions) == 2
    assert api.tx_by(synthetic).source == TransactionSource.IMPORT
    assert api.tx_by(synthetic).comment == "Lease"


@pytest.mark.parametrize("bank_first", [True, False])
@pytest.mark.parametrize("manual_period", [True, False])
def test_sync_matches_in_both_orders_and_keeps_bank_details(
    api: Api, client: TestClient, *, bank_first: bool, manual_period: bool
) -> None:
    due = datetime.now(UTC).date() - timedelta(days=3)
    account = api.default_account()
    _schedule(api, due)
    category = api.category("Bank", api.group("Bank expenses"), "merchant")
    if not bank_first:
        client.get("/api/recurring").raise_for_status()
    row = SyncRow(
        f"{due + timedelta(days=3)}T07:45:00",
        -100_000,
        "Merchant",
        "Services",
        "1234",
        "****3456",
        currency="RUB",
        bank_operation="bank:123",
    )
    with closing(db.connect()) as c:
        batch = c.execute(
            "INSERT INTO import_batches (account_id, source, created_at) VALUES (?, 'sync', 't')",
            (account,),
        ).lastrowid
        assert batch is not None
        rows: list[SyncRow] | PeriodDelta
        if manual_period:
            owner = c.execute("SELECT user_id FROM accounts WHERE id=?", (account,)).fetchone()
            assert owner is not None
            delta = period_deltas(
                c, {account: [row]}, uid=row_int(owner, "user_id"), cid=1, source_id=account
            )
            rows = delta[account]
        else:
            rows = [row]
        assert commit_rows(c, account, rows, TransactionSource.SYNC, batch) == (1, 0)
        c.commit()
    assert client.get("/api/recurring").json()["createdTransactionIds"] == []
    assert len(api.snapshot().transactions) == 1
    with closing(db.connect()) as c:
        record = c.execute(
            "SELECT t.source, t.batch_id, t.bank_operation, t.currency, t.card, t.mcc,"
            " t.bank_category, t.category_id, t.hash FROM transactions t"
            " JOIN recurring_occurrences o ON o.transaction_id=t.id"
        ).fetchone()
        assert record is not None
        assert tuple(record) == (
            "sync",
            batch,
            "bank:123",
            "RUB",
            "*3456",
            "1234",
            "Services",
            category,
            tx_hash(account, row.date, row.amount, row.description),
        )


@pytest.mark.parametrize("bank_first", [True, False])
def test_match_requires_bank_source_account_signed_amount_and_window(
    api: Api, client: TestClient, *, bank_first: bool
) -> None:
    due = datetime.now(UTC).date()
    account = api.default_account()
    other = api.account("Other")
    _schedule(api, due)
    api.tx(due.isoformat(), -100_000)
    if not bank_first:
        client.get("/api/recurring").raise_for_status()
    rows = [
        {"accountId": other, "date": due.isoformat(), "amount": -100_000, "currency": "RUB"},
        {"accountId": account, "date": due.isoformat(), "amount": 100_000, "currency": "RUB"},
        {
            "accountId": account,
            "date": (due - timedelta(days=4)).isoformat(),
            "amount": -100_000,
            "currency": "RUB",
        },
    ]
    assert client.post("/api/import/commit", json={"rows": rows}).json()["inserted"] == 3
    client.get("/api/recurring").raise_for_status()
    transactions = api.snapshot().transactions
    assert len(transactions) == 5
    assert sum(t.source == TransactionSource.RECURRING for t in transactions) == 1


def test_reconciliation_uses_the_occurrence_before_a_schedule_edit(
    api: Api, client: TestClient
) -> None:
    due = datetime.now(UTC).date()
    account = api.default_account()
    rent = _schedule(api, due)
    result = client.get("/api/recurring").json()
    synthetic = result["createdTransactionIds"][0]
    schedule = result["rows"][0]["id"]
    changed = {
        "accountId": api.account("Other"),
        "amount": -200_000,
        "startDate": due.isoformat(),
        "frequency": "monthly",
    }
    client.put(f"/api/recurring/{schedule}", json=changed).raise_for_status()
    row = {
        "date": due.isoformat(),
        "amount": -100_000,
        "description": "Lease payment",
        "currency": "RUB",
    }
    client.post("/api/import/commit", json={"accountId": account, "rows": [row]}).raise_for_status()
    payment = api.tx_by(synthetic)
    assert payment.source == TransactionSource.IMPORT
    assert payment.category_id == rent
    assert payment.account_id == account


def test_invalid_sync_date_does_not_consume_a_reminder(api: Api, client: TestClient) -> None:
    due = datetime.now(UTC).date()
    _schedule(api, due, auto=False)
    client.get("/api/recurring").raise_for_status()
    with closing(db.connect()) as c:
        pending = pending_occurrences(c, api.default_account())
    row = SyncRow("bad", -100_000, "Rent", "", "", "")
    assert take_occurrence(pending, row) is None
    row.date = due.isoformat()
    assert take_occurrence(pending, row) is not None
    assert take_occurrence(pending, row) is None


def test_deleted_payment_can_be_replaced_only_once(api: Api, client: TestClient) -> None:
    due = datetime.now(UTC).date()
    account = api.default_account()
    _schedule(api, due, auto=False)
    client.get("/api/recurring").raise_for_status()
    row = {"date": due.isoformat(), "amount": -100_000, "currency": "RUB"}
    payload = {"accountId": account, "rows": [row]}
    assert client.post("/api/import/commit", json=payload).json()["inserted"] == 1
    with closing(db.connect()) as c:
        c.execute("DELETE FROM transactions WHERE account_id=?", (account,))
        c.commit()
        occurrence = c.execute("SELECT transaction_id FROM recurring_occurrences").fetchone()
        assert occurrence is not None
        assert occurrence["transaction_id"] is None
    assert client.post("/api/import/commit", json=payload).json()["inserted"] == 1
    assert client.post("/api/import/commit", json=payload).json()["skipped"] == 1
    with closing(db.connect()) as c:
        linked = c.execute("SELECT transaction_id FROM recurring_occurrences").fetchall()
        assert [row_int(item, "transaction_id") for item in linked] == [
            api.snapshot().transactions[0].id
        ]
