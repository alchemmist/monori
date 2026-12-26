# Copyright (c) 2026
"""Exercise native FNS connections without using a real phone or a network session."""

from contextlib import closing
from dataclasses import replace
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from fastapi.testclient import TestClient

import monori.server.app.connectors.fake
from monori.common import JsonObject
from monori.server.app.connectors.base import (
    ConnectorChallenge,
    ConnectorError,
    PublicConnectorError,
    SmsRequiredError,
    SyncResult,
)
from monori.server.app.connectors.fns import FnsConnector
from monori.server.app.deps import conn
from monori.server.app.fns import Receipt
from monori.server.app.routers import connections
from monori.server.app.routers.connections import _claim_fns, _load
from monori.server.app.sync_runner import LocalRunner, NoPendingLoginError, SyncRequest
from monori.server.tests.conftest import Api, login_as
from monori.server.tests.sync_worker import remote_runner

pytestmark = pytest.mark.integration
URL = "/api/connections"
LOGIN = {"phone": "+70000000000", "consent": "yes"}
ITEM = Receipt("1:2:3", "2026-03-01T10:00:00", 10000, -7250, 1, "Shop", "123", "Market")
SESSION = {"refreshToken": "test-session"}
PULL = SyncResult(rows=[], session=SESSION, receipts=[ITEM])


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Replace only the worker boundary, leaving auth, leases and persistence intact."""
    monkeypatch.setenv("MONORI_ENCRYPTION_KEY", Fernet.generate_key().decode())
    for flag in ("SYNC_SCHEDULES", "MANUAL_PERIODS", "VERIFIED_REFRESH", "SYNC_BACKGROUND"):
        monkeypatch.setenv("MONORI_" + flag, "1")
    worker = Mock()
    worker.start.return_value = PULL
    monkeypatch.setattr(connections, "get_runner", lambda: worker)
    return worker


def _connect(client: TestClient, *, auto: bool = False) -> str:
    credentials = {**LOGIN, "auto_link": "yes" if auto else "no"}
    response = client.post(
        URL, json={"bank": "fns", "kind": "playwright", "credentials": credentials}
    )
    assert response.status_code == 200, response.text
    assert LOGIN["phone"] not in response.text
    return f"{URL}/{response.json()['id']}"


def test_fns_login_and_incremental_sync(client: TestClient, api: Api, runner: Mock) -> None:
    """No linked bank account or imported ledger batch is required, even for an OTP."""
    tx = api.tx("2026-03-01T10:00:00", -7250)
    before = api.tx_by(tx)
    url = _connect(client, auto=True)
    runner.start.side_effect = [
        SmsRequiredError(ConnectorChallenge(kind="captcha", prompt="Confirm")),
        PULL,
    ]
    runner.resume.side_effect = [
        SmsRequiredError(ConnectorChallenge(kind="code", prompt="Code")),
        PULL,
    ]
    assert client.post(url + "/sms", json={"code": "wrong"}).status_code == 409
    assert client.post(url + "/sync").json()["challenge"]["kind"] == "captcha"
    first = runner.start.call_args.args[0]
    assert first.since is None
    assert first.session is None
    assert first.account_ref is None
    assert (
        client.post(url + "/sms", json={"code": "click:10:15"}).json()["challenge"]["kind"]
        == "code"
    )
    result = client.post(url + "/sms", json={"code": "012345"})
    assert result.status_code == 200, result.text
    assert SESSION["refreshToken"] not in result.text
    assert result.json()["receipts"]["matched"] == result.json()["inserted"] == 1
    assert client.get(f"/api/fns-receipts/{tx}").json()[0]["linked"] == tx
    again = client.post(url + "/sync").json()
    assert again["inserted"] == 0
    assert again["skipped"] == 1
    assert not again["accounts"]
    second = runner.start.call_args.args[0]
    assert second.since
    assert second.session == SESSION
    assert api.tx_by(tx) == before
    client.headers.update(login_as(client, "another@example.com"))
    assert client.post(url + "/sync").status_code == 404
    assert runner.start.call_count == 2


def test_mixed_fiscal_operations_advance_cursor(
    client: TestClient, api: Api, runner: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run the connector's incremental parser and commit a mixed fiscal page atomically."""
    url = _connect(client) + "/sync"
    tx = api.tx("2026-03-01T10:00:00", -7250)
    runner.start.return_value = SyncResult([], session=SESSION, receipts=[])
    assert client.post(url).is_success
    baseline = client.get("/api/snapshot").json()["connections"][0]["lastSync"]
    later = "2030-01-02T00:00:00"
    monkeypatch.setattr(connections, "_now", lambda: later)
    operations = [1, 3, 4]
    page = {"receipts": [{"key": str(op)} for op in operations], "hasMore": False}
    records = [
        {
            "fiscalDriveNumber": "001",
            "fiscalDocumentNumber": op,
            "fiscalSign": "03",
            "operationType": op,
            "dateTime": "2026-03-01T10:00:00",
            "totalSum": 100,
            "ecashTotalSum": 72.50,
        }
        for op in operations
    ]
    monkeypatch.setattr(FnsConnector, "_post", Mock(side_effect=[page, *records]))

    def pull(request: SyncRequest) -> SyncResult:
        assert request.since == baseline
        return FnsConnector(request.credentials, request.session).sync(request.since)

    runner.start.side_effect = pull
    response = client.post(url)
    assert response.status_code == 200, response.text
    assert response.json()["inserted"] == 3
    items = [entry["receipt"] for entry in client.get(f"/api/fns-receipts/{tx}").json()]
    assert {item["operation"]: item["amount"] for item in items} == {1: -7250, 3: 7250, 4: -7250}
    assert client.get("/api/snapshot").json()["connections"][0]["lastSync"] == later


