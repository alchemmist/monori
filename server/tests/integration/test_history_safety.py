# Copyright (c) 2026
"""Confirm and reverse history only against the ledger actually reviewed."""

import sqlite3
from contextlib import closing

import psycopg
import pytest
from fastapi.testclient import TestClient

from monori.common import JsonObject
from monori.server.app import db, transfer_service
from monori.server.app.routers import categories, rules
from monori.server.app.rules import Engine, load_engine
from monori.server.app.transfer_service import _detach_transfers
from monori.server.tests.conftest import Api, TransactionOptions, login_as

pytestmark = pytest.mark.integration


def _rule(category: int) -> JsonObject:
    return {
        "id": "a",
        "name": "Breakfast",
        "enabled": True,
        "category": category,
        "when": {
            "mode": "all",
            "nodes": [
                {"field": "description", "op": "contains", "value": "coffee"},
                {"field": "comment", "op": "equals", "value": "work"},
            ],
        },
    }


def _preview(client: TestClient) -> str:
    ruleset = client.get("/api/rules").json()
    return str(client.post("/api/rules/preview", json=ruleset).json()["token"])


def _apply(client: TestClient, token: str) -> str:
    assert client.post("/api/rules/apply", json={"token": token}).json() == {"updated": 1}
    event = client.get("/api/rules/activity").json()[0]
    return f"/api/rules/activity/{event['id']}/undo"


def test_keyword_history_requires_opt_in_for_custom_winner(api: Api, client: TestClient) -> None:
    """
    Even edits that leave the same winner invalidate the explicit override.
    """
    group = api.group("Food")
    winner = api.category("Work", group)
    target = api.category("Personal", group, "coffee")
    url = f"/api/categories/{target}/keyword-history"
    work = api.tx("2026-01-01", -100, TransactionOptions(description="Coffee", comment="work"))
    home = api.tx("2026-01-01", -200, TransactionOptions(description="Coffee"))
    before = client.post(url, json={}).json()["token"]
    rule = _rule(winner)
    saved = client.put("/api/rules", json={"revision": 0, "rules": [rule]}).json()
    assert client.post(url, json={"token": before, "includeConflicts": True}).status_code == 409
    assert api.tx_by(home).category_id is None
    preview = client.post(url, json={}).json()
    assert preview["conflicts"] == [
        {"id": work, "categoryId": None, "description": "Coffee", "categories": ["Work"]}
    ]
    assert client.post(url, json={"token": preview["token"]}).json() == preview
    assert api.tx_by(work).category_id is None
    assert api.tx_by(home).category_id == target

    stale = client.post(url, json={}).json()["token"]
    saved["rules"][0]["comment"] = "Receipt"
    assert client.put("/api/rules", json=saved).status_code == 200
    assert client.post(url, json={"token": stale, "includeConflicts": True}).status_code == 409
    assert api.tx_by(work).category_id is None
    fresh = client.post(url, json={}).json()["token"]
    assert client.post(url, json={"token": fresh, "includeConflicts": True}).status_code == 200
    assert api.tx_by(work).category_id == target
    assert api.tx_by(work).comment == "work"


def test_keyword_history_ignores_paused_and_losing_rules(api: Api, client: TestClient) -> None:
    group = api.group("Food")
    other = api.category("Other", group)
    target = api.category("Personal", group, "coffee")
    url = f"/api/categories/{target}/keyword-history"
    api.tx("2026-01-01", -100, TransactionOptions(description="Coffee", comment="work"))
    docs = [
        {**_rule(other), "id": "b", "enabled": False},
        _rule(target),
        {**_rule(other), "id": "c"},
    ]
    assert client.put("/api/rules", json={"revision": 0, "rules": docs}).status_code == 200
    preview = client.post(url, json={}).json()
    assert preview["uncategorized"] == 1
    assert preview["conflicts"] == []


def test_reused_category_id_invalidates_both_previews_and_undo(
    api: Api, client: TestClient
) -> None:
    group = api.group("Food")
    cat = api.category("Cafe", group, "coffee")
    tx = api.tx("2026-01-01", -100, TransactionOptions(description="Coffee"))
    url = f"/api/categories/{cat}/keyword-history"
    legacy = client.post(url, json={}).json()["token"]
    token = _preview(client)
    assert client.delete(f"/api/categories/{cat}").status_code == 200
    assert client.post(url, json={"token": legacy}).status_code == 409
    replacement = api.category("Cafe", group, "coffee")
    with closing(db.connect()) as c:
        if isinstance(c, sqlite3.Connection):
            assert replacement == cat
    cat = replacement
    assert client.post("/api/rules/apply", json={"token": token}).status_code == 409
    assert client.post(url, json={"token": legacy}).status_code == 409
    assert api.tx_by(tx).category_id is None
    undo = _apply(client, _preview(client))
    assert client.delete(f"/api/categories/{cat}").status_code == 200
    cat = api.category("Cafe", group, "coffee")
    assert client.patch(f"/api/transactions/{tx}", json={"categoryId": cat}).status_code == 200
    assert client.post(undo).status_code == 409
    assert api.tx_by(tx).category_id == cat


def test_undo_rejects_clear_then_restore(api: Api, client: TestClient) -> None:
    cat = api.category("Cafe", api.group("Food"), "coffee")
    tx = api.tx("2026-01-01", -100, TransactionOptions(description="Coffee"))
    undo = _apply(client, _preview(client))
    for value in (0, cat):
        assert (
            client.patch(f"/api/transactions/{tx}", json={"categoryId": value}).status_code == 200
        )
    assert client.post(undo).status_code == 409
    assert api.tx_by(tx).category_id == cat


