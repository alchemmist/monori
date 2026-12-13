# Copyright (c) 2026
from typing import ClassVar
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from monori.common import JsonObject
from monori.server.app.connectors import base
from monori.server.app.connectors.base import ConnectorChallenge, SmsRequiredError, SyncRow
from monori.server.app.connectors.periods import PullPlan, SyncBatch, SyncCapabilities, SyncPeriod
from monori.server.app.routers import connections
from monori.server.app.sync_protocol import PeriodResult
from monori.server.app.sync_runner import LocalRunner, SyncRequest
from monori.server.tests.conftest import AccountOptions, Api, login_as
from monori.server.tests.sync_worker import remote_runner

CUSTOM = {"period": {"kind": "custom", "start": "2024-02-29", "end": "2024-03-01"}}


class Source(base.Connector):
    capabilities = SyncCapabilities(
        timezone=ZoneInfo("Europe/Moscow"),
        selection="range",
        history="unknown",
        resume="window",
        max_window_days=31,
    )
    calls: ClassVar[list[tuple[str | None, PullPlan]]] = []

    def pull(self, plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        self.calls.append((self.account_ref, plan))
        if self.account_ref == "ask":
            error = SmsRequiredError(ConnectorChallenge(kind="code", prompt="Enter code"))
            error.checkpoint = {"secret": "private-checkpoint"}
            raise error
        if self.account_ref == "partial":
            return SyncBatch(window=window, rows=())
        if self.account_ref == "empty":
            return SyncBatch(window=window, rows=(), evidence="empty")
        return SyncBatch(
            window=window,
            rows=(SyncRow(window.end.isoformat(), -100, "Cafe", "", "", ""),),
            evidence="export",
        )

    def resume_pull(self, plan: PullPlan, code: str) -> SyncBatch:
        self.calls.append((self.account_ref, plan))
        if code == "retry":
            raise SmsRequiredError(ConnectorChallenge(kind="pin", prompt="Enter PIN"))
        self.session = {"token": "private-session"}
        assert plan.period.start is not None
        return SyncBatch(
            window=plan.period,
            rows=(SyncRow(plan.period.start.isoformat(), -200, "Shop", "", "", ""),),
            evidence="export",
        )


@pytest.fixture
def cid(api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setenv("MONORI_MANUAL_PERIODS", "1")
    monkeypatch.setitem(base.REGISTRY, ("period", "fake"), Source)
    runner = LocalRunner()
    monkeypatch.setattr(connections, "get_runner", lambda: runner)
    Source.calls = []
    created = client.post(
        "/api/connections", json={"bank": "period", "kind": "fake", "credentials": {"phone": "+7"}}
    )
    identity = int(created.json()["id"])
    _link(client, identity, api.default_account(), "first")
    return identity


def _link(client: TestClient, cid: int, account: int, ref: str) -> None:
    assert (
        client.patch(
            f"/api/accounts/{account}", json={"connectionId": cid, "bankRef": ref}
        ).status_code
        == 200
    )


@pytest.mark.parametrize(
    "period",
    [
        {"kind": "custom", "start": "2024-02-30", "end": "2024-03-01"},
        {"kind": "custom", "start": "2024-02-29", "end": "2024-02-28"},
        {"kind": "custom", "start": "2099-01-01", "end": "2099-01-01"},
        {"kind": "custom", "start": "2024-01-01", "end": "2024-12-31"},
        {"kind": "custom", "end": "2024-02-29"},
        {"kind": "preset", "value": "last_7_days", "verified": "private"},
        {"kind": "preset", "value": "all_available"},
        {"kind": "incremental"},
        {"kind": "all_available"},
        {"kind": "private"},
    ],
)
def test_invalid_period_cannot_start(cid: int, client: TestClient, period: JsonObject) -> None:
    response = client.post(f"/api/connections/{cid}/sync", json={"period": period})
    assert response.status_code == 422
    assert "private" not in response.text
    assert not Source.calls


def test_disabled_and_wrong_owner(
    cid: int, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = f"/api/connections/{cid}/sync"
    other = login_as(client, "other@example.com")
    assert client.post(path, json=CUSTOM, headers=other).status_code == 404
    monkeypatch.delenv("MONORI_MANUAL_PERIODS")
    assert client.post(path, json=CUSTOM).status_code == 409
    assert client.post(path, content="null").status_code == 422
    assert not Source.calls


@pytest.mark.parametrize("mode", ["local", "remote"])
def test_manual_multi_account_retry_and_replay(
    cid: int, client: TestClient, api: Api, mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    if mode == "remote":
        worker = remote_runner()
        monkeypatch.setattr(connections, "get_runner", lambda: worker)
    path = f"/api/connections/{cid}"
    second = api.account("Second")
    third = api.account("Third")
    _link(client, cid, second, "ask")
    _link(client, cid, third, "partial")
    first = client.post(path + "/sync", json=CUSTOM)
    assert first.status_code == 200, first.text
    assert "private" not in first.text
    body = {"code": "retry", "challengeId": first.json()["challengeId"]}
    assert client.post(path + "/sync", json=CUSTOM).status_code == 409
    other = login_as(client, "other@example.com")
    assert client.post(path + "/sms", json=body, headers=other).status_code == 404
    assert client.post(path + "/sms", json={"code": "no-key"}).status_code == 409
    retry = client.post(path + "/sms", json=body)
    assert retry.json()["challenge"]["kind"] == "pin"
    assert client.post(path + "/sms", json=body).status_code == 409
    answer = {"code": "0000", "challengeId": retry.json()["challengeId"]}
    final = client.post(path + "/sms", json=answer)
    assert final.status_code == 200, final.text
    assert "private" not in final.text
    assert final.json()["inserted"] == 2
    assert final.json()["periods"] == [
        {
            "accountId": account,
            "requested": {"start": "2024-02-29", "end": "2024-03-01"},
            "outcome": status,
        }
        for account, status in [
            (api.default_account(), "complete"),
            (second, "complete"),
            (third, "partial"),
        ]
    ]
    assert [ref for ref, _ in Source.calls] == ["first", "ask", "ask", "ask", "partial"]
    assert len({plan.snapshot_at for _, plan in Source.calls}) == 1
    assert client.post(path + "/sms", json=answer).status_code == 409
    assert api.snapshot().connections[0].last_sync is None


@pytest.mark.parametrize("change", ["card", "source"])
def test_changed_mapping_and_cancel_reject_answers(
    cid: int, client: TestClient, api: Api, change: str
) -> None:
    account = api.default_account()
    _link(client, cid, account, "ask")
    path = f"/api/connections/{cid}"
    start = client.post(path + "/sync", json=CUSTOM)
    body = {"challengeId": start.json()["challengeId"], "code": "0000"}
    if change == "source":
        _link(client, cid, account, "changed")
    else:
        api.account("Routed", AccountOptions(card_tails=["1234"]))
    assert client.post(path + "/sms", json=body).status_code == 409
    assert client.post(path + "/cancel").status_code == 200
    assert client.post(path + "/sms", json=body).status_code == 409
    assert len(Source.calls) == 1


def test_verified_empty_is_not_row_dates(cid: int, client: TestClient, api: Api) -> None:
    _link(client, cid, api.default_account(), "empty")
    result = client.post(
        f"/api/connections/{cid}/sync", json={"period": {"kind": "preset", "value": "last_7_days"}}
    ).json()
    assert result["periods"][0]["outcome"] == "empty"
    assert result["dateFrom"] is result["dateTo"] is None
    assert result["inserted"] == 0


def test_last_guard_filters_mutated_result(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Runner:
        def start(self, request: SyncRequest) -> PeriodResult:
            assert request.scope is not None
            window = request.scope.plan.period
            row = SyncRow("2024-03-01T23:59:59", -100, "Inside", "", "", "")
            result = PeriodResult(SyncBatch(window=window, rows=(row,), evidence="export"), None)
            result.rows.extend(
                SyncRow(day, -200, "Outside", "", "", "") for day in ["2024-02-28", "2024-03-02"]
            )
            return result

    monkeypatch.setattr(connections, "get_runner", Runner)
    body = client.post(f"/api/connections/{cid}/sync", json=CUSTOM).json()
    assert body["inserted"] == 1
    assert body["periods"][0]["outcome"] == "partial"
    assert [row.description for row in api.snapshot().transactions] == ["Inside"]


def test_manual_expiry_discards_question(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    _link(client, cid, api.default_account(), "ask")
    path = f"/api/connections/{cid}"
    clock = [1.0]
    monkeypatch.setattr(connections, "monotonic", lambda: clock[0])
    start = client.post(path + "/sync", json=CUSTOM)
    clock[0] += 600
    response = client.post(
        path + "/sms", json={"challengeId": start.json()["challengeId"], "code": "1234"}
    )
    assert response.status_code == 409
    assert len(Source.calls) == 1


def test_legacy_adapter_cannot_fallback(
    cid: int, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delattr(Source, "capabilities")
    assert client.post(f"/api/connections/{cid}/sync", json=CUSTOM).status_code == 409
    assert not Source.calls


def test_invalid_worker_result_never_imports(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    class LegacyRunner:
        def start(self, _request: SyncRequest) -> base.SyncResult:
            return base.SyncResult([SyncRow("2024-02-29", -100, "private", "", "", "")])

    monkeypatch.setattr(connections, "get_runner", LegacyRunner)
    response = client.post(f"/api/connections/{cid}/sync", json=CUSTOM)
    assert response.status_code == 502
    assert "private" not in response.text
    assert not api.snapshot().transactions
