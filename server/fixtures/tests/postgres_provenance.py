# Copyright (c) 2026
"""Verify statement replays and receipt decisions on the private migrated cluster."""

import sqlite3
from contextlib import closing

import psycopg
import pytest

from monori.server.app.pg_runtime import Connection
from monori.server.app.routers.fns_receipts import match_receipts
from monori.server.fixtures.postgres import seed
from monori.server.fixtures.story import generate
from monori.server.fixtures.tests.postgres import sign_in


def test_paste_replay_after_edit(pg_target: str, password: str) -> None:
    story = generate()
    copy = seed(story, password)
    client = sign_in("demo", password)
    account = copy.ids["account.main"]
    tid = copy.ids["statement.lenta"]
    before = client.get("/api/snapshot").json()
    imports = [r for r in before["transactions"] if r["source"] == "import"]
    assert [r["id"] for r in imports] == [tid, copy.ids["statement.okey"]]
    assert [r["amount"] for r in imports] == [-10000, -20000]
    assert all(r["accountId"] == account and r["categoryId"] == copy.ids["food"] for r in imports)
    body = {"accountId": account, "text": story.evidence.text}
    preview = client.post("/api/import/preview", json=body).json()
    assert preview["errors"] == []
    assert [r["duplicate"] for r in preview["rows"]] == [True, True]
    assert client.patch(f"/api/transactions/{tid}", json={"description": "Lenta picnic"}).is_success
    rows = client.post("/api/import/preview", json=body).json()["rows"]
    assert [r["duplicate"] for r in rows] == [True, True]
    result = client.post("/api/import/commit", json={"accountId": account, "rows": rows}).json()
    assert (result["inserted"], result["skipped"]) == (0, 2)
    assert not seed(story, password).created
    after = client.get("/api/snapshot").json()
    assert len(after["transactions"]) == len(before["transactions"])
    assert next(t["description"] for t in after["transactions"] if t["id"] == tid) == "Lenta picnic"
    with psycopg.connect(pg_target) as db:
        assert db.execute(
            "SELECT import_account_id,import_hash<>hash,batch_id FROM transactions WHERE id=%s",
            (tid,),
        ).fetchone() == (account, True, None)
        assert db.execute("SELECT count(*) FROM bank_connections").fetchone() == (0,)


def test_paste_account_and_occurrence_scope(password: str) -> None:
    story = generate()
    copy = seed(story, password)
    client = sign_in("demo", password)
    text = story.evidence.text * 2
    for destination, expected in [
        ("account.main", [True, True, False, False]),
        ("account.cash", [False] * 4),
    ]:
        response = client.post(
            "/api/import/preview", json={"text": text, "accountId": copy.ids[destination]}
        )
        assert [r["duplicate"] for r in response.json()["rows"]] == expected


def test_receipts_and_manual_choice(pg_target: str, password: str) -> None:
    story = generate()
    copy = seed(story, password)
    client = sign_in("demo", password)
    before = client.get("/api/snapshot").json()["transactions"]
    first = copy.ids["statement.lenta"]
    second = copy.ids["statement.okey"]
    options = client.get(f"/api/fns-receipts/{first}").json()
    assert len(options) == 4
    linked = [c for c in options if c["linked"] == first]
    assert len(linked) == 1
    assert not linked[0]["manual"]
    receipt = linked[0]["receipt"]
    assert (receipt["key"], receipt["amount"], receipt["total"]) == ("0:1:0", -10000, 12500)
    url = f"/api/fns-receipts/{second}"
    free = client.get(url).json()
    assert {c["receipt"]["key"]: c["receipt"]["amount"] for c in free} == {
        "0:2:0": -20000,
        "0:3:0": -20000,
        "0:4:0": 0,
    }
    assert all(c["linked"] is None for c in free)
    decision = {
        "previous": None,
        "key": "0:2:0",
        "link": True,
        "transaction_uid": free[0]["transaction_uid"],
    }
    assert client.put(url, json=decision).is_success
    assert client.put(url, json=decision).status_code == 409
    with closing(Connection(pg_target)) as db, db:
        repeat = match_receipts(db, copy.user_id, list(story.evidence.receipts), auto_link=True)
        assert repeat.new == 0
        assert repeat.matched == 0
    assert not seed(story, password).created
    current = client.get(url).json()
    assert [c["receipt"]["key"] for c in current if c["manual"] and c["linked"] == second] == [
        "0:2:0"
    ]
    assert client.get("/api/snapshot").json()["transactions"] == before
    other = seed(story, password, name="reviewer")
    assert client.get(f"/api/fns-receipts/{other.ids['statement.lenta']}").status_code == 404
    reviewer = sign_in("reviewer", password)
    choices = reviewer.get(f"/api/fns-receipts/{other.ids['statement.okey']}").json()
    assert len(choices) == 3
    assert all(c["linked"] is None and not c["manual"] for c in choices)


def test_receipt_failure_rolls_back_imports(pg_target: str, password: str) -> None:
    with psycopg.connect(pg_target) as db:
        db.execute("ALTER TABLE fns_receipts ADD CONSTRAINT reject_cash CHECK(receipt_id<>'0:4:0')")
    with pytest.raises(sqlite3.IntegrityError, match="integrity constraint"):
        seed(generate(), password)
    with psycopg.connect(pg_target) as db:
        assert db.execute("SELECT count(*) FROM transactions").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM fns_receipts").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM users").fetchone() == (0,)
