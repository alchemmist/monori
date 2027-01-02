# Copyright (c) 2026
"""Synthetic manual creates on independent SQLite and PostgreSQL request connections."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from monori.server.app.db_types import DatabaseConnection
from monori.server.app.deps import conn
from monori.server.app.routers.financial_create import FinancialCreate
from monori.server.tests.conftest import Api, login_as

pytestmark = pytest.mark.integration
TX = "/api/transactions"
TRANSFER = "/api/transfers"
KEY = "b1234567-0000-4000-8000-0123456789ab"
HEADERS = {"Idempotency-Key": KEY}


def _body(api: Api, path: str) -> dict[str, int | str]:
    body: dict[str, int | str] = {"date": "2026-03-01", "amount": 150}
    if path == TX:
        body.update(accountId=api.default_account(), description="Synthetic refund")
    else:
        body.update(fromAccountId=api.default_account(), toAccountId=api.account("Synthetic cash"))
    return body


@pytest.mark.parametrize("path", [TX, TRANSFER])
def test_concurrent_financial_create_then_retry(api: Api, client: TestClient, path: str) -> None:
    body = _body(api, path)
    barrier = Barrier(2, timeout=10)

    def submit() -> dict[str, int | str]:
        barrier.wait()
        response = client.post(path, headers=HEADERS, json=body)
        assert response.status_code == 200
        return dict(response.json())

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(submit), pool.submit(submit)
        result = first.result()
        assert second.result() == result
    snapshot = api.snapshot()
    if path == TX:
        assert len(snapshot.transactions) == 1
        assert result == {"id": snapshot.transactions[0].id}
    else:
        assert len(snapshot.transfers) == 1
        assert result == {"transfer_id": snapshot.transfers[0].id}
        assert sorted(row.amount for row in snapshot.transactions) == [-150, 150]
        assert all(row.transfer_id == result["transfer_id"] for row in snapshot.transactions)

    equivalent = {"comment": "", **dict(reversed(body.items()))}
    replay = client.post(path, headers={"Idempotency-Key": KEY.upper()}, json=equivalent)
    assert replay.status_code == 200
    assert replay.json() == result
    for change in ({"comment": "different"}, {"amount": 151}):
        conflict = client.post(path, headers=HEADERS, json={**body, **change})
        assert conflict.status_code == 409
        assert conflict.json() == {"detail": "idempotency key already used for a different request"}
    assert api.snapshot() == snapshot
    with closing(conn()) as db:
        rows = db.execute(
            "SELECT idempotency_key,request_hash FROM financial_create_receipts"
        ).fetchall()
        assert len(rows) == 1
        assert rows[0][0] == KEY
        assert len(str(rows[0][1])) == 64

    deletion = (
        f"{TX}/{result['id']}" if path == TX else f"{TRANSFER}/{result['transfer_id']}/with-legs"
    )
    assert client.delete(deletion).status_code == 200
    assert client.post(path, headers=HEADERS, json=body).json() == result
    assert not api.snapshot().transactions


def test_financial_create_key_scoped_to_user_not_endpoint(api: Api, client: TestClient) -> None:
    owner = _body(api, TX)
    first = client.post(TX, headers=HEADERS, json=owner)
    assert first.status_code == 200
    assert client.post(TRANSFER, headers=HEADERS, json=_body(api, TRANSFER)).status_code == 409
    client.headers.update(login_as(client, "another@example.com"))
    assert client.post(TX, headers=HEADERS, json=owner).status_code == 400
    own = _body(api, TX)
    other = client.post(TX, headers=HEADERS, json=own)
    assert other.status_code == 200
    assert other.json() != first.json()
    assert client.post(TX, headers=HEADERS, json=own).json() == other.json()
    assert len(api.snapshot().transactions) == 1


@pytest.mark.parametrize("path", [TX, TRANSFER])
def test_financial_create_header_and_unkeyed_duplicates(
    api: Api, client: TestClient, path: str
) -> None:
    body = _body(api, path)
    for value in ("", "not-a-uuid", KEY.replace("-", ""), f"{KEY},{KEY}"):
        response = client.post(path, json=body, headers={"Idempotency-Key": value})
        assert response.status_code == 422
        assert response.json() == {"detail": "invalid idempotency key"}
    duplicate = [("Idempotency-Key", KEY)] * 2
    assert client.post(path, headers=duplicate, json=body).status_code == 422
    assert not api.snapshot().transactions
    responses = [client.post(path, json=body) for _ in range(2)]
    with closing(conn()) as db:
        assert not db.execute("SELECT 1 FROM financial_create_receipts").fetchone()
    responses.extend(
        client.post(path, headers={"Idempotency-Key": key}, json=body)
        for key in (KEY, str(uuid4()))
    )
    assert all(r.status_code == 200 for r in responses)
    assert len({r.content for r in responses}) == 4


@pytest.mark.parametrize("path", [TX, TRANSFER])
def test_financial_create_rollback(api: Api, client: TestClient, path: str) -> None:
    body = _body(api, path)
    before = api.snapshot()
    record = FinancialCreate.record

    def interrupt(self: FinancialCreate, db: DatabaseConnection, result_id: int | str) -> None:
        record(self, db, result_id)
        msg = "synthetic failure before commit"
        raise RuntimeError(msg)

    with (
        patch.object(FinancialCreate, "record", interrupt),
        pytest.raises(RuntimeError, match="synthetic failure"),
    ):
        client.post(path, headers=HEADERS, json=body)
    assert api.snapshot() == before
    with closing(conn()) as db:
        assert not db.execute("SELECT 1 FROM financial_create_receipts").fetchone()
    result = client.post(path, headers=HEADERS, json=body)
    assert result.status_code == 200
    assert client.post(path, headers=HEADERS, json=body).json() == result.json()
    assert len(api.snapshot().transactions) == (1 if path == TX else 2)
