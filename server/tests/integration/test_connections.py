# Copyright (c) 2026
from pathlib import Path
from typing import ClassVar, override
from unittest.mock import Mock

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from httpx2 import Response as HTTPXResponse
from pydantic import TypeAdapter

import monori.server.app.connectors.fake
import monori.server.app.db as dbmod
from monori.common import JsonObject
from monori.server.app.connectors import base
from monori.server.app.connectors.base import (
    ConnectorChallenge,
    PublicConnectorError,
    SmsRequiredError,
    SyncResult,
    SyncRow,
)
from monori.server.app.connectors.yandex_pay import YandexPayConnector
from monori.server.app.routers import connections
from monori.server.app.routers.connections import ConnectionResponse
from monori.server.app.sync_runner import SyncRequest
from monori.server.tests.conftest import AccountOptions, Api


@pytest.fixture(autouse=True)
def keyed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MONORI_ENCRYPTION_KEY", Fernet.generate_key().decode())


def _connect(client: TestClient, account_id: int | None) -> HTTPXResponse:
    r = client.post(
        "/api/connections",
        json={
            "bank": "fake",
            "kind": "fake",
            "credentials": {"phone": "+70000000000", "password": "pw"},
        },
    )
    if r.status_code == 200 and account_id is not None:
        link = client.patch(f"/api/accounts/{account_id}", json={"connectionId": r.json()["id"]})
        assert link.status_code == 200, link.text
    return r


