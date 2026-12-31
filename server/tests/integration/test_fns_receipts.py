# Copyright (c) 2026
"""Receipt imports must never change ledger rows or cross accounts."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import date
from threading import Barrier

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from monori.server.app.db import begin_write
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.deps import conn
from monori.server.app.fns import Receipt
from monori.server.app.routers import fns_receipts
from monori.server.app.routers.fns_receipts import Report, match_receipts
from monori.server.fixtures.provenance import evidence
from monori.server.tests.conftest import Api, login_as

pytestmark = pytest.mark.integration
URL = "/api/fns-receipts"
PURCHASE = Receipt("a", "2026-03-01T10:00:00", 10000, -7250, 1, "Shop", "123", "Market")
BATCH = [
    PURCHASE,
    Receipt("b", "2026-03-02T10:00:00", 7250, 7250, 2, "Shop", "123", "Market"),
    Receipt("c", "2026-03-03T10:00:00", 7250, 0, 1, "Shop", "123", "Market"),
]


def _match(client: TestClient, incoming: list[Receipt], *, auto_link: bool) -> Report:
    uid = client.get("/api/auth/me").json()["id"]
    with closing(conn()) as db:
        report = match_receipts(db, uid, incoming, auto_link=auto_link)
        db.commit()
        return report


def test_match_and_decisions(api: Api, client: TestClient) -> None:
    """Use cashless rubles and refund direction; preserve manual overrides."""
    tx = api.tx("2026-03-01T11:00:00", -7250)
    refund = api.tx("2026-03-02T10:00:00", 7250)
    before = api.tx_by(tx)
    url = f"{URL}/{tx}"
    assert _match(client, BATCH, auto_link=False).new == 3
    entries = client.get(url).json()
    assert len(entries) == 3
    assert all(e["linked"] is None for e in entries)
    assert _match(client, BATCH, auto_link=True).matched == 2
    assert any(e["linked"] == refund for e in client.get(f"{URL}/{refund}").json())
    decision = {
        "transaction_uid": client.get(url).json()[0]["transaction_uid"],
        "previous": "a",
        "key": "c",
        "link": True,
    }
    assert client.put(url, json=decision).is_success
    assert client.put(url, json=decision).status_code == 409
    assert client.put(url, json={**decision, "previous": "c", "link": False}).is_success
    assert _match(client, [], auto_link=True) == Report()
    assert _match(client, BATCH, auto_link=True) == Report(cash_only=1, skipped=2)
    assert all(x["manual"] and x["linked"] is None for x in client.get(url).json())
    assert api.tx_by(tx) == before
    client.headers.update(login_as(client, "another@example.com"))
    assert client.get(url).status_code == 404


def test_outstanding_receipts_across_syncs(api: Api, client: TestClient) -> None:
    """Resume all open receipts, independent of the last batch or a selected transaction."""
    assert client.get(URL).json() == []
    tx = api.tx("2026-03-01T11:00:00", -7250)
    api.tx("2026-03-01T12:00:00", -7250)
    api.tx("2026-03-02T10:00:00", 7250)
    report = _match(client, BATCH, auto_link=True)
    assert (report.ambiguous, report.matched) == (1, 1)
    url = f"{URL}/{tx}"
    decision = {
        "transaction_uid": client.get(url).json()[0]["transaction_uid"],
        "previous": None,
        "key": "c",
        "link": False,
    }
    assert client.put(url, json=decision).is_success
    later = [
        replace(PURCHASE, key="d", issued="2026-04-04T10:00:00"),
        replace(BATCH[2], key="e"),
    ]
    assert _match(client, later, auto_link=False).new == 2
    assert _match(client, later, auto_link=True).new == 0
    response = client.get(URL)
    assert response.headers["cache-control"] == "no-store"
    assert [r["key"] for r in response.json()] == ["d", "e", "a"]
    assert response.json()[-1]["amount"] == -7250
    client.headers.update(login_as(client, "another@example.com"))
    assert client.get(URL).json() == []


def test_match_after_transaction_arrives(api: Api, client: TestClient) -> None:
    """Re-evaluate open receipts but leave occupied transactions alone."""
    assert _match(client, BATCH, auto_link=True).unmatched == 2
    tx = api.tx("2026-03-01T10:00:00", -7250)
    assert _match(client, [], auto_link=False) == Report()
    assert all(e["linked"] is None for e in client.get(f"{URL}/{tx}").json())
    assert _match(client, [], auto_link=True) == Report(matched=1)
    assert _match(client, [], auto_link=True) == Report()
    entries = client.get(f"{URL}/{tx}").json()
    assert next(e for e in entries if e["linked"] == tx) == {
        "transaction_uid": entries[0]["transaction_uid"],
        "linked": tx,
        "manual": False,
        "receipt": {
            "key": "a",
            "issued": "2026-03-01T10:00:00",
            "seller": "Shop",
            "place": "Market",
            "inn": "123",
            "total": 10000,
            "amount": -7250,
            "operation": 1,
        },
    }
    more = [replace(PURCHASE, key="other")]
    assert _match(client, more, auto_link=True) == Report(new=1, unmatched=1)
    assert client.put(
        f"{URL}/{tx}",
        json={
            "transaction_uid": entries[0]["transaction_uid"],
            "previous": "a",
            "key": "other",
            "link": False,
        },
    ).is_success
    assert _match(client, more, auto_link=True) == Report(skipped=1)


def test_competing_decisions(api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two writers seeing a free transaction must not overwrite each other."""
    tx = api.tx("2026-03-01T10:00:00", -7250)
    url = f"{URL}/{tx}"
    _match(client, BATCH, auto_link=False)
    identity = client.get(url).json()[0]["transaction_uid"]

    writers = Barrier(2, timeout=10)
    handles: list[DatabaseConnection] = []

    def synchronized_write(db: DatabaseConnection) -> None:
        handles.append(db)
        writers.wait()
        begin_write(db)

    monkeypatch.setattr(fns_receipts, "begin_write", synchronized_write)

    def attach(key: str) -> int:
        body = {"transaction_uid": identity, "key": key, "previous": None, "link": True}
        return client.put(url, json=body).status_code

    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sorted(workers.map(attach, ["a", "c"])) == [200, 409]
    assert handles[0] is not handles[1]
    assert sum(e["linked"] == tx for e in client.get(url).json()) == 1