def test_fns_validation_and_conflict(
    client: TestClient, api: Api, runner: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep the rotated session on conflict without advancing the cursor or saving receipts."""
    body = {"bank": "fns", "kind": "playwright", "credentials": {"phone": LOGIN["phone"]}}
    assert client.post(URL, json=body).status_code == 400
    url = _connect(client)
    assert client.post(URL, json={**body, "credentials": LOGIN}).status_code == 409
    binding = {"connectionId": int(url.rsplit("/", 1)[1])}
    assert client.patch(f"/api/accounts/{api.default_account()}", json=binding).status_code == 400
    period = {"period": {"kind": "incremental"}}
    assert client.post(url + "/sync", json=period).status_code == 422
    tx = api.tx("2026-03-01T10:00:00", -7250)
    assert client.post(url + "/sync").is_success
    baseline = client.get("/api/snapshot").json()["connections"][0]["lastSync"]
    monkeypatch.setattr(connections, "_now", lambda: "2030-01-02T00:00:00")
    runner.start.return_value = SyncResult(
        rows=[],
        session={"refreshToken": "changed"},
        receipts=[replace(ITEM, key="new"), replace(ITEM, amount=-1)],
    )
    conflict = client.post(url + "/sync")
    assert conflict.status_code == 409
    assert (
        conflict.json()["detail"]
        == f"Receipt {ITEM.key} has different metadata. Sync was not saved."
    )
    entries = client.get(f"/api/fns-receipts/{tx}").json()
    assert len(entries) == 1
    assert entries[0]["linked"] is None
    runner.start.return_value = SyncResult(rows=[])
    assert client.post(url + "/sync").status_code == 502
    assert client.get("/api/snapshot").json()["connections"][0]["status"] == "error"
    assert runner.start.call_args.args[0].session == {"refreshToken": "changed"}
    assert runner.start.call_args.args[0].since == baseline
    assert client.delete(url).is_success
    assert client.get(f"/api/fns-receipts/{tx}").json() == entries


def test_bank_rejects_receipt_payload(client: TestClient, api: Api, runner: Mock) -> None:
    """Reject a misrouted worker result rather than recording a successful empty bank sync."""
    result = client.post(
        URL,
        json={
            "bank": "fake",
            "kind": "fake",
            "credentials": {"phone": LOGIN["phone"], "password": "pw"},
        },
    )
    cid = result.json()["id"]
    assert client.patch(
        f"/api/accounts/{api.default_account()}", json={"connectionId": cid}
    ).is_success
    assert client.post(f"{URL}/{cid}/sync").status_code == 502
    runner.start.assert_called_once()


@pytest.mark.parametrize(
    ("error", "outcome"),
    [
        (ConnectorError("timeout"), "failed"),
        (
            PublicConnectorError("Sign in to FNS manually to confirm this connection."),
            "confirmation_required",
        ),
    ],
)
def test_scheduled_failure(
    client: TestClient, runner: Mock, error: ConnectorError, outcome: str
) -> None:
    """A provider outage does not mean that credentials need replacing."""
    url = _connect(client)
    path = url + "/sync/schedule"
    assert client.post(url + "/sync").is_success
    assert client.put(path, json={"hours": 6}).is_success
    with closing(conn()) as db:
        db.execute("UPDATE sync_schedules SET next_at=1")
        db.commit()
    runner.start.side_effect = error
    connections.schedule_tick()
    assert client.get(path).json()["outcome"] == outcome


def test_fns_schedule(client: TestClient, runner: Mock) -> None:
    """Only a verified session can be scheduled, and no credentials leave on a tick."""
    url = _connect(client)
    path = url + "/sync/schedule"
    assert client.put(path, json={"hours": 6}).status_code == 409
    assert client.post(url + "/sync").is_success
    baseline = client.get("/api/snapshot").json()["connections"][0]["lastSync"]
    assert client.put(path, json={"hours": 6}).json()["enabled"]
    with closing(conn()) as db:
        db.execute("UPDATE sync_schedules SET next_at=1")
        db.commit()
    connections.schedule_tick()
    assert runner.start.call_count == 2
    request = runner.start.call_args.args[0]
    assert request.credentials == {}
    assert request.session == SESSION
    assert request.since == baseline
    assert request.receipt_plan is None
    assert client.get(path).json()["outcome"] == "completed"
    challenge = SmsRequiredError(ConnectorChallenge(kind="code", prompt="Code"))
    challenge.checkpoint = {"refreshToken": "rotated"}
    runner.start.side_effect = challenge
    with closing(conn()) as db:
        db.execute("UPDATE sync_schedules SET next_at=1")
        db.commit()
    connections.schedule_tick()
    assert client.get(path).json()["outcome"] == "confirmation_required"
    runner.cancel.assert_called_once()
    saved = client.get("/api/snapshot").json()["connections"][0]
    assert saved["status"] == "error"
    assert client.post(url + "/sms", json={"code": "000000"}).status_code == 409
    runner.start.side_effect = None
    assert client.post(url + "/sync").is_success
    assert runner.start.call_args.args[0].session == challenge.checkpoint
    assert client.patch(url, json={"credentials": LOGIN}).is_success
    assert client.get(path).json() is None


@pytest.mark.usefixtures("runner")
def test_fns_stale_claim(client: TestClient) -> None:
    """Never send a stale login to a worker or dispatch a schedule without a session."""
    url = _connect(client)
    cid = int(url.rsplit("/", 1)[1])
    uid = client.get("/api/auth/me").json()["id"]
    with closing(conn()) as db:
        row = _load(db, cid, uid)
        with pytest.raises(HTTPException, match="confirmation required"):
            _claim_fns(db, uid, row, uuid4())
        db.rollback()
        assert client.patch(url, json={"credentials": LOGIN}).is_success
        with pytest.raises(HTTPException, match="connection changed"):
            _claim_fns(db, uid, row, None)
        db.rollback()


def test_fns_expired_challenge(client: TestClient, runner: Mock) -> None:
    """A discarded worker cannot accept a code from an older login."""
    url = _connect(client)
    runner.start.side_effect = SmsRequiredError(ConnectorChallenge(kind="code", prompt="Code"))
    assert client.post(url + "/sync").is_success
    runner.resume.side_effect = NoPendingLoginError
    assert client.post(url + "/sms", json={"code": "012345"}).status_code == 409


def test_fns_advertises_only_foreground_periods(
    client: TestClient, runner: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    def options() -> dict[str, dict[str, str]]:
        available = client.get(URL + "/available").json()
        return next(item for item in available if item["bank"] == "fns")

    monkeypatch.setenv("MONORI_MANUAL_PERIODS", "0")
    assert options()["manualPeriods"]["timezone"] == "Europe/Moscow"
    assert not {"verifiedRefresh", "backgroundSync", "archiveSync"}.intersection(options())
    url = _connect(client) + "/sync"
    period = {"period": {"kind": "preset", "value": "last_month"}}
    assert client.post(url + "?background=true", json=period).status_code == 422
    assert client.post(url, json={**period, "accountId": 1}).status_code == 422
    assert client.post(url, json={"period": {"kind": "all_available"}}).status_code == 422
    runner.start.assert_not_called()
    assert client.post(url, json=period).is_success
    assert client.get("/api/snapshot").json()["connections"][0]["lastSync"] is None
    assert client.post(url).is_success
    assert runner.start.call_args.args[0].since is None
    assert runner.start.call_args.args[0].receipt_plan is None


@pytest.mark.parametrize("remote", [False, True])
def test_fns_history_preserves_incremental_cursor_after_login(
    client: TestClient, runner: Mock, monkeypatch: pytest.MonkeyPatch, *, remote: bool
) -> None:
    monkeypatch.delenv("MONORI_MANUAL_PERIODS")
    url = _connect(client)
    runner.start.return_value = SyncResult([], session=SESSION, receipts=[])
    monkeypatch.setattr(connections, "_now", lambda: "2026-03-15T00:00:00")
    assert client.post(url + "/sync").is_success
    monkeypatch.setattr(connections, "_now", lambda: "2026-05-01T00:00:00")
    worker = remote_runner() if remote else LocalRunner()
    monkeypatch.setattr(connections, "get_runner", lambda: worker)
    queries: list[JsonObject] = []

    def post(
        connector: FnsConnector, _client: httpx.Client, path: str, payload: JsonObject
    ) -> JsonObject:
        if path == "receipt":
            if not queries:
                connector.ask_sms(ConnectorChallenge(kind="code", prompt="Code"))
            queries.append(payload)
            keys = {1: ["1"], 2: ["1", "2"], 3: ["3"]}[len(queries)]
            return {"receipts": [{"key": key} for key in keys], "hasMore": False}
        dates = {"1": "2018-03-01", "2": "2014-12-01", "3": "2026-04-01"}
        return {
            "fiscalDriveNumber": "001",
            "fiscalDocumentNumber": payload["key"],
            "fiscalSign": "03",
            "operationType": 1,
            "dateTime": dates[str(payload["key"])] + "T00:00:00",
            "totalSum": 100,
            "ecashTotalSum": 72,
        }

    monkeypatch.setattr(FnsConnector, "_post", post)
    custom = {"kind": "custom", "start": "2018-03-01", "end": "2018-03-02"}
    response = client.post(url + "/sync", json={"period": custom})
    assert response.json()["status"] == "awaiting_sms"
    assert client.post(url + "/sms", json={"code": "000000"}).json()["inserted"] == 1
    assert client.get("/api/snapshot").json()["connections"][0]["lastSync"] == "2026-03-15T00:00:00"
    assert queries[0]["dateFrom"] == "2018-03-01"
    assert queries[0]["dateTo"] == "2018-03-02"
    today = next(
        option["manualPeriods"]["today"]
        for option in client.get(URL + "/available").json()
        if option["bank"] == "fns"
    )
    history = {"kind": "custom", "start": "2000-01-01", "end": today}
    again = client.post(
        url + "/sync", json={"period": history}, headers={"Idempotency-Key": str(uuid4())}
    )
    assert again.json()["inserted"] == 1
    assert again.json()["skipped"] == 1
    assert queries[1]["dateFrom"] == "2000-01-01"
    assert queries[1]["dateTo"] == today
    assert client.post(url + "/sync").json()["inserted"] == 1
    assert queries[2]["dateFrom"] == "2026-03-08"
    assert client.get("/api/snapshot").json()["connections"][0]["lastSync"] == "2026-05-01T00:00:00"
