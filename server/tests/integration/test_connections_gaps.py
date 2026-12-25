# Copyright (c) 2026
"""Integration survivors for connection sync edge branches, on real HTTP."""

from typing import ClassVar, override

import pytest
from fastapi.testclient import TestClient

import os

import pytest as _pytest

import monori.server.app.connectors.fake  # noqa: F401  (registers the fake connector)

_SQLITE_ONLY = _pytest.mark.skipif(
    "MONORI_TEST_CLUSTER" in os.environ, reason="SQLite credential storage only"
)
import monori.server.app.db as dbmod
from monori.server.app import crypto
from monori.server.app.connectors import base
from monori.server.app.connectors.base import (
    ConnectorChallenge,
    ConnectorError,
    SmsRequiredError,
    SyncResult,
    SyncRow,
)
from monori.server.tests.conftest import AccountOptions, Api


class RetryConnector(base.Connector):
    """First sync asks for a code; every later feed still names one unknown tail."""

    bank = "retry"
    kind = "retry"
    hidden = True
    resumed: ClassVar[list[SyncRow]] = [
        SyncRow("2026-04-01T09:00:00", -100, "A", "", "", "*1111"),
        SyncRow("2026-04-01T11:00:00", -300, "C", "", "", "*5555"),
    ]
    fed: ClassVar[list[SyncRow]] = [
        SyncRow("2026-04-01T10:00:00", -200, "B", "", "", "*2947"),
        SyncRow("2026-04-02T11:00:00", -400, "D", "", "", "*5555"),
    ]

    @override
    def sync(self, since: str | None = None) -> SyncResult:
        """Handle sync."""
        session = self.session
        if session and session.get("token"):
            return SyncResult(list(self.fed), session=session)
        self._pending = True
        raise SmsRequiredError(
            ConnectorChallenge(kind="code", prompt="Enter the code sent by the bank.")
        )

    @override
    def resume_sync(self, code: str) -> SyncResult:
        """Handle resume sync."""
        if not getattr(self, "_pending", False):
            msg = "no login in progress"
            raise ConnectorError(msg)
        return SyncResult(list(self.resumed), session={"token": "ok"})


class RefConnector(base.Connector):
    """A feed whose rows already carry the bank's operation identifier."""

    bank = "refbank"
    kind = "refbank"
    hidden = True
    rows: ClassVar[list[SyncRow]] = [
        SyncRow("2026-05-01T09:00:00", -350, "Lenta", "", "", "*1111", bank_operation="op-1"),
        SyncRow("2026-05-01T10:00:00", 41000, "Salary", "", "", "*1111", bank_operation="op-2"),
    ]

    @override
    def sync(self, since: str | None = None) -> SyncResult:
        """Handle sync."""
        session = self.session
        if session and session.get("token"):
            return SyncResult(list(self.rows), session=session)
        self._pending = True
        raise SmsRequiredError(
            ConnectorChallenge(kind="code", prompt="Enter the code sent by the bank.")
        )

    @override
    def resume_sync(self, code: str) -> SyncResult:
        """Handle resume sync."""
        return SyncResult(list(self.rows), session={"token": "ok"})


def _create(client: TestClient, bank: str, credentials: dict[str, str]) -> int:
    r = client.post("/api/connections", json={"bank": bank, "kind": bank, "credentials": credentials})
    assert r.status_code == 200, r.text
    return r.json()["id"]


@_SQLITE_ONLY
def test_legacy_sync_rewrites_pre_code_credentials(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(base.REGISTRY, ("retry", "retry"), RetryConnector)
    account = api.default_account()
    cid = _create(client, "retry", {"phone": "+79990001122"})

    # Rewrite the row the way older databases kept it: encrypted creds with no code.
    db = dbmod.connect(db_path := dbmod.DB_PATH)
    creds = crypto.decrypt(db.execute("SELECT credentials_encrypted FROM bank_connections").fetchone()[0])
    creds.pop("code")
    db.execute(
        "UPDATE bank_connections SET credentials_encrypted=? WHERE id=?",
        (crypto.encrypt(creds), cid),
    )
    db.commit()
    db.close()

    link = client.patch(f"/api/accounts/{account}", json={"connectionId": cid})
    assert link.status_code == 200, link.text

    body = client.post(f"/api/connections/{cid}/sync").json()
    assert body["status"] == "awaiting_sms"

    db = dbmod.connect(db_path)
    restored = crypto.decrypt(
        db.execute("SELECT credentials_encrypted FROM bank_connections WHERE id=?", (cid,)).fetchone()[0]
    )
    db.close()
    assert restored["code"].isdigit()

    sms = client.post(f"/api/connections/{cid}/sms", json={"code": "0000"})
    assert sms.status_code == 200, sms.text
    assert sms.json()["status"] == "connected"

    db = dbmod.connect(db_path)
    db.execute(
        "UPDATE bank_connections SET credentials_encrypted=? WHERE id=?",
        (crypto.encrypt({}), cid),
    )
    db.commit()
    db.close()
    replay = client.post(f"/api/connections/{cid}/sync")
    assert replay.status_code == 400, replay.text
    assert replay.json()["detail"] == "connection has no credentials"


def test_sms_without_linked_accounts_is_rejected(api: Api, client: TestClient) -> None:
    _create(client, "fake", {"phone": "+79990001122", "password": "pw"})
    cid = _create(client, "fake", {"phone": "+70000000000", "password": "pw"})
    r = client.post(f"/api/connections/{cid}/sms", json={"code": "0000"})
    assert r.status_code == 400, r.text
    assert r.json()["detail"] == "no accounts are linked to this connection"


@_SQLITE_ONLY
def test_conflicting_sync_ancestry_is_captured_before_commit(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(base.REGISTRY, ("refbank", "refbank"), RefConnector)
    account = api.default_account()
    cid = _create(client, "refbank", {"phone": "+79990001133"})
    link = client.patch(f"/api/accounts/{account}", json={"connectionId": cid})
    assert link.status_code == 200, link.text
    client.post(f"/api/connections/{cid}/sync")

    sms = client.post(f"/api/connections/{cid}/sms", json={"code": "0000"})
    assert sms.status_code == 200, sms.text
    body = sms.json()
    assert body["status"] == "connected"
    assert body["inserted"] == 2

    sync = client.post(f"/api/connections/{cid}/sync").json()
    assert sync["inserted"] == 0

    db = dbmod.connect(dbmod.DB_PATH)
    refs = [
        row[0]
        for row in db.execute(
            "SELECT description FROM transactions ORDER BY id"
        ).fetchall()
    ]
    db.close()
    assert "Lenta" in refs[0]


def test_resumed_sync_merges_unmapped_tails_of_remaining_accounts(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(base.REGISTRY, ("retry", "retry"), RetryConnector)
    main = api.default_account()
    other = api.account("Other card", AccountOptions(card_tails=["2947"]))
    cid = _create(client, "retry", {"phone": "+79990001144"})
    for account in (main, other):
        r = client.patch(f"/api/accounts/{account}", json={"connectionId": cid})
        assert r.status_code == 200, r.text

    first = client.post(f"/api/connections/{cid}/sync").json()
    assert first["status"] == "awaiting_sms"

    sms = client.post(f"/api/connections/{cid}/sms", json={"code": "0000"})
    assert sms.status_code == 200, sms.text
    body = sms.json()
    assert body["status"] == "connected"
    assert {"tail": "5555", "rows": 2} in body["unmappedTails"]