def test_changed_reimport(api: Api, client: TestClient) -> None:
    """Never match a corrected receipt against the previously stored amount."""
    _match(client, BATCH, auto_link=True)
    tx = api.tx("2026-03-01T10:00:00", -7250)
    changed = [replace(PURCHASE, amount=-9000)]
    for auto_link in (False, True):
        with pytest.raises(HTTPException) as conflict:
            _match(client, changed, auto_link=auto_link)
        assert conflict.value.status_code == 409
        assert "different metadata" in conflict.value.detail
    assert all(e["linked"] is None for e in client.get(f"{URL}/{tx}").json())


def test_stale_identity_and_currency(api: Api, client: TestClient) -> None:
    """A reused id, foreign account or foreign transaction cannot receive a RUB link."""
    tx = api.tx("2026-03-01T10:00:00", -7250)
    url = f"{URL}/{tx}"
    _match(client, BATCH, auto_link=False)
    body = {
        "transaction_uid": client.get(url).json()[0]["transaction_uid"],
        "key": "a",
        "previous": None,
        "link": True,
    }
    with closing(conn()) as db:
        db.execute(
            "UPDATE transactions SET uid=?,currency='USD' WHERE id=?",
            ("11111111-1111-7111-8111-111111111111", tx),
        )
        db.commit()
        assert _match(client, [], auto_link=True) == Report()
        assert client.get(url).json() == []
        assert client.put(url, json=body).status_code == 409
        db.execute("UPDATE transactions SET currency='RUB' WHERE id=?", (tx,))
        db.commit()
        assert client.put(url, json=body).status_code == 409
        body["transaction_uid"] = client.get(url).json()[0]["transaction_uid"]
        db.execute(
            "UPDATE accounts SET currency='USD' WHERE id="
            "(SELECT account_id FROM transactions WHERE id=?)",
            (tx,),
        )
        db.commit()
    assert _match(client, [], auto_link=True) == Report()
    assert client.get(url).json() == []
    assert client.put(url, json=body).status_code == 409


def test_ambiguous_and_delayed(api: Api, client: TestClient) -> None:
    """Neither competing receipts nor competing transactions may auto-link."""
    api.tx("2026-03-01T10:00:00", -7250)
    api.tx("2026-03-01T12:00:00", -7250)
    api.tx("2026-03-05T12:00:00", 7250)
    api.tx("2026-03-06T12:00:00", -7250)
    delayed = Receipt("d", "2026-03-06T00:00:00+03:00", 7250, -7250, 1, "", "", "")
    batch = [*BATCH, delayed, replace(delayed, key="e")]
    assert _match(client, batch, auto_link=True) == Report(
        new=5, cash_only=1, ambiguous=4, windows=[3, 3, 3, 4], conflicts=[3, 3, 3, 3]
    )


def test_receipts_before_statement(api: Api, client: TestClient) -> None:
    """Retain ambiguous options when the bank paste arrives after fiscal evidence."""
    sample = evidence(date(2026, 1, 1))
    report = _match(client, list(sample.receipts), auto_link=True)
    assert report == Report(new=4, unmatched=3, cash_only=1)
    assert not api.snapshot().transactions
    rows = client.post(
        "/api/import/preview", json={"text": api.statement, "accountId": api.default_account()}
    ).json()["rows"]
    result = client.post(
        "/api/import/commit", json={"rows": rows, "accountId": api.default_account()}
    )
    assert result.json()["inserted"] == 2
    before = api.snapshot().transactions
    assert _match(client, [], auto_link=True) == Report(matched=1)
    first = next(t.id for t in before if t.description == "Lenta")
    options = client.get(f"{URL}/{first}").json()
    assert [r["receipt"]["key"] for r in options if r["linked"] == first] == ["0:1:0"]
    assert api.snapshot().transactions == before
    second = next(t.id for t in before if t.description == "Okey")
    pending = client.get(f"{URL}/{second}").json()
    assert {r["receipt"]["key"] for r in pending if r["linked"] is None} == {
        "0:2:0",
        "0:3:0",
        "0:4:0",
    }
