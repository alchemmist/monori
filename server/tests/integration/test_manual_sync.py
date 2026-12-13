# Copyright (c) 2026
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, date, datetime
from threading import Event
from typing import ClassVar
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from monori.common import JsonObject
from monori.server.app import db
from monori.server.app.connectors import base
from monori.server.app.connectors.base import ConnectorChallenge, SmsRequiredError, SyncRow
from monori.server.app.connectors.periods import PullPlan, SyncBatch, SyncCapabilities, SyncPeriod
from monori.server.app.routers import connections, manual_sync
from monori.server.app.routers.connections import _apply_manual
from monori.server.app.sync_coverage import covered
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


@pytest.mark.parametrize("change", ["card", "source", "relink", "restore"])
def test_changed_mapping_and_cancel_reject_answers(
    cid: int, client: TestClient, api: Api, change: str
) -> None:
    account = api.default_account()
    _link(client, cid, account, "ask")
    path = f"/api/connections/{cid}"
    start = client.post(path + "/sync", json=CUSTOM)
    body = {"challengeId": start.json()["challengeId"], "code": "0000"}
    if change == "relink":
        _link(client, 0, account, "ask")
        _link(client, cid, account, "ask")
    elif change in {"source", "restore"}:
        _link(client, cid, account, "changed")
        if change == "restore":
            _link(client, cid, account, "ask")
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


def test_coverage_observations_and_rebinding(cid: int, client: TestClient, api: Api) -> None:
    account = api.default_account()
    _link(client, cid, account, "empty")
    path = f"/api/connections/{cid}/sync"
    with closing(db.connect()) as c:
        uid = int(c.execute("SELECT user_id FROM accounts WHERE id=?", (account,)).fetchone()[0])
        for start, end in [(1, 7), (11, 14), (1, 7), (8, 10)]:
            period = {"kind": "custom", "start": f"2024-03-{start:02}", "end": f"2024-03-{end:02}"}
            assert client.post(path, json={"period": period}).status_code == 200
            if end == 14:
                assert len(covered(c, uid, cid, account)) == 2
        assert covered(c, uid, cid, account) == [
            SyncPeriod(start=date(2024, 3, 1), end=date(2024, 3, 14))
        ]
        assert len(Source.calls) == 4
        assert (
            c.execute("SELECT COUNT(*) FROM sync_coverage WHERE evidence='empty'").fetchone()[0]
            == 4
        )
        assert not covered(c, uid + 1, cid, account)
        assert not covered(c, uid, cid + 1, account)
        assert not covered(c, uid, cid, account + 1)
        _link(client, cid, account, "empty")
        assert covered(c, uid, cid, account)
        _link(client, cid, account, "partial")
        assert client.post(path, json=CUSTOM).status_code == 200
        assert not covered(c, uid, cid, account)
        _link(client, cid, account, "first")
        assert client.post(path, json=CUSTOM).status_code == 200
        assert covered(c, uid, cid, account)
        assert (
            client.patch(
                f"/api/connections/{cid}", json={"credentials": {"phone": "+8"}}
            ).status_code
            == 200
        )
        assert not covered(c, uid, cid, account)
        assert len(api.snapshot().transactions) == 1


def test_coverage_failure_rolls_back_import(cid: int, client: TestClient, api: Api) -> None:
    with closing(db.connect()) as c:
        c.execute(
            "CREATE TRIGGER reject_coverage BEFORE INSERT ON sync_coverage"
            " BEGIN SELECT RAISE(ABORT,'reject coverage'); END"
        )
        c.commit()
        with pytest.raises(sqlite3.IntegrityError, match="reject coverage"):
            client.post(f"/api/connections/{cid}/sync", json=CUSTOM)
        assert c.execute("SELECT COUNT(*) FROM import_batches").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM sync_receipts").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM sync_receipt_batches").fetchone()[0] == 0
        assert not api.snapshot().transactions