def test_create_auto_provisions_encryption_key(
    api: Api,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    monkeypatch.delenv("MONORI_ENCRYPTION_KEY", raising=False)
    r = _connect(client, api.default_account())
    assert r.status_code == 200, r.text


def test_create_rejects_unknown_bank(client: TestClient) -> None:
    r = client.post(
        "/api/connections",
        json={
            "bank": "nope",
            "kind": "nope",
            "credentials": {"phone": "+7", "password": "p"},
        },
    )
    assert r.status_code == 400


def test_connection_appears_in_snapshot_without_secrets(
    api: Api,
    client: TestClient,
) -> None:
    r = _connect(client, api.default_account())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "disconnected"
    assert body["hasCredentials"] is True
    assert "credentials" not in body
    assert "credentials_encrypted" not in body
    conns = api.snapshot().connections
    assert len(conns) == 1
    assert conns[0].bank == "fake"


def test_two_phase_sync_then_incremental_dedup(api: Api, client: TestClient) -> None:
    acct = api.default_account()

    inc = api.group("Income", kind="income")
    exp = api.group("Spending", kind="expense")
    salary_cat = api.category("Salary", inc, keywords="salary")
    food_cat = api.category("Food", exp, keywords="lenta")
    cid = _connect(client, acct).json()["id"]

    r = client.post(f"/api/connections/{cid}/sync")
    assert r.json()["status"] == "awaiting_sms"
    assert api.snapshot().connections[0].status == "awaiting_sms"

    r = client.post(f"/api/connections/{cid}/sms", json={"code": "9999"})
    assert r.status_code == 502
    assert api.snapshot().connections[0].status == "error"

    assert client.post(f"/api/connections/{cid}/sms", json={"code": "0000"}).status_code == 409

    client.post(f"/api/connections/{cid}/sync")
    r = client.post(f"/api/connections/{cid}/sms", json={"code": "0000"})
    body = r.json()
    assert body["status"] == "connected"
    assert body["inserted"] == 2
    assert body["skipped"] == 0
    assert body["dateFrom"] == "2026-02-01T09:00:00"
    assert body["dateTo"] == "2026-02-02T12:30:00"
    assert body["accounts"][0]["batchId"] is not None

    snap = api.snapshot()
    synced = [transaction for transaction in snap.transactions if transaction.source == "sync"]
    assert len(synced) == 2
    assert all(transaction.account_id == acct for transaction in synced)

    by_desc = {transaction.description: transaction for transaction in synced}
    assert by_desc["Lenta"].category_id == food_cat
    assert by_desc["Salary"].category_id == salary_cat
    assert snap.connections[0].status == "connected"
    assert snap.connections[0].last_sync is not None

    r = client.post(f"/api/connections/{cid}/sync")
    body = r.json()
    assert body["status"] == "connected"
    assert body["inserted"] == 0
    assert body["skipped"] == 2


def test_public_connector_error_is_returned_to_client(
    api: Api,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    message = "Start bank sync again."

    class PublicFailureRunner:
        def start(self, _request: SyncRequest) -> SyncResult:
            raise PublicConnectorError(message)

    cid = _connect(client, api.default_account()).json()["id"]
    monkeypatch.setattr(connections, "get_runner", PublicFailureRunner)

    response = client.post(f"/api/connections/{cid}/sync")

    assert response.status_code == 502
    assert response.json()["detail"] == message


def test_sms_without_pending_login_conflicts(api: Api, client: TestClient) -> None:
    cid = _connect(client, api.default_account()).json()["id"]
    r = client.post(f"/api/connections/{cid}/sms", json={"code": "0000"})
    assert r.status_code == 409


def test_cancel_clears_pending_login(api: Api, client: TestClient) -> None:
    cid = _connect(client, api.default_account()).json()["id"]
    assert client.post(f"/api/connections/{cid}/sync").json()["status"] == "awaiting_sms"
    assert client.post(f"/api/connections/{cid}/cancel").status_code == 200
    assert api.snapshot().connections[0].status == "disconnected"

    assert client.post(f"/api/connections/{cid}/sms", json={"code": "0000"}).status_code == 409


def test_resync_replaces_pending_login(api: Api, client: TestClient) -> None:
    cid = _connect(client, api.default_account()).json()["id"]
    assert client.post(f"/api/connections/{cid}/sync").json()["status"] == "awaiting_sms"

    assert client.post(f"/api/connections/{cid}/sync").json()["status"] == "awaiting_sms"
    assert client.post(f"/api/connections/{cid}/sms", json={"code": "0000"}).json()["status"] == (
        "connected"
    )


def test_delete_connection(api: Api, client: TestClient) -> None:
    cid = _connect(client, api.default_account()).json()["id"]
    assert client.delete(f"/api/connections/{cid}").status_code == 200
    assert api.snapshot().connections == []


class RetryOtpConnector(base.Connector):
    bank = "retryotp"
    kind = "retryotp"
    hidden = True

    def __init__(
        self,
        credentials: JsonObject,
        session: JsonObject | None = None,
        account_ref: str | None = None,
    ) -> None:
        self.credentials = credentials
        self.session = session
        self.account_ref = account_ref

    @override
    def sync(self, since: str | None = None) -> SyncResult:
        msg = "code sent"
        raise SmsRequiredError(ConnectorChallenge(kind="code", prompt=msg))

    @override
    def resume_sync(self, code: str) -> SyncResult:
        if code != "4242":
            msg = "the bank rejected the code — check it and try again"
            raise SmsRequiredError(ConnectorChallenge(kind="code", prompt=msg))
        return SyncResult([], session=None)

    @override
    def close(self) -> None:
        pass


def test_rejected_code_stays_awaiting(
    api: Api,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(base.REGISTRY, ("retryotp", "retryotp"), RetryOtpConnector)
    cid = client.post(
        "/api/connections",
        json={
            "bank": "retryotp",
            "kind": "retryotp",
            "credentials": {"phone": "+70000000000", "password": "pw"},
        },
    ).json()["id"]
    r = client.patch(f"/api/accounts/{api.default_account()}", json={"connectionId": cid})
    assert r.status_code == 200, r.text
    assert client.post(f"/api/connections/{cid}/sync").json()["status"] == "awaiting_sms"

    r = client.post(f"/api/connections/{cid}/sms", json={"code": "1111"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "awaiting_sms"
    assert body["message"] == connections.CODE_REJECTED
    assert api.snapshot().connections[0].status == "awaiting_sms"

    assert client.post(f"/api/connections/{cid}/sms", json={"code": "4242"}).json()["status"] == (
        "connected"
    )


class RefRequiredConnector(RetryOtpConnector):
    bank = "refreq"
    kind = "refreq"
    account_params: ClassVar[list[base.ConnectorParam]] = [
        base.ConnectorParam(name="account", required=True)
    ]

    @override
    def sync(self, since: str | None = None) -> SyncResult:
        return SyncResult([], session=None)


def test_sync_requires_bank_ref_when_connector_demands_it(
    api: Api,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(base.REGISTRY, ("refreq", "refreq"), RefRequiredConnector)
    cid = client.post(
        "/api/connections",
        json={
            "bank": "refreq",
            "kind": "refreq",
            "credentials": {"phone": "+70000000000", "password": "pw"},
        },
    ).json()["id"]
    acct = api.default_account()
    assert client.patch(f"/api/accounts/{acct}", json={"connectionId": cid}).status_code == 200

    r = client.post(f"/api/connections/{cid}/sync")
    assert r.status_code == 400
    assert "bank account id" in r.json()["detail"]

    assert client.patch(f"/api/accounts/{acct}", json={"bankRef": "5858870594"}).status_code == 200
    assert client.post(f"/api/connections/{cid}/sync").json()["status"] == "connected"


def test_available_lists_connectors_with_params(client: TestClient) -> None:
    r = client.get("/api/connections/available")
    assert r.status_code == 200
    banks = {c["bank"]: c for c in r.json()}
    assert "fake" not in banks
    tbank = banks["tbank"]
    assert tbank["label"] == "T-Bank (browser sync)"
    assert {p["name"] for p in tbank["connectionParams"]} == {"phone", "password"}
    assert [p["name"] for p in tbank["accountParams"]] == ["account"]


def test_one_connection_syncs_multiple_accounts(api: Api, client: TestClient) -> None:
    a1 = api.default_account()
    a2 = api.account("Savings")
    cid = _connect(client, a1).json()["id"]
    r = client.patch(f"/api/accounts/{a2}", json={"connectionId": cid, "bankRef": " 8121254731 "})
    assert r.status_code == 200
    snap = api.snapshot()
    linked = {account.id: account for account in snap.accounts}
    assert linked[a1].connection_id == cid
    assert linked[a2].connection_id == cid
    assert linked[a2].bank_ref == "8121254731"

    assert client.post(f"/api/connections/{cid}/sync").json()["status"] == "awaiting_sms"
    body = client.post(f"/api/connections/{cid}/sms", json={"code": "0000"}).json()
    assert body["status"] == "connected"
    assert len(body["accounts"]) == 2
    assert {r["accountId"] for r in body["accounts"]} == {a1, a2}
    assert body["inserted"] == 4
    per_account = {r["accountId"]: r for r in body["accounts"]}
    assert per_account[a1]["inserted"] == 2
    assert per_account[a2]["inserted"] == 2
    assert per_account[a1]["batchId"] != per_account[a2]["batchId"]
    txs = api.snapshot().transactions
    assert len([transaction for transaction in txs if transaction.account_id == a1]) == 2
    assert len([transaction for transaction in txs if transaction.account_id == a2]) == 2


def test_sync_requires_a_linked_account(client: TestClient) -> None:
    r = client.post(
        "/api/connections",
        json={
            "bank": "fake",
            "kind": "fake",
            "credentials": {"phone": "+70000000000", "password": "pw"},
        },
    )
    cid = r.json()["id"]
    r = client.post(f"/api/connections/{cid}/sync")
    assert r.status_code == 400
    assert "linked" in r.json()["detail"]


def test_delete_connection_unlinks_accounts(api: Api, client: TestClient) -> None:
    a1 = api.default_account()
    cid = _connect(client, a1).json()["id"]
    assert api.snapshot().accounts[0].connection_id == cid
    client.delete(f"/api/connections/{cid}")
    snap = api.snapshot()
    assert snap.connections == []
    assert snap.accounts[0].connection_id is None


def test_unlink_account_via_patch(api: Api, client: TestClient) -> None:
    a1 = api.default_account()
    _connect(client, a1)
    r = client.patch(f"/api/accounts/{a1}", json={"connectionId": 0})
    assert r.status_code == 200
    assert api.snapshot().accounts[0].connection_id is None
    assert len(api.snapshot().connections) == 1


def test_link_rejects_unknown_connection(api: Api, client: TestClient) -> None:
    r = client.patch(f"/api/accounts/{api.default_account()}", json={"connectionId": 999})
    assert r.status_code == 400


def test_missing_required_credentials_rejected(client: TestClient) -> None:
    r = client.post(
        "/api/connections",
        json={"bank": "tbank", "kind": "playwright", "credentials": {"phone": "+7"}},
    )
    assert r.status_code == 400
    assert "password" in r.json()["detail"]


class SinceRecorder(base.Connector):
    bank = "sincer"
    kind = "sincer"
    hidden = True
    calls: ClassVar[list[tuple[str | None, str | None]]] = []

    def __init__(
        self,
        credentials: JsonObject,
        session: JsonObject | None = None,
        account_ref: str | None = None,
    ) -> None:
        self.credentials = credentials
        self.session = session
        self.account_ref = account_ref

    @override
    def sync(self, since: str | None = None) -> SyncResult:
        SinceRecorder.calls.append((self.account_ref, since))
        return SyncResult([], session={"token": "ok"})

    @override
    def close(self) -> None:
        pass


def test_newly_linked_account_gets_a_full_pull(
    api: Api,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(base.REGISTRY, ("sincer", "sincer"), SinceRecorder)
    SinceRecorder.calls = []
    a1 = api.default_account()
    cid = client.post(
        "/api/connections",
        json={"bank": "sincer", "kind": "sincer", "credentials": {"phone": "+7"}},
    ).json()["id"]
    client.patch(f"/api/accounts/{a1}", json={"connectionId": cid, "bankRef": "ref1"})
    assert client.post(f"/api/connections/{cid}/sync").json()["status"] == "connected"
    assert SinceRecorder.calls == [("ref1", None)]

    a2 = api.account("Second")
    client.patch(f"/api/accounts/{a2}", json={"connectionId": cid, "bankRef": "ref2"})
    SinceRecorder.calls = []
    assert client.post(f"/api/connections/{cid}/sync").json()["status"] == "connected"
    refs = dict(SinceRecorder.calls)
    assert refs["ref1"] is not None
    assert refs["ref2"] is None


def test_pending_account_is_persisted_and_resume_skips_synced(
    api: Api,
    client: TestClient,
) -> None:
    a1 = api.default_account()
    a2 = api.account("Second")
    cid = _connect(client, a1).json()["id"]
    client.patch(f"/api/accounts/{a2}", json={"connectionId": cid})
    assert client.post(f"/api/connections/{cid}/sync").json()["status"] == "awaiting_sms"

    c = dbmod.connect()
    pending = c.execute("SELECT pending_account_id FROM bank_connections WHERE id=?", (cid,))
    assert pending.fetchone()[0] == a1
    c.close()
    body = client.post(f"/api/connections/{cid}/sms", json={"code": "0000"}).json()
    assert body["status"] == "connected"
    assert [r["accountId"] for r in body["accounts"]] == [a1, a2]
    c = dbmod.connect()
    assert (
        c.execute("SELECT pending_account_id FROM bank_connections WHERE id=?", (cid,)).fetchone()[
            0
        ]
        is None
    )
    batches = c.execute("SELECT COUNT(*) FROM import_batches WHERE connection_id=?", (cid,))
    assert batches.fetchone()[0] == 2
    c.close()


class SecondAccountOtpConnector(RetryOtpConnector):
    bank = "secondotp"
    kind = "secondotp"

    @override
    def sync(self, since: str | None = None) -> SyncResult:
        if self.account_ref == "second":
            raise SmsRequiredError(
                ConnectorChallenge(
                    kind="captcha",
                    prompt="Enter the characters exactly as shown.",
                    image_url="https://ext.captcha.yandex.net/image?key=next",
                )
            )
        message = "code sent"
        raise SmsRequiredError(ConnectorChallenge(kind="code", prompt=message))

    @override
    def resume_sync(self, code: str) -> SyncResult:
        return SyncResult([], session={"token": code})


@pytest.mark.parametrize("failure", [True, False])
def test_resume_propagates_challenge_from_next_account(
    api: Api,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    *,
    failure: bool,
) -> None:
    monkeypatch.setitem(
        base.REGISTRY,
        ("secondotp", "secondotp"),
        SecondAccountOtpConnector,
    )
    first = api.default_account()
    second = api.account("Second")
    response = client.post(
        "/api/connections",
        json={"bank": "secondotp", "kind": "secondotp", "credentials": {"phone": "+7"}},
    )
    cid = response.json()["id"]
    client.patch(f"/api/accounts/{first}", json={"connectionId": cid, "bankRef": "first"})
    client.patch(f"/api/accounts/{second}", json={"connectionId": cid, "bankRef": "second"})

    assert client.post(f"/api/connections/{cid}/sync").json()["status"] == "awaiting_sms"
    if failure:

        def fail(*_args: str, **_kwargs: str) -> SyncResult:
            msg = "Second account failed"
            raise PublicConnectorError(msg)

        monkeypatch.setattr(SecondAccountOtpConnector, "sync", fail)
        failed = client.post(f"/api/connections/{cid}/sms", json={"code": "123456"})
        assert failed.status_code == 502
        assert failed.json()["detail"] == "Second account failed"
        return
    body = client.post(f"/api/connections/{cid}/sms", json={"code": "123456"}).json()

    assert body == {
        "status": "awaiting_sms",
        "message": "A confirmation code was sent to your phone.",
        "challenge": {
            "kind": "captcha",
            "prompt": "Enter the characters exactly as shown.",
            "codeLength": None,
            "imageUrl": "https://ext.captcha.yandex.net/image?key=next",
            "canResend": False,
            "accounts": [],
        },
    }


class MultiCardConnector(base.Connector):
    bank = "multicard"
    kind = "multicard"
    hidden = True
    rows: ClassVar[list[SyncRow]] = [
        SyncRow("2026-03-01T09:00:00", -100, "A", "", "", "*8181"),
        SyncRow("2026-03-01T10:00:00", -200, "B", "", "", "*2947"),
        SyncRow("2026-03-01T11:00:00", -300, "C", "", "", "*1111"),
    ]

    @override
    def sync(self, since: str | None = None) -> SyncResult:
        return SyncResult(list(self.rows), session={"token": "ok"})


def _connect_multicard(client: TestClient, account_id: int) -> int:
    r = client.post(
        "/api/connections",
        json={"bank": "multicard", "kind": "multicard", "credentials": {"phone": "+7"}},
    )
    link = client.patch(f"/api/accounts/{account_id}", json={"connectionId": r.json()["id"]})
    assert link.status_code == 200, link.text
    response = TypeAdapter(ConnectionResponse).validate_python(r.json())
    return response.id


def test_sync_routes_rows_by_bound_card_tail(
    api: Api,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(base.REGISTRY, ("multicard", "multicard"), MultiCardConnector)
    main = api.default_account()
    other = api.account("Other card", AccountOptions(card_tails=["2947"]))
    cid = _connect_multicard(client, main)

    body = client.post(f"/api/connections/{cid}/sync").json()
    assert body["status"] == "connected"
    assert body["inserted"] == 3

    by_account = {r["accountId"]: r for r in body["accounts"]}
    assert by_account[main]["inserted"] == 2
    assert by_account[other]["inserted"] == 1
    assert body["unmappedTails"] == [
        {"tail": "1111", "rows": 1},
        {"tail": "8181", "rows": 1},
    ]

    snap = api.snapshot()
    routed = {transaction.description: transaction.account_id for transaction in snap.transactions}
    assert routed["B"] == other
    assert routed["A"] == main
    assert routed["C"] == main


def test_sync_dedup_inherits_routed_currency_and_counts_repeated_rows(
    api: Api,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(base.REGISTRY, ("multicard", "multicard"), MultiCardConnector)
    monkeypatch.setattr(
        MultiCardConnector,
        "rows",
        [SyncRow("2026-03-01T09:00:00", -100, "Kafe.Lesnoj", "", "", "*8181")],
    )
    account = api.account("GEL card", AccountOptions(currency="GEL"))
    connection_id = _connect_multicard(client, account)
    first = client.post(f"/api/connections/{connection_id}/sync")
    assert first.status_code == 200, first.text

    monkeypatch.setattr(
        MultiCardConnector,
        "rows",
        [
            SyncRow("2026-03-01T10:00:00", -100, "Kafe Lesnoj", "", "", "*8181"),
            SyncRow("2026-03-01T11:00:00", -100, "Kafe Lesnoj", "", "", "*8181"),
        ],
    )
    second = client.post(f"/api/connections/{connection_id}/sync")
    assert second.status_code == 200, second.text
    body = second.json()

    assert body["inserted"] == 1
    assert body["skipped"] == 1
    transactions = api.snapshot().transactions
    assert len(transactions) == 2
    assert {transaction.currency for transaction in transactions} == {"GEL"}


def test_single_card_feed_reports_no_unmapped_tails(
    api: Api,
    client: TestClient,
) -> None:
    cid = _connect(client, api.default_account()).json()["id"]
    client.post(f"/api/connections/{cid}/sync")
    body = client.post(f"/api/connections/{cid}/sms", json={"code": "0000"}).json()
    assert body["status"] == "connected"
    assert body["unmappedTails"] == []


def test_sync_routing_matches_longer_stored_tails_by_suffix(
    api: Api,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(base.REGISTRY, ("multicard", "multicard"), MultiCardConnector)
    main = api.default_account()

    other = api.account("Other card", AccountOptions(card_tails=["55362947"]))
    cid = _connect_multicard(client, main)

    body = client.post(f"/api/connections/{cid}/sync").json()
    by_account = {r["accountId"]: r for r in body["accounts"]}
    assert by_account[other]["inserted"] == 1
    routed = {
        transaction.description: transaction.account_id
        for transaction in api.snapshot().transactions
    }
    assert routed["B"] == other


def test_sync_routing_treats_duplicated_tail_as_unmapped(
    api: Api,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(base.REGISTRY, ("multicard", "multicard"), MultiCardConnector)
    main = api.default_account()
    api.account("One", AccountOptions(card_tails=["2947"]))
    api.account("Two", AccountOptions(card_tails=["2947"]))
    cid = _connect_multicard(client, main)

    body = client.post(f"/api/connections/{cid}/sync").json()

    by_account = {r["accountId"]: r for r in body["accounts"]}
    assert by_account[main]["inserted"] == 3
    assert {u["tail"] for u in body["unmappedTails"]} == {"1111", "2947", "8181"}
    routed = {
        transaction.description: transaction.account_id
        for transaction in api.snapshot().transactions
    }
    assert routed["B"] == main


def test_overlapping_feeds_do_not_duplicate_rows_across_accounts(
    api: Api,
    client: TestClient,
) -> None:
    """
    Two accounts on one connection whose pulls return the same feed (the fake.

    without a bank_ref does exactly that) must not land the same operations.
    twice — once per account. The second delivery is recognized by day, amount
    and description, since the copies differ in account and so escape the
    per-account hash.
    """
    a1 = api.default_account()
    a2 = api.account("Twin")
    cid = _connect(client, a1).json()["id"]
    r = client.patch(f"/api/accounts/{a2}", json={"connectionId": cid})
    assert r.status_code == 200

    client.post(f"/api/connections/{cid}/sync")
    body = client.post(f"/api/connections/{cid}/sms", json={"code": "0000"}).json()
    assert body["status"] == "connected"
    assert body["inserted"] == 2
    assert body["skipped"] == 2

    txs = api.snapshot().transactions
    assert len(txs) == 2
    assert {transaction.account_id for transaction in txs} == {a1}


def test_pin_and_failed_import_sessions_are_private_and_reused(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    sessions: list[JsonObject | None] = []

    class CheckpointRunner:
        def start(self, request: SyncRequest) -> SyncResult:
            sessions.append(request.session)
            if request.session == {"profile": "private-profile"}:
                return SyncResult([])
            error = SmsRequiredError(
                ConnectorChallenge(kind="pin", prompt="Enter PIN", code_length=4)
            )
            error.checkpoint = {"cookies": ["private-cookie"]}
            raise error

        def resume(self, _cid: int, _code: str) -> SyncResult:
            error = PublicConnectorError("History unavailable")
            error.checkpoint = {"profile": "private-profile"}
            raise error

    cid = _connect(client, api.default_account()).json()["id"]
    monkeypatch.setattr(connections, "get_runner", CheckpointRunner)
    path = f"/api/connections/{cid}"
    for _ in range(2):
        response = client.post(f"{path}/sync")
        assert response.json()["challenge"]["kind"] == "pin"
        assert "private-cookie" not in response.text
    failed = client.post(f"{path}/sms", json={"code": "0000"})
    assert failed.status_code == 502
    assert "private-profile" not in failed.text
    assert client.post(f"{path}/sync").json()["status"] == "connected"
    assert sessions == [None, {"cookies": ["private-cookie"]}, {"profile": "private-profile"}]


@pytest.mark.parametrize("banks", [("yandex_pay", "split"), ("split", "yandex_pay")])
def test_redelivered_yandex_history_is_not_imported_twice(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch, banks: tuple[str, str]
) -> None:
    page = Mock(url=YandexPayConnector.HISTORY_URL)
    page.content.return_value = (
        Path(__file__).parents[1] / "fixtures" / "yandex_pay_history.html"
    ).read_text()
    page.locator.return_value.count.return_value = 1
    page.evaluate.return_value = True

    def sync(connector: YandexPayConnector, since: str | None = None) -> SyncResult:
        return SyncResult(connector.download_and_parse(page, since))

    monkeypatch.setattr(YandexPayConnector, "sync", sync)
    accounts = [api.default_account(), api.account("Other product")]
    for bank, account in zip(banks, accounts, strict=True):
        cid = client.post(
            "/api/connections",
            json={
                "bank": bank,
                "kind": "playwright",
                "credentials": {"phone": "+70000000000", "password": "pw"},
            },
        ).json()["id"]
        link = client.patch(f"/api/accounts/{account}", json={"connectionId": cid})
        assert link.status_code == 200
        first = client.post(f"/api/connections/{cid}/sync").json()
        second = client.post(f"/api/connections/{cid}/sync").json()
        assert (first["inserted"], first["skipped"]) == (1, 0)
        assert (second["inserted"], second["skipped"]) == (0, 1)
    rows = [tx for tx in api.snapshot().transactions if tx.source == "sync"]
    assert sorted((tx.account_id, tx.amount) for tx in rows) == [
        (account, -123450) for account in accounts
    ]


def test_legacy_bodyless_sync_passes_last_success_as_since(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    requests: list[SyncRequest] = []

    class Recorder:
        def start(self, request: SyncRequest) -> SyncResult:
            requests.append(request)
            return SyncResult([])

    monkeypatch.setattr(connections, "get_runner", Recorder)
    cid = _connect(client, api.default_account()).json()["id"]
    path = f"/api/connections/{cid}/sync"
    assert client.post(path).json()["status"] == "connected"
    last_sync = api.snapshot().connections[0].last_sync
    assert last_sync is not None
    assert client.post(path).json()["status"] == "connected"
    assert [request.since for request in requests] == [None, last_sync]


@pytest.mark.parametrize(
    ("sizes", "expected"),
    [
        pytest.param((2, 2), [(2, 0), (0, 2)], id="whole-day-replay"),
        pytest.param((1, 1), [(1, 0), (0, 1)], id="adjacent-pages-lose-second-payment"),
        pytest.param((1, 2), [(1, 0), (1, 1)], id="expanded-day-new-occurrence"),
    ],
)
def test_legacy_payment_multiplicity_per_delivery(
    api: Api,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    sizes: tuple[int, int],
    expected: list[tuple[int, int]],
) -> None:
    """Model independent page commits with one legacy SyncResult per pull."""
    monkeypatch.setitem(base.REGISTRY, ("multicard", "multicard"), MultiCardConnector)
    cid = _connect_multicard(client, api.default_account())
    counts = []
    for size in sizes:
        rows = [SyncRow("2026-03-01T09:00:00", -100, "Cafe", "", "", "") for _ in range(size)]
        monkeypatch.setattr(MultiCardConnector, "rows", rows)
        body = client.post(f"/api/connections/{cid}/sync").json()
        counts.append((body["inserted"], body["skipped"]))
    assert counts == expected
    stored = [tx for tx in api.snapshot().transactions if tx.source == "sync"]
    assert len(stored) == sum(inserted for inserted, _ in expected)


def test_parked_login_requires_dismissal_before_deleting_its_account(
    api: Api, client: TestClient
) -> None:
    account = api.account("Pending")
    other = api.account("Independent")
    cid = _connect(client, account).json()["id"]
    path = f"/api/connections/{cid}"
    assert client.post(path + "/sync").json()["status"] == "awaiting_sms"
    response = client.delete(f"/api/accounts/{account}")
    assert response.status_code == 409
    assert response.json() == {
        "detail": "Finish or cancel the bank sign-in before deleting this account."
    }
    assert client.delete(f"/api/accounts/{other}").status_code == 200
    assert client.post(path + "/cancel").status_code == 200
    assert client.delete(f"/api/accounts/{account}").status_code == 200


def test_legacy_close_cannot_cancel_a_replacement_login(api: Api, client: TestClient) -> None:
    cid = _connect(client, api.default_account()).json()["id"]
    path = f"/api/connections/{cid}"
    first = client.post(path + "/sync").headers["X-Sync-Run-Id"]
    second = client.post(path + "/sync").headers["X-Sync-Run-Id"]
    assert first != second
    assert client.post(f"{path}/cancel?run_id={first}").status_code == 409
    assert api.snapshot().connections[0].status == "awaiting_sms"
    assert client.post(f"{path}/cancel?run_id={second}").status_code == 200
    assert client.post(f"{path}/cancel?run_id={second}").status_code == 409
    assert api.snapshot().connections[0].status == "disconnected"


def test_late_failure_cannot_restore_replaced_credentials(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    cid = _connect(client, api.default_account()).json()["id"]
    path = f"/api/connections/{cid}"
    sessions: list[JsonObject | None] = []

    class LateFailure:
        def cancel(self, _cid: int) -> None:
            pass

        def start(self, request: SyncRequest) -> SyncResult:
            sessions.append(request.session)
            if len(sessions) == 2:
                return SyncResult([])
            replacement = {"phone": "+70000000001", "password": "new"}
            assert client.patch(path, json={"credentials": replacement}).status_code == 200
            error = PublicConnectorError("Export failed")
            error.checkpoint = {"cookies": ["old"]}
            raise error

    monkeypatch.setattr(connections, "get_runner", LateFailure)
    assert client.post(f"{path}/sync").status_code == 409
    assert client.post(f"{path}/sync").status_code == 200
    assert sessions == [None, None]


def test_split_reuses_pay_login_and_session(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    requests: list[SyncRequest] = []
    session: JsonObject = {"cookies": [{"value": "private-cookie"}]}

    class Recorder:
        def start(self, request: SyncRequest) -> SyncResult:
            requests.append(request)
            return SyncResult([], session)

    monkeypatch.setattr(connections, "get_runner", Recorder)
    login: JsonObject = {"credentials": {"phone": "+70000000000", "password": "pw"}}
    for bank, account in [("yandex_pay", api.default_account()), ("split", api.account("Split"))]:
        response = client.post(
            "/api/connections", json={"bank": bank, "kind": "playwright", **login}
        )
        assert response.status_code == 200, response.text
        assert "private-cookie" not in response.text
        cid = response.json()["id"]
        assert client.patch(f"/api/accounts/{account}", json={"connectionId": cid}).is_success
        assert client.post(f"/api/connections/{cid}/sync").is_success
        login = {"credentials": {}, "payLoginId": cid}
    pay, split = requests
    assert split.bank == "split"
    assert split.connection_id != pay.connection_id
    assert split.credentials["phone"] == pay.credentials["phone"]
    assert split.session == session
    assert (
        client.post(
            "/api/connections", json={"bank": "split", "kind": "playwright", **login}
        ).status_code
        == 400
    )


def test_sync_ambiguous_short_suffix_stays_on_source_and_warns(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(base.REGISTRY, ("multicard", "multicard"), MultiCardConnector)
    monkeypatch.setattr(MultiCardConnector, "rows", [MultiCardConnector.rows[1]])
    main = api.default_account()
    api.account("One", AccountOptions(card_tails=["11222947"]))
    api.account("Two", AccountOptions(card_tails=["33442947"]))
    cid = _connect_multicard(client, main)
    result = client.post(f"/api/connections/{cid}/sync").json()
    assert result["unmappedTails"] == [{"tail": "2947", "rows": 1}]
    assert [t.account_id for t in api.snapshot().transactions] == [main]


def test_sync_rejects_unsupported_currency_before_inserting_any_rows(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(base.REGISTRY, ("multicard", "multicard"), MultiCardConnector)
    rows = [
        MultiCardConnector.rows[0],
        SyncRow("2026-03-01", -200, "B", "", "", "*2947", currency="XYZ"),
    ]
    monkeypatch.setattr(MultiCardConnector, "rows", rows)
    api.account("USD", AccountOptions(currency="USD", card_tails=["2947"]))
    cid = _connect_multicard(client, api.default_account())
    result = client.post(f"/api/connections/{cid}/sync")
    assert result.status_code == 502
    assert "currency" in result.json()["detail"]
    assert not api.snapshot().transactions


def test_sync_ignores_archived_routes_and_losing_comments(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(base.REGISTRY, ("multicard", "multicard"), MultiCardConnector)
    main = api.default_account()
    archived = api.account("Old", AccountOptions(card_tails=["2947"]))
    assert client.patch(f"/api/accounts/{archived}", json={"archived": True}).status_code == 200
    group = api.group("Expenses")
    food = api.category("Food", group)
    winner = {
        "id": "a",
        "name": "A",
        "enabled": True,
        "category": food,
        "when": {"mode": "all", "nodes": [{"field": "source", "op": "equals", "value": "sync"}]},
    }
    loser = {**winner, "id": "b", "category": api.category("Travel", group), "comment": "wrong"}
    assert (
        client.put("/api/rules", json={"revision": 0, "rules": [winner, loser]}).status_code == 200
    )
    cid = _connect_multicard(client, main)
    result = client.post(f"/api/connections/{cid}/sync")
    assert result.json()["inserted"] == 3
    assert {(t.account_id, t.category_id, t.comment) for t in api.snapshot().transactions} == {
        (main, food, "")
    }