def test_noop_save_preserves_undo_but_undo_invalidates_preview(
    api: Api, client: TestClient
) -> None:
    cat = api.category("Cafe", api.group("Food"))
    tx = api.tx("2026-01-01", -100, TransactionOptions(description="Coffee", comment="work"))
    saved = client.put("/api/rules", json={"revision": 0, "rules": [_rule(cat)]}).json()
    token = _preview(client)
    undo = _apply(client, token)
    events = client.get("/api/rules/activity").json()
    assert client.put("/api/rules", json=saved).json() == saved
    assert client.get("/api/rules/activity").json() == events
    assert client.post(undo).json() == {"updated": 1}
    assert client.post("/api/rules/apply", json={"token": token}).status_code == 409
    assert api.tx_by(tx).category_id is None


def test_keyword_history_rejects_replaced_transaction(api: Api, client: TestClient) -> None:
    cat = api.category("Cafe", api.group("Food"), "coffee")
    tx = api.tx("2026-01-01", -100, TransactionOptions(description="Coffee"))
    url = f"/api/categories/{cat}/keyword-history"
    token = client.post(url, json={}).json()["token"]
    assert client.delete(f"/api/transactions/{tx}").status_code == 200
    replacement = api.tx("2026-01-01", -900000, TransactionOptions(description="Coffee machine"))
    with closing(db.connect()) as c:
        if isinstance(c, sqlite3.Connection):
            assert replacement == tx
    assert client.post(url, json={"token": token}).status_code == 409
    assert api.tx_by(replacement).category_id is None


@pytest.mark.parametrize("endpoint", ["preview", "summary", "keywords"])
def test_history_reads_one_snapshot(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch, endpoint: str
) -> None:
    account = api.default_account()
    cat = api.category("Cafe", api.group("Food"), "coffee")
    with closing(db.connect()) as c:
        if isinstance(c, sqlite3.Connection):
            c.execute("PRAGMA journal_mode=WAL")

    def interleave(reader: db.DatabaseConnection, uid: int) -> Engine:
        engine = load_engine(reader, uid)
        with closing(db.connect()) as writer:
            writer.execute("DELETE FROM categories WHERE id=?", (cat,))
            writer.execute(
                "INSERT INTO transactions(account_id,date,description,amount,hash)"
                " VALUES(?,'2026-01-01','Coffee',-100,'abc')",
                (account,),
            )
            writer.commit()
        return engine

    token = None
    with monkeypatch.context() as patch:
        patch.setattr(categories if endpoint == "keywords" else rules, "load_engine", interleave)
        if endpoint == "keywords":
            url = f"/api/categories/{cat}/keyword-history"
            assert client.post(url, json={}).json()["uncategorized"] == 0
        elif endpoint == "summary":
            assert client.get("/api/rules/summary").json()["total"] == 0
        else:
            preview = client.post("/api/rules/preview", json={"revision": 0, "rules": []}).json()
            assert preview["rows"] == []
            token = preview["token"]
    assert len(api.snapshot().transactions) == 1
    if token is not None:
        assert client.post("/api/rules/apply", json={"token": token}).status_code == 409


def test_admin_deleting_transfer_leg_restores_rules_eligibility(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = client.get("/api/auth/me").json()["id"]
    cat = api.category("Cafe", api.group("Food"), "coffee")
    out = api.tx("2026-01-01", -100, TransactionOptions(description="Coffee", category_id=cat))
    incoming = api.tx("2026-01-01", 100, TransactionOptions(account_id=api.account("Card")))
    pair = {"outTxId": out, "inTxId": incoming}
    assert client.post("/api/transfers/link", json=pair).status_code == 200
    monkeypatch.setenv("MONORI_ADMIN_EMAILS", "admin@example.com")
    headers = login_as(client, "admin@example.com")
    url = f"/api/admin/users/{owner}/transactions/delete"
    assert client.post(url, headers=headers, json={"ids": [incoming, 999]}).status_code == 400
    assert api.tx_by(out).transfer_id is not None
    assert client.post(url, headers=headers, json={"ids": [incoming]}).json() == {"deleted": 1}
    assert api.snapshot().transfers == []
    assert api.tx_by(out).transfer_id is None
    assert api.tx_by(out).category_id == cat
    preview = client.post("/api/rules/preview", json={"revision": 0, "rules": []}).json()
    assert [row["id"] for row in preview["rows"]] == [out]


def test_concurrent_link_cannot_enter_between_detach_and_delete(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    uid = client.get("/api/auth/me").json()["id"]
    cat = api.category("Cafe", api.group("Food"))
    out = api.tx("2026-01-01", -100, TransactionOptions(category_id=cat))
    incoming = api.tx("2026-01-01", 100, TransactionOptions(account_id=api.account("Card")))
    attempts: list[int] = []

    def interleave(reader: db.DatabaseConnection, owner: int, selection: str) -> bool:
        result = _detach_transfers(reader, owner, selection)
        with closing(db.connect()) as writer:
            if isinstance(writer, sqlite3.Connection):
                writer.execute("PRAGMA busy_timeout=0")
                with pytest.raises(sqlite3.OperationalError, match="locked"):
                    transfer_service.link(writer, uid, transfer_service.LinkRequest(out, incoming))
            else:
                writer.execute("SET LOCAL lock_timeout='100ms'")
                with pytest.raises(psycopg.errors.LockNotAvailable):
                    db.begin_write(writer)
        attempts.append(owner)
        return result

    monkeypatch.setattr(transfer_service, "_detach_transfers", interleave)
    assert client.delete(f"/api/transactions/{incoming}").status_code == 200
    assert attempts == [uid]
    assert api.tx_by(out).transfer_id is None
    assert api.tx_by(out).category_id == cat