def test_coverage_belongs_to_source_not_card_target(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    class RoutedRunner:
        def start(self, request: SyncRequest) -> PeriodResult:
            assert request.scope is not None
            window = request.scope.plan.period
            row = SyncRow(window.end.isoformat(), -100, "Cafe", "", "", "1234")
            return PeriodResult(SyncBatch(window=window, rows=(row,), evidence="export"), None)

    monkeypatch.setattr(connections, "get_runner", RoutedRunner)
    target = api.account("Other", AccountOptions(card_tails=["1234"]))
    source = api.default_account()
    result = client.post(f"/api/connections/{cid}/sync", json=CUSTOM).json()
    assert result["periods"][0]["accountId"] == source
    assert api.snapshot().transactions[0].account_id == target
    with closing(db.connect()) as c:
        records = c.execute(
            "SELECT s.account_id,b.account_id,b.inserted FROM sync_coverage s "
            "JOIN import_batches b ON b.id=s.batch_id"
        ).fetchall()
        assert [tuple(r) for r in records] == [(source, source, 0)]
        c.execute("DELETE FROM import_batches WHERE account_id=?", (source,))
        assert c.execute("SELECT COUNT(*) FROM sync_coverage").fetchone()[0] == 0


def test_period_late_identical_purchase_is_not_discounted_twice(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    sizes = iter([1, 2, 2, 1])

    class Runner:
        def start(self, request: SyncRequest) -> PeriodResult:
            assert request.scope is not None
            rows = tuple(
                SyncRow("2024-03-01", -100, "Cafe", "", "", "") for _ in range(next(sizes))
            )
            return PeriodResult(
                SyncBatch(window=request.scope.plan.period, rows=rows, evidence="export"), None
            )

    monkeypatch.setattr(connections, "get_runner", Runner)
    for end, expected in [(1, (1, 0)), (2, (1, 1)), (2, (0, 2)), (1, (0, 1))]:
        data = {"period": {"kind": "custom", "start": "2024-03-01", "end": f"2024-03-{end:02}"}}
        body = client.post(f"/api/connections/{cid}/sync", json=data).json()
        assert (body["inserted"], body["skipped"]) == expected
    assert len(api.snapshot().transactions) == 2


def test_identical_sources_do_not_shadow_each_other(cid: int, client: TestClient, api: Api) -> None:
    _link(client, cid, api.account("Other"), "second")
    for expected in [(2, 0), (0, 2)]:
        body = client.post(f"/api/connections/{cid}/sync", json=CUSTOM).json()
        assert (body["inserted"], body["skipped"]) == expected
    assert len(api.snapshot().transactions) == 2


def test_two_sources_routed_to_one_target_keep_both_purchases(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Runner:
        def start(self, request: SyncRequest) -> PeriodResult:
            assert request.scope is not None
            window = request.scope.plan.period
            row = SyncRow(window.end.isoformat(), -100, "Cafe", "", "", "1234")
            return PeriodResult(SyncBatch(window=window, rows=(row,), evidence="export"), None)

    monkeypatch.setattr(connections, "get_runner", Runner)
    _link(client, cid, api.account("Other"), "second")
    target = api.account("Target", AccountOptions(card_tails=["1234"]))
    for expected in [(2, 0), (0, 2)]:
        body = client.post(f"/api/connections/{cid}/sync", json=CUSTOM).json()
        assert (body["inserted"], body["skipped"]) == expected
    assert [tx.account_id for tx in api.snapshot().transactions] == [target, target]
    assert client.patch(f"/api/accounts/{target}", json={"cardTails": []}).status_code == 200
    body = client.post(f"/api/connections/{cid}/sync", json=CUSTOM).json()
    assert (body["inserted"], body["skipped"]) == (0, 2)


def test_exact_purchase_reserved_before_normalized_match(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    deliveries = iter([[12], [11, 12], [11, 12]])

    class Runner:
        def start(self, request: SyncRequest) -> PeriodResult:
            assert request.scope is not None
            window = request.scope.plan.period
            rows = tuple(
                SyncRow(f"2024-03-01T{hour}:00:00", -100, "Cafe", "", "", "")
                for hour in next(deliveries)
            )
            return PeriodResult(SyncBatch(window=window, rows=rows, evidence="export"), None)

    monkeypatch.setattr(connections, "get_runner", Runner)
    for expected in [1, 1, 0]:
        assert (
            client.post(f"/api/connections/{cid}/sync", json=CUSTOM).json()["inserted"] == expected
        )
    assert sorted(tx.date for tx in api.snapshot().transactions) == [
        "2024-03-01T11:00:00",
        "2024-03-01T12:00:00",
    ]


def test_repeated_delivery_recovers_committed_summary(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:

    def lose_ack(
        context: connections.SyncContext,
        run: connections._ManualRun,
        account_id: int,
        result: base.SyncResult,
    ) -> None:
        _apply_manual(context, run, account_id, result)
        original = list(run.results)
        run.periods.clear()
        run.results.clear()
        _apply_manual(context, run, account_id, result)
        assert run.results == original
        _apply_manual(context, run, account_id, result)
        assert run.results == original

    monkeypatch.setattr(connections, "_apply_manual", lose_ack)
    response = client.post(f"/api/connections/{cid}/sync", json=CUSTOM)
    assert response.json()["inserted"] == 1
    assert len(response.json()["periods"]) == 1
    with closing(db.connect()) as c:
        stored = c.execute("SELECT summary FROM sync_receipts").fetchall()
        assert len(stored) == 1
        assert "Cafe" not in stored[0][0]
        assert c.execute("SELECT COUNT(*) FROM sync_receipt_batches").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM import_batches").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM sync_coverage").fetchone()[0] == 1
    assert len(api.snapshot().transactions) == 1


def test_equal_payments_keep_original_card_when_new_card_is_first(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    deliveries = iter([["1234"], ["5678", "1234"], ["1234", "5678"]])

    class Runner:
        def start(self, request: SyncRequest) -> PeriodResult:
            assert request.scope is not None
            window = request.scope.plan.period
            rows = tuple(
                SyncRow(window.end.isoformat(), -100, "Cafe", "", "", tail)
                for tail in next(deliveries)
            )
            return PeriodResult(SyncBatch(window=window, rows=rows, evidence="export"), None)

    monkeypatch.setattr(connections, "get_runner", Runner)
    targets = [api.account(tail, AccountOptions(card_tails=[tail])) for tail in ("1234", "5678")]
    for expected in [1, 1, 0]:
        assert (
            client.post(f"/api/connections/{cid}/sync", json=CUSTOM).json()["inserted"] == expected
        )
    assert sorted(tx.account_id for tx in api.snapshot().transactions) == targets


@pytest.mark.parametrize("mode", ["local", "remote"])
@pytest.mark.parametrize("event", ["success", "error", "question"])
def test_rebinding_during_browser_io_fences_all_writes(
    cid: int, client: TestClient, monkeypatch: pytest.MonkeyPatch, mode: str, event: str
) -> None:
    runner = remote_runner() if mode == "remote" else LocalRunner()
    monkeypatch.setattr(connections, "get_runner", lambda: runner)
    original = Source.pull

    def rebind(self: Source, plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        with closing(db.connect()) as other:
            for ref in ("another", "first"):
                other.execute("UPDATE accounts SET bank_ref=? WHERE connection_id=?", (ref, cid))
            other.commit()
        self.session = {"token": "stale"}
        if event == "error":
            error = base.ConnectorError("stale")
            error.checkpoint = self.session
            raise error
        if event == "question":
            question = SmsRequiredError(ConnectorChallenge(kind="code", prompt="Enter code"))
            question.checkpoint = self.session
            raise question
        return original(self, plan, window)

    monkeypatch.setattr(Source, "pull", rebind)
    path = f"/api/connections/{cid}/sync"
    response = client.post(path, json=CUSTOM)
    assert response.status_code == 409, response.text
    with closing(db.connect()) as c:
        state = c.execute(
            "SELECT status,session_encrypted,last_error,pending_account_id"
            " FROM bank_connections WHERE id=?",
            (cid,),
        ).fetchone()
        assert tuple(state) == ("disconnected", None, None, None)
        assert c.execute("SELECT COUNT(*) FROM sync_sources").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM sync_receipts").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM sync_coverage").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM import_batches").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0
    monkeypatch.setattr(Source, "pull", original)
    assert client.post(path, json=CUSTOM).json()["inserted"] == 1


def test_generations_survive_noop_and_rotate_on_relink(
    cid: int, client: TestClient, api: Api
) -> None:
    account = api.default_account()
    path = f"/api/connections/{cid}/sync"
    with closing(db.connect()) as c:

        def generation() -> str:
            response = client.post(path, json=CUSTOM)
            assert response.status_code == 200
            row = c.execute(
                "SELECT generation FROM sync_sources WHERE account_id=?", (account,)
            ).fetchone()
            assert row is not None
            assert row[0] not in response.text
            return str(row[0])

        initial = generation()
        _link(client, cid, account, "first")
        assert generation() == initial
        _link(client, 0, account, "first")
        _link(client, cid, account, "first")
        replacement = generation()
        assert initial != replacement
        assert {r[0] for r in c.execute("SELECT generation FROM sync_receipts")} == {
            initial,
            replacement,
        }
        assert len(api.snapshot().transactions) == 1
        assert (
            client.patch(
                f"/api/connections/{cid}", json={"credentials": {"phone": "+8"}}
            ).status_code
            == 200
        )
        assert generation() not in {initial, replacement}


KEY = {"Idempotency-Key": "a0000000-1234-4abc-8123-123456789abc"}


def test_http_retry_replays_the_same_committed_receipt(
    cid: int, client: TestClient, api: Api
) -> None:
    path = f"/api/connections/{cid}/sync"
    original = client.post(path, json=CUSTOM, headers=KEY)
    assert original.status_code == 200
    assert client.post(path, json=CUSTOM, headers=KEY).json() == original.json()
    assert len(Source.calls) == 1
    assert (
        client.post(
            path, json={"period": {"kind": "preset", "value": "last_7_days"}}, headers=KEY
        ).status_code
        == 409
    )
    assert client.post(path, json=CUSTOM).json()["inserted"] == 0
    assert len(Source.calls) == 2
    _link(client, 0, api.default_account(), "first")
    _link(client, cid, api.default_account(), "first")
    assert client.post(path, json=CUSTOM, headers=KEY).status_code == 409
    assert len(Source.calls) == 2


def test_http_retry_rejects_bad_keys(cid: int, client: TestClient) -> None:
    path = f"/api/connections/{cid}/sync"
    assert client.post(path, json=CUSTOM, headers={"Idempotency-Key": "secret"}).status_code == 422
    assert client.post(path, json={**CUSTOM, "key": KEY["Idempotency-Key"]}).status_code == 422
    assert not Source.calls


def test_http_retry_skips_first_account_after_lost_challenge(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connections, "_manual_runs", {})
    clock = Mock()
    clock.now.return_value = datetime(2024, 3, 6, 20, 59, tzinfo=UTC)
    monkeypatch.setattr(manual_sync, "datetime", clock)
    _link(client, cid, api.account("Other"), "ask")
    path = f"/api/connections/{cid}"
    preset = {"period": {"kind": "preset", "value": "last_7_days"}}
    first = client.post(path + "/sync", json=preset, headers=KEY).json()
    assert "challengeId" in first
    assert client.post(path + "/sync", json=preset, headers=KEY).json() == first
    assert client.post(path + "/sync", json=CUSTOM, headers=KEY).status_code == 409
    assert client.post(path + "/sync", json=preset).status_code == 409
    other = {"Idempotency-Key": "b0000000-1234-4abc-8123-123456789abc"}
    assert client.post(path + "/sync", json=preset, headers=other).status_code == 409
    clock.now.return_value = datetime(2024, 3, 7, 5, tzinfo=UTC)
    monkeypatch.setattr(connections, "_manual_runs", {})
    runner = LocalRunner()
    monkeypatch.setattr(connections, "get_runner", lambda: runner)
    retry = client.post(path + "/sync", json=preset, headers=KEY).json()
    assert retry["challengeId"] != first["challengeId"]
    assert (
        client.post(
            path + "/sms", json={"code": "0000", "challengeId": first["challengeId"]}
        ).status_code
        == 409
    )
    done = client.post(
        path + "/sms", json={"code": "0000", "challengeId": retry["challengeId"]}
    ).json()
    assert done["inserted"] == 2
    assert [r["requested"]["end"] for r in done["periods"]] == ["2024-03-06"] * 2
    assert client.post(path + "/sync", json=preset, headers=KEY).json() == done
    assert [ref for ref, _ in Source.calls] == ["first", "ask", "ask", "ask"]
    assert len({plan.snapshot_at for _, plan in Source.calls}) == 1
    with closing(db.connect()) as c:
        assert c.execute("SELECT COUNT(*) FROM sync_receipts").fetchone()[0] == 2
        stored = c.execute("SELECT request_plan FROM sync_requests").fetchone()[0]
        for forbidden in ("private", "ask", "first", first["challengeId"], retry["challengeId"]):
            assert forbidden not in stored


def test_http_retry_does_not_claim_removed_batch(cid: int, client: TestClient) -> None:
    path = f"/api/connections/{cid}/sync"
    assert client.post(path, json=CUSTOM, headers=KEY).status_code == 200
    with closing(db.connect()) as c:
        c.execute("DELETE FROM import_batches WHERE connection_id=?", (cid,))
        c.commit()
    assert client.post(path, json=CUSTOM, headers=KEY).status_code == 409
    assert len(Source.calls) == 1


@pytest.mark.parametrize("mode", ["local", "remote"])
def test_http_retry_after_rollback(
    cid: int, client: TestClient, mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    if mode == "remote":
        worker = remote_runner()
        monkeypatch.setattr(connections, "get_runner", lambda: worker)
    path = f"/api/connections/{cid}/sync"
    with closing(db.connect()) as c:
        c.execute(
            "CREATE TRIGGER reject_receipt BEFORE INSERT ON sync_receipts"
            " BEGIN SELECT RAISE(ABORT,'no receipt'); END"
        )
        c.commit()
        with pytest.raises(sqlite3.IntegrityError, match="no receipt"):
            client.post(path, json=CUSTOM, headers=KEY)
        assert c.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0
        c.execute("DROP TRIGGER reject_receipt")
        c.commit()
    done = client.post(path, json=CUSTOM, headers=KEY).json()
    assert done["inserted"] == 1
    assert client.post(path, json=CUSTOM, headers=KEY).json() == done
    assert len(Source.calls) == 2
    assert Source.calls[0] == Source.calls[1]


def test_concurrent_http_retry_does_not_open_another_pull(
    cid: int, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = Source.pull
    started = Event()
    release = Event()

    def slow(self: Source, plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        started.set()
        assert release.wait(10)
        return original(self, plan, window)

    monkeypatch.setattr(Source, "pull", slow)
    path = f"/api/connections/{cid}/sync"
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(client.post, path, json=CUSTOM, headers=KEY)
        try:
            assert started.wait(10)
            assert client.post(path, json=CUSTOM, headers=KEY).status_code == 409
        finally:
            release.set()
        assert first.result().json() == client.post(path, json=CUSTOM, headers=KEY).json()
    assert len(Source.calls) == 1


def test_http_retry_partial_is_not_a_new_read(cid: int, client: TestClient, api: Api) -> None:
    _link(client, cid, api.default_account(), "partial")
    path = f"/api/connections/{cid}/sync"
    original = client.post(path, json=CUSTOM, headers=KEY).json()
    assert original["periods"][0]["outcome"] == "partial"
    assert client.post(path, json=CUSTOM, headers=KEY).json() == original
    assert len(Source.calls) == 1
    api.account("Another", AccountOptions(card_tails=["1234"]))
    assert client.post(path, json=CUSTOM, headers=KEY).status_code == 409
    other = login_as(client, "another@example.com")
    assert client.post(path, json=CUSTOM, headers={**KEY, **other}).status_code == 404
    assert len(Source.calls) == 1
