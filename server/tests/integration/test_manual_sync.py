# Copyright (c) 2026
import json
import logging
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, date, datetime
from threading import BoundedSemaphore, Event
from typing import ClassVar
from unittest.mock import Mock
from uuid import uuid4
from zoneinfo import ZoneInfo

import psycopg
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from monori.common import JsonObject
from monori.server.app import db, sync_lease
from monori.server.app.connectors import base
from monori.server.app.connectors.base import ConnectorChallenge, SmsRequiredError, SyncRow
from monori.server.app.connectors.periods import PullPlan, SyncBatch, SyncCapabilities, SyncPeriod
from monori.server.app.pg_runtime import Connection
from monori.server.app.routers import connections, manual_sync
from monori.server.app.routers import sync_receipts as receipts
from monori.server.app.routers import sync_runtime as runtime
from monori.server.app.routers.sync_receipts import apply_manual
from monori.server.app.sync_coverage import covered
from monori.server.app.sync_lease import _pulse
from monori.server.app.sync_protocol import PeriodResult, Scope
from monori.server.app.sync_runner import LocalRunner, SyncRequest
from monori.server.tests.conftest import AccountOptions, Api, TransactionOptions, login_as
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
    monkeypatch.setattr(runtime, "get_runner", lambda: runner)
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
        {"kind": "incremental", "start": "2024-01-01"},
        {"kind": "all_available"},
        {"kind": "private"},
    ],
)
def test_invalid_period_cannot_start(cid: int, client: TestClient, period: JsonObject) -> None:
    response = client.post(f"/api/connections/{cid}/sync", json={"period": period})
    assert response.status_code == 422
    expected = "invalid sync period"
    if period.get("kind") == "all_available":
        expected = "archive sync is disabled"
    elif period.get("end") == "2024-12-31":
        expected = "period exceeds the source window limit"
    assert response.json() == {"detail": expected}
    assert "private" not in response.text
    assert not Source.calls


def test_disabled_and_wrong_owner(
    cid: int, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = f"/api/connections/{cid}/sync"
    other = login_as(client, "other@example.com")
    assert client.post(path, json=CUSTOM, headers=other).status_code == 404
    monkeypatch.delenv("MONORI_MANUAL_PERIODS")
    response = client.post(path, json=CUSTOM)
    assert response.status_code == 409
    assert response.json() == {"detail": "manual periods are disabled"}
    assert client.post(path, content="null").status_code == 422
    assert not Source.calls


@pytest.mark.parametrize("mode", ["local", "remote"])
def test_manual_multi_account_retry_and_replay(
    cid: int, client: TestClient, api: Api, mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    if mode == "remote":
        worker = remote_runner()
        monkeypatch.setattr(runtime, "get_runner", lambda: worker)
    path = f"/api/connections/{cid}"
    second = api.account("Second")
    third = api.account("Third")
    _link(client, cid, second, "ask")
    _link(client, cid, third, "partial")
    first = client.post(path + "/sync", json=CUSTOM)
    assert first.status_code == 200, first.text
    assert "private" not in first.text
    body = {"code": "retry", "challengeId": first.json()["challengeId"]}
    conflict = client.post(path + "/sync", json=CUSTOM)
    assert conflict.status_code == 409
    assert conflict.json() == {"detail": "manual sync already active"}
    other = login_as(client, "other@example.com")
    assert client.post(path + "/sms", json=body, headers=other).status_code == 404
    assert client.post(path + "/sms", json={"code": "no-key"}).status_code == 409
    retry = client.post(path + "/sms", json=body)
    assert retry.json()["challenge"]["kind"] == "pin"
    stale = client.post(path + "/sms", json=body)
    assert stale.status_code == 409
    assert stale.json() == {"detail": "no matching challenge"}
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


def test_checkpoint_conflict_discards_uncommitted_question(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    worker = runtime.get_runner()
    discard = Mock(wraps=worker.discard_question)
    monkeypatch.setattr(worker, "discard_question", discard)
    _link(client, cid, api.default_account(), "ask")
    monkeypatch.setattr(runtime, "stage_checkpoint", Mock(side_effect=HTTPException(409)))
    assert client.post(f"/api/connections/{cid}/sync", json=CUSTOM).status_code == 409
    discard.assert_called_once()
    with closing(db.connect()) as c:
        row = c.execute(
            "SELECT status,pending_account_id FROM bank_connections WHERE id=?", (cid,)
        ).fetchone()
        assert row["status"] != "awaiting_sms"
        assert row["pending_account_id"] is None


@pytest.mark.parametrize("change", ["card", "source", "relink", "restore", "pending", "status"])
def test_changed_mapping_and_cancel_reject_answers(
    cid: int, client: TestClient, api: Api, change: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    worker = runtime.get_runner()
    discard = Mock(wraps=worker.discard_question)
    monkeypatch.setattr(worker, "discard_question", discard)
    account = api.default_account()
    _link(client, cid, account, "ask")
    path = f"/api/connections/{cid}"
    start = client.post(path + "/sync", json=CUSTOM)
    body = {"challengeId": start.json()["challengeId"], "code": "0000"}
    if change in {"pending", "status"}:
        with closing(db.connect()) as c:
            if change == "pending":
                c.execute("UPDATE bank_connections SET pending_account_id=NULL WHERE id=?", (cid,))
            else:
                c.execute("UPDATE bank_connections SET status='disconnected' WHERE id=?", (cid,))
            c.commit()
    elif change == "relink":
        _link(client, 0, account, "ask")
        _link(client, cid, account, "ask")
    elif change in {"source", "restore"}:
        _link(client, cid, account, "changed")
        if change == "restore":
            _link(client, cid, account, "ask")
    else:
        api.account("Routed", AccountOptions(card_tails=["1234"]))
    refused = client.post(path + "/sms", json=body)
    assert refused.status_code == 409
    assert refused.json() == {"detail": "account mapping changed; restart sync"}
    with closing(db.connect()) as c:
        assert sync_lease.owner(c, cid) is None
    discard.assert_called_once()
    assert discard.call_args.args[0] == cid
    assert str(discard.call_args.args[1].challenge_id) == body["challengeId"]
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

    monkeypatch.setattr(runtime, "get_runner", Runner)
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
    monkeypatch.setattr(runtime, "monotonic", lambda: clock[0])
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
    response = client.post(f"/api/connections/{cid}/sync", json=CUSTOM)
    assert response.status_code == 409
    assert response.json() == {"detail": "connector does not support manual periods"}
    assert not Source.calls


def test_invalid_worker_result_never_imports(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    class LegacyRunner:
        def start(self, _request: SyncRequest) -> base.SyncResult:
            return base.SyncResult([SyncRow("2024-02-29", -100, "private", "", "", "")])

    monkeypatch.setattr(runtime, "get_runner", LegacyRunner)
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

    monkeypatch.setattr(runtime, "get_runner", RoutedRunner)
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

    monkeypatch.setattr(runtime, "get_runner", Runner)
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

    monkeypatch.setattr(runtime, "get_runner", Runner)
    _link(client, cid, api.account("Other"), "second")
    target = api.account("Target", AccountOptions(card_tails=["1234"]))
    for expected in [(2, 0), (0, 2)]:
        body = client.post(f"/api/connections/{cid}/sync", json=CUSTOM).json()
        assert (body["inserted"], body["skipped"]) == expected
    assert [tx.account_id for tx in api.snapshot().transactions] == [target, target]
    assert client.patch(f"/api/accounts/{target}", json={"cardTails": []}).status_code == 200
    body = client.post(f"/api/connections/{cid}/sync", json=CUSTOM).json()
    assert (body["inserted"], body["skipped"]) == (0, 2)


@pytest.mark.parametrize("reroute", [False, True])
def test_normalized_occurrences_follow_card_routes_once(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch, *, reroute: bool
) -> None:
    """Reserve destination matches before consuming a shared source's remaining copies."""
    first = api.account("First card", AccountOptions(card_tails=["1234"]))
    second = api.account("Second card", AccountOptions(card_tails=["5678"]))
    source = api.default_account()
    initial = tuple(
        SyncRow(f"2024-03-01T{hour}:00:00", -100, "Cafe!", "", "", tail)
        for hour, tail in [(10, "1234"), (11, "1234"), (12, "5678")]
    )
    posted = tuple(
        SyncRow("2024-03-01", -100, "CAFE", "", "", tail) for tail in ["", "1234", "1234", "5678"]
    )
    deliveries = iter([initial, posted, posted])

    class Runner:
        def start(self, request: SyncRequest) -> PeriodResult:
            assert request.scope is not None
            batch = SyncBatch(
                window=request.scope.plan.period, rows=next(deliveries), evidence="export"
            )
            return PeriodResult(batch, None)

    monkeypatch.setattr(runtime, "get_runner", Runner)
    path = f"/api/connections/{cid}/sync"
    assert client.post(path, json=CUSTOM).json()["inserted"] == 3
    if reroute:
        for target in (first, second):
            assert (
                client.patch(f"/api/accounts/{target}", json={"cardTails": []}).status_code == 200
            )
    for expected in [(1, 3), (0, 4)]:
        body = client.post(path, json=CUSTOM).json()
        assert (body["inserted"], body["skipped"]) == expected
        transactions = api.snapshot().transactions
        assert sorted(tx.account_id for tx in transactions) == sorted(
            [source, first, first, second]
        )
        assert [tx.date for tx in transactions if tx.account_id == source] == ["2024-03-01"]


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

    monkeypatch.setattr(runtime, "get_runner", Runner)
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
        run: runtime.ManualRun,
        delivery: Scope,
        result: base.SyncResult,
    ) -> None:
        apply_manual(context, run, delivery, result)
        original = list(run.results)
        run.periods.clear()
        run.results.clear()
        apply_manual(context, run, delivery, result)
        assert run.results == original
        apply_manual(context, run, delivery, result)
        assert run.results == original

    monkeypatch.setattr(receipts, "apply_manual", lose_ack)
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

    monkeypatch.setattr(runtime, "get_runner", Runner)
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
    monkeypatch.setattr(runtime, "get_runner", lambda: runner)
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
    for key in ("secret", uuid4().hex, "{" + str(uuid4()) + "}"):
        rejected = client.post(path, json=CUSTOM, headers={"Idempotency-Key": key})
        assert rejected.status_code == 422
        assert rejected.json() == {"detail": "invalid idempotency key"}
    assert client.post(path, json={**CUSTOM, "key": KEY["Idempotency-Key"]}).status_code == 422
    assert not Source.calls


def test_http_retry_skips_first_account_after_lost_challenge(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runtime, "manual_runs", {})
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
    monkeypatch.setattr(runtime, "manual_runs", {})
    runner = LocalRunner()
    monkeypatch.setattr(runtime, "get_runner", lambda: runner)
    assert client.post(path + "/sync", json=preset, headers=KEY).status_code == 409
    assert client.post(path + "/sync").status_code == 409
    assert client.post(path + "/sms", json={"code": "0000"}).status_code == 409
    with closing(db.connect()) as other_db:
        other_db.execute("UPDATE sync_leases SET expires_at=0")
        other_db.commit()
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
        monkeypatch.setattr(runtime, "get_runner", lambda: worker)
    path = f"/api/connections/{cid}/sync"
    with closing(db.connect()) as c:
        if isinstance(c, Connection):
            c.execute(
                "CREATE FUNCTION reject_receipt() RETURNS trigger LANGUAGE plpgsql AS $$ "
                "BEGIN RAISE EXCEPTION 'no receipt'; END; $$"
            )
            c.execute(
                "CREATE TRIGGER reject_receipt BEFORE INSERT ON sync_receipts "
                "FOR EACH ROW EXECUTE FUNCTION reject_receipt()"
            )
        else:
            c.execute(
                "CREATE TRIGGER reject_receipt BEFORE INSERT ON sync_receipts"
                " BEGIN SELECT RAISE(ABORT,'no receipt'); END"
            )
        c.commit()
        failure = (
            psycopg.errors.RaiseException if isinstance(c, Connection) else sqlite3.IntegrityError
        )
        with pytest.raises(failure, match="no receipt"):
            client.post(path, json=CUSTOM, headers=KEY)
        assert c.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM import_batches").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM sync_receipts").fetchone()[0] == 0
        if isinstance(c, Connection):
            c.execute("DROP TRIGGER reject_receipt ON sync_receipts")
            c.execute("DROP FUNCTION reject_receipt()")
        else:
            c.execute("DROP TRIGGER reject_receipt")
        c.commit()
    done = client.post(path, json=CUSTOM, headers=KEY).json()
    assert done["inserted"] == 1
    assert client.post(path, json=CUSTOM, headers=KEY).json() == done
    assert len(Source.calls) == 2
    assert Source.calls[0] == Source.calls[1]


@pytest.mark.parametrize("mode", ["local", "remote"])
def test_concurrent_http_retry_does_not_open_another_pull(
    cid: int, client: TestClient, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    if mode == "remote":
        worker = remote_runner()
        monkeypatch.setattr(runtime, "get_runner", lambda: worker)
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
            assert client.get(path + "/progress").json()["stage"] == "running"
            with monkeypatch.context() as second_api:
                second_api.setattr(runtime, "manual_runs", {})
                assert client.post(path, json=CUSTOM, headers=KEY).status_code == 409
                assert client.post(path, json=CUSTOM).status_code == 409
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
    response = client.post(path, json=CUSTOM, headers=KEY)
    assert response.status_code == 409
    assert response.json() == {"detail": "sync request no longer matches the original scope"}
    other = login_as(client, "another@example.com")
    assert client.post(path, json=CUSTOM, headers={**KEY, **other}).status_code == 404
    assert len(Source.calls) == 1


INCREMENTAL = {"period": {"kind": "incremental"}}


def _march(start: int, end: int, kind: str = "custom") -> dict[str, dict[str, str]]:
    return {"period": {"kind": kind, "start": f"2024-03-{start:02}", "end": f"2024-03-{end:02}"}}


@pytest.fixture
def refresh_clock(monkeypatch: pytest.MonkeyPatch) -> Mock:
    monkeypatch.setenv("MONORI_VERIFIED_REFRESH", "1")
    monkeypatch.delenv("MONORI_SYNC_OVERLAP_DAYS", raising=False)
    clock = Mock()
    clock.now.return_value = datetime(2024, 3, 6, 21, 30, tzinfo=UTC)
    monkeypatch.setattr(manual_sync, "datetime", clock)
    return clock


def test_refresh_opt_in_and_no_legacy_baseline(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = f"/api/connections/{cid}/sync"
    monkeypatch.delenv("MONORI_VERIFIED_REFRESH", raising=False)
    response = client.post(path, json=INCREMENTAL)
    assert response.status_code == 409
    assert response.json() == {"detail": "verified refresh is disabled"}
    monkeypatch.setenv("MONORI_VERIFIED_REFRESH", "1")
    with closing(db.connect()) as c:
        c.execute("UPDATE bank_connections SET last_sync='2024-03-07' WHERE id=?", (cid,))
        c.commit()
    assert client.post(path, json=CUSTOM).json()["inserted"] == 1
    assert client.post(path, json=INCREMENTAL).json()["detail"] == {
        "reason": "missing_baseline",
        "accountIds": [api.default_account()],
    }
    assert len(Source.calls) == 1


@pytest.mark.parametrize("mode", ["local", "remote"])
def test_verified_refresh_overlap_and_keyed_replay(
    cid: int, client: TestClient, refresh_clock: Mock, mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    if mode == "remote":
        runner = remote_runner()
        monkeypatch.setattr(runtime, "get_runner", lambda: runner)
    path = f"/api/connections/{cid}/sync"
    assert client.post(path, json=_march(1, 7)).status_code == 200
    refresh_clock.now.return_value = datetime(2024, 3, 14, 9, tzinfo=UTC)
    assert client.post(path, json=_march(11, 14)).status_code == 200
    assert client.post(path, json=CUSTOM).status_code == 200
    preview = client.post(path + "/preview", json=INCREMENTAL).json()
    assert preview[0]["requested"] == {"start": "2024-03-05", "end": "2024-03-14"}
    assert len(Source.calls) == 3
    done = client.post(path, json=INCREMENTAL, headers=KEY).json()
    assert done["periods"][0]["requested"] == preview[0]["requested"]
    assert Source.calls[-1][1].period.start == date(2024, 3, 5)
    refresh_clock.now.return_value = datetime(2024, 3, 15, 9, tzinfo=UTC)
    assert client.post(path, json=INCREMENTAL, headers=KEY).json() == done
    assert len(Source.calls) == 4
    assert client.post(path, json=INCREMENTAL).json()["periods"][0]["requested"] == {
        "start": "2024-03-12",
        "end": "2024-03-15",
    }
    monkeypatch.setenv("MONORI_SYNC_OVERLAP_DAYS", "1")
    assert (
        client.post(path, json=INCREMENTAL).json()["periods"][0]["requested"]["start"]
        == "2024-03-15"
    )
    for value in ("0", "-1", "oops"):
        monkeypatch.setenv("MONORI_SYNC_OVERLAP_DAYS", value)
        response = client.post(path, json=INCREMENTAL)
        assert response.status_code == 409
        assert response.json() == {"detail": "invalid refresh overlap configuration"}
    assert len(Source.calls) == 6


def test_gaps_skip_covered_account_and_resume_challenge(
    cid: int, client: TestClient, api: Api, refresh_clock: Mock
) -> None:
    path = f"/api/connections/{cid}/sync"
    assert client.post(path, json=_march(1, 7)).status_code == 200
    second = api.account("Other")
    _link(client, cid, second, "ask")
    assert client.post(path, json=INCREMENTAL).json()["detail"]["accountIds"] == [second]
    gap = _march(7, 7, "next_gap")
    preview = client.post(path + "/preview", json=gap).json()
    assert preview[0]["requested"] is None
    assert preview[1]["requested"] == {"start": "2024-03-07", "end": "2024-03-07"}
    assert len(Source.calls) == 1
    ask = client.post(path, json=gap, headers=KEY).json()
    answer = {"code": "0000", "challengeId": ask["challengeId"]}
    done = client.post(f"/api/connections/{cid}/sms", json=answer).json()
    assert [p["accountId"] for p in done["periods"]] == [second]
    assert client.post(path, json=gap, headers=KEY).json() == done
    response = client.post(path, json=gap)
    assert response.status_code == 409
    assert response.json() == {"detail": "no unverified days in the requested period"}
    refresh_clock.now.return_value = datetime(2024, 3, 9, 9, tzinfo=UTC)
    preview = client.post(path + "/preview", json=INCREMENTAL).json()
    assert [r["requested"]["start"] for r in preview] == ["2024-03-05", "2024-03-07"]
    assert len(Source.calls) == 3
    ask = client.post(path, json=INCREMENTAL).json()
    refresh_clock.now.return_value = datetime(2024, 3, 10, 9, tzinfo=UTC)
    answer = {"code": "0000", "challengeId": ask["challengeId"]}
    done = client.post(f"/api/connections/{cid}/sms", json=answer).json()
    assert [r["requested"] for r in done["periods"]] == [r["requested"] for r in preview]
    assert [plan.period.start for _, plan in Source.calls[-3:]] == [
        date(2024, 3, 5),
        date(2024, 3, 7),
        date(2024, 3, 7),
    ]


def test_empty_gap_bridge_and_partial_stall(
    cid: int, client: TestClient, api: Api, refresh_clock: Mock
) -> None:
    path = f"/api/connections/{cid}/sync"
    _link(client, cid, api.default_account(), "empty")
    assert client.post(path, json=_march(1, 7)).json()["periods"][0]["outcome"] == "empty"
    refresh_clock.now.return_value = datetime(2024, 3, 14, 9, tzinfo=UTC)
    assert client.post(path, json=_march(11, 14)).status_code == 200
    gap = _march(1, 14, "next_gap")
    assert client.post(path, json=gap).json()["periods"][0]["requested"] == {
        "start": "2024-03-08",
        "end": "2024-03-10",
    }
    assert client.post(path, json=gap).status_code == 409
    assert (
        client.post(path, json=INCREMENTAL).json()["periods"][0]["requested"]["start"]
        == "2024-03-12"
    )
    _link(client, cid, api.default_account(), "partial")
    for _ in range(2):
        assert client.post(path, json=gap).json()["periods"][0]["outcome"] == "partial"
        assert Source.calls[-1][1].period.start == date(2024, 3, 1)
    assert client.post(path, json=INCREMENTAL).status_code == 409


def test_late_posting_on_overlap_boundary_and_partial_refresh(
    cid: int, client: TestClient, refresh_clock: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = f"/api/connections/{cid}/sync"
    assert client.post(path, json=_march(1, 7)).status_code == 200
    refresh_clock.now.return_value = datetime(2024, 3, 12, 10, tzinfo=UTC)
    windows = []

    def late(_self: Source, _plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        windows.append(window)
        row = SyncRow("2024-03-05T00:00:00", -500, "Late", "", "", "")
        return SyncBatch(
            window=window, rows=(row,), evidence=None if len(windows) == 1 else "export"
        )

    monkeypatch.setattr(Source, "pull", late)
    first = client.post(path, json=INCREMENTAL).json()
    assert first["inserted"] == 1
    assert first["periods"][0]["outcome"] == "partial"
    second = client.post(path, json=INCREMENTAL).json()
    assert (second["inserted"], second["skipped"]) == (0, 1)
    assert windows == [SyncPeriod(start=date(2024, 3, 5), end=date(2024, 3, 12))] * 2
    assert (
        client.post(path + "/preview", json=INCREMENTAL).json()[0]["requested"]["start"]
        == "2024-03-10"
    )


def test_window_limit_and_preview_no_side_effects(
    cid: int, client: TestClient, refresh_clock: Mock
) -> None:
    path = f"/api/connections/{cid}/sync"
    horizon = {"period": {"kind": "next_gap", "start": "2024-01-01", "end": "2024-03-07"}}
    preview = path + "/preview"
    assert client.post(preview, json=horizon).json()[0]["requested"] == {
        "start": "2024-01-01",
        "end": "2024-01-31",
    }
    assert client.post(preview, json=horizon, headers=KEY).status_code == 422
    assert client.post(preview).status_code == 422
    response = client.post(path, json=_march(6, 5, "next_gap"))
    assert response.status_code == 422
    assert response.json() == {"detail": "invalid gap horizon"}
    assert client.post(path, json=_march(6, 8, "next_gap")).status_code == 422
    with closing(db.connect()) as c:
        assert c.execute("SELECT COUNT(*) FROM sync_sources").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM sync_requests").fetchone()[0] == 0
    assert not Source.calls
    assert client.post(path, json=_march(1, 7)).status_code == 200
    refresh_clock.now.return_value = datetime(2024, 4, 30, 12, tzinfo=UTC)
    response = client.post(path, json=INCREMENTAL)
    assert response.status_code == 422
    assert response.json() == {"detail": "refresh exceeds the source window limit; fill gaps first"}
    assert len(Source.calls) == 1


@pytest.mark.usefixtures("refresh_clock")
def test_refresh_flag_required_through_challenge(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    _link(client, cid, api.default_account(), "ask")
    path = f"/api/connections/{cid}"
    question = client.post(path + "/sync", json=_march(1, 7, "next_gap")).json()
    monkeypatch.delenv("MONORI_VERIFIED_REFRESH")
    answer = {"code": "0000", "challengeId": question["challengeId"]}
    assert client.post(path + "/sms", json=answer).status_code == 409
    assert client.post(path + "/cancel").status_code == 200
    assert len(Source.calls) == 1


@pytest.mark.parametrize("mode", ["local", "remote"])
@pytest.mark.parametrize("event", ["success", "error", "question"])
def test_lease_takeover_fences_old_worker_and_cleanup(
    cid: int, client: TestClient, monkeypatch: pytest.MonkeyPatch, mode: str, event: str
) -> None:
    runner = remote_runner() if mode == "remote" else LocalRunner()
    monkeypatch.setattr(runtime, "get_runner", lambda: runner)
    original = Source.pull
    successor = []

    def takeover(self: Source, plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        with closing(db.connect()) as other:
            other.execute("UPDATE sync_leases SET expires_at=0 WHERE connection_id=?", (cid,))
            successor.append(sync_lease.claim(other, cid))
            other.commit()
        self.session = {"token": "obsolete"}
        if event == "question":
            raise SmsRequiredError(ConnectorChallenge(kind="code", prompt="Enter code"))
        if event == "error":
            msg = "obsolete"
            raise base.ConnectorError(msg)
        return original(self, plan, window)

    monkeypatch.setattr(Source, "pull", takeover)
    path = f"/api/connections/{cid}/sync"
    assert client.post(path, json=CUSTOM).status_code == 409
    with closing(db.connect()) as c:
        assert sync_lease.owner(c, cid) == successor[0]
        state = c.execute(
            "SELECT status,session_encrypted,last_error,pending_account_id"
            " FROM bank_connections WHERE id=?",
            (cid,),
        ).fetchone()
        assert tuple(state) == ("disconnected", None, None, None)
        assert not c.execute("SELECT 1 FROM sync_receipts").fetchall()
        assert not c.execute("SELECT 1 FROM transactions").fetchall()
    assert client.post(path, json=CUSTOM).status_code == 409


def test_another_api_cancels_parked_run(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    _link(client, cid, api.default_account(), "ask")
    path = f"/api/connections/{cid}"
    first = client.post(path + "/sync", json=CUSTOM).json()
    with monkeypatch.context() as other:
        other.setattr(runtime, "manual_runs", {})
        other.setattr(runtime, "get_runner", LocalRunner)
        assert client.post(path + "/cancel").status_code == 200
    answer = {"code": "0000", "challengeId": first["challengeId"]}
    assert client.post(path + "/sms", json=answer).status_code == 409
    assert len(Source.calls) == 1
    assert client.post(path + "/sync", json=CUSTOM).json()["challengeId"] != first["challengeId"]


@pytest.mark.parametrize("mode", ["local", "remote"])
def test_reopen_unkeyed_run_after_process_loss(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    path = f"/api/connections/{cid}/sync"
    status = path + "/progress"
    assert client.get(status).json() is None
    _link(client, cid, api.account("Second"), "ask")
    first = client.post(path, json=CUSTOM).json()
    saved = client.get(status).json()
    run_id = saved["runId"]
    assert saved == {
        "runId": run_id,
        "stage": "awaiting_user",
        "sourceCount": 2,
        "committedSources": 1,
        "inserted": 1,
        "skipped": 0,
    }
    resume = f"{path}/{run_id}/resume"
    monkeypatch.setattr(runtime, "manual_runs", {})
    runner = remote_runner() if mode == "remote" else LocalRunner()
    monkeypatch.setattr(runtime, "get_runner", lambda: runner)
    assert client.post(resume).status_code == 409
    with closing(db.connect()) as c:
        c.execute("UPDATE sync_leases SET expires_at=0")
        c.commit()
        journal = c.execute("SELECT * FROM sync_runs").fetchone()
        old_token = journal["lease_token"]
        assert "private-checkpoint" not in str(tuple(journal))
        assert first["challengeId"] not in str(tuple(journal))
    assert client.get(status).json() == {**saved, "stage": "interrupted"}
    assert api.snapshot().connections[0].status == "disconnected"
    again = client.post(resume).json()
    assert again["challengeId"] != first["challengeId"]
    assert client.get(status).json() == saved
    with closing(db.connect()) as c:
        live = sync_lease.owner(c, cid)
        assert live is not None
        assert live != old_token
        rows = c.execute("SELECT run_id, lease_token FROM sync_runs WHERE connection_id=?", (cid,))
        assert [tuple(row) for row in rows] == [(run_id, live)]
    sms = f"/api/connections/{cid}/sms"
    done = client.post(sms, json={"code": "0000", "challengeId": again["challengeId"]}).json()
    assert done["inserted"] == 2
    assert client.get(status).json() == {
        **saved,
        "stage": "completed",
        "committedSources": 2,
        "inserted": 2,
    }
    assert client.post(resume).json() == done
    assert [ref for ref, _ in Source.calls] == ["first", "ask", "ask", "ask"]
    other = login_as(client, "not-owner@example.com")
    assert client.get(status, headers=other).status_code == 404
    assert client.post(resume, headers=other).status_code == 404


def test_cancelled_progress_and_partial_replay(cid: int, client: TestClient, api: Api) -> None:
    path = f"/api/connections/{cid}"
    status = path + "/sync/progress"
    account = api.account("Second")
    _link(client, cid, account, "ask")
    client.post(path + "/sync", json=CUSTOM, headers=KEY).raise_for_status()
    client.post(path + "/cancel").raise_for_status()
    saved = client.get(status).json()
    assert saved["stage"] == "cancelled"
    assert saved["inserted"] == 1
    _link(client, cid, account, "partial")
    assert client.post(f"{path}/sync/{saved['runId']}/resume").status_code == 409
    client.post(path + "/sync", json=CUSTOM).raise_for_status()
    partial = client.get(status).json()
    assert partial["stage"] == "partial"
    assert partial["committedSources"] == 2
    assert partial["skipped"] == 1
    assert partial["runId"] != saved["runId"]
    client.post(f"{path}/sync/{partial['runId']}/resume").raise_for_status()
    assert client.get(status).json() == partial
    assert len(Source.calls) == 4


def test_progress_commit_failure_is_atomic(cid: int, client: TestClient, api: Api) -> None:
    path = f"/api/connections/{cid}/sync"
    with closing(db.connect()) as c:
        c.execute(
            "CREATE TRIGGER stop_progress BEFORE UPDATE OF committed_sources ON sync_runs"
            " BEGIN SELECT RAISE(ABORT,'no progress'); END"
        )
        c.commit()
        with pytest.raises(sqlite3.IntegrityError, match="no progress"):
            client.post(path, json=CUSTOM)
        assert not api.snapshot().transactions
        assert not c.execute("SELECT 1 FROM sync_receipts").fetchall()
        assert not c.execute("SELECT 1 FROM sync_coverage").fetchall()
        c.execute("DROP TRIGGER stop_progress")
        c.commit()
    saved = client.get(path + "/progress").json()
    assert saved["stage"] == "interrupted"
    assert saved["committedSources"] == saved["inserted"] == 0
    assert client.post(f"{path}/{saved['runId']}/resume").json()["inserted"] == 1


def test_failed_run_resume_and_old_replay_do_not_hide_latest(
    cid: int, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = f"/api/connections/{cid}/sync"
    with monkeypatch.context() as outage:
        outage.setattr(Source, "pull", Mock(side_effect=base.ConnectorError("private failure")))
        assert client.post(path, json=CUSTOM).status_code == 502
    saved = client.get(path + "/progress").json()
    assert saved["stage"] == "failed"
    assert saved["inserted"] == 0
    resume = f"{path}/{saved['runId']}/resume"
    assert client.post(resume).json()["inserted"] == 1
    assert client.get(path + "/progress").json()["runId"] == saved["runId"]
    assert client.post(path, json=CUSTOM).json()["skipped"] == 1
    latest = client.get(path + "/progress").json()
    assert latest["runId"] != saved["runId"]
    assert client.post(resume).json()["inserted"] == 1
    assert client.get(path + "/progress").json() == latest
    assert len(Source.calls) == 2


def test_cancel_records_progress_before_runner_cleanup(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    _link(client, cid, api.default_account(), "ask")
    path = f"/api/connections/{cid}"
    runner = runtime.get_runner()
    client.post(path + "/sync", json=CUSTOM).raise_for_status()
    started = Event()
    release = Event()
    cancel = runner.cancel

    def slow_cancel(identity: int) -> None:
        started.set()
        assert release.wait(10)
        cancel(identity)

    monkeypatch.setattr(runner, "cancel", slow_cancel)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(client.post, path + "/cancel")
        try:
            assert started.wait(10)
            assert client.get(path + "/sync/progress").json()["stage"] == "cancelled"
            assert client.post(path + "/cancel").status_code == 200
            assert client.post(path + "/sync", json=CUSTOM).status_code == 409
        finally:
            release.set()
        assert first.result().status_code == 200
    assert client.post(path + "/sync", json=CUSTOM).status_code == 200


RANGE = {"period": {"kind": "custom", "start": "2024-01-30", "end": "2024-04-01"}}
WINDOWS = [
    {"start": "2024-01-30", "end": "2024-02-29"},
    {"start": "2024-03-01", "end": "2024-03-31"},
    {"start": "2024-04-01", "end": "2024-04-01"},
]


@pytest.mark.parametrize("mode", ["local", "remote"])
@pytest.mark.parametrize("fault", ["before", "after"])
def test_resume_disjoint_windows_at_commit_boundary(
    cid: int, client: TestClient, monkeypatch: pytest.MonkeyPatch, mode: str, fault: str
) -> None:
    monkeypatch.setenv("MONORI_SYNC_WINDOWS", "1")
    runner = remote_runner() if mode == "remote" else LocalRunner()
    monkeypatch.setattr(runtime, "get_runner", lambda: runner)
    path = f"/api/connections/{cid}/sync"
    with closing(db.connect()) as c, monkeypatch.context() as crash:
        if fault == "before":
            c.execute(
                "CREATE TRIGGER stop_second BEFORE INSERT ON sync_receipts"
                " WHEN (SELECT count(*) FROM sync_receipts)=1"
                " BEGIN SELECT RAISE(ABORT,'crash'); END"
            )
            c.commit()
            with pytest.raises(sqlite3.IntegrityError, match="crash"):
                client.post(path, json=RANGE, headers=KEY)
            c.execute("DROP TRIGGER stop_second")
            c.commit()
        else:
            crash.setattr(receipts, "_record_receipt", Mock(side_effect=RuntimeError("crash")))
            with pytest.raises(RuntimeError, match="crash"):
                client.post(path, json=RANGE, headers=KEY)
        assert c.execute("SELECT COUNT(*) FROM sync_receipts").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM sync_coverage").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 1
        account = c.execute("SELECT account_id FROM sync_receipts").fetchone()[0]
    saved = client.get(path + "/progress").json()
    assert saved["stage"] == "interrupted"
    assert saved["sourceCount"] == 1
    assert saved["committedSources"] == 0
    assert saved["windows"] == {
        "total": 3,
        "committed": 1,
        "last": {
            "accountId": account,
            "requested": WINDOWS[0],
            "outcome": "complete",
        },
    }
    resume = f"{path}/{saved['runId']}/resume"
    monkeypatch.delenv("MONORI_SYNC_WINDOWS")
    response = client.post(resume)
    assert response.status_code == 409
    assert response.json() == {"detail": "multi-window sync is disabled"}
    monkeypatch.setenv("MONORI_SYNC_WINDOWS", "1")
    replacement = remote_runner() if mode == "remote" else LocalRunner()
    monkeypatch.setattr(runtime, "get_runner", lambda: replacement)
    done = client.post(resume).json()
    assert [item["requested"] for item in done["periods"]] == WINDOWS
    assert done["inserted"] == 3
    assert done["skipped"] == 0
    assert client.post(path, json=RANGE, headers=KEY).json() == done
    with closing(db.connect()) as c:
        assert c.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 3
    assert [plan.period.end.isoformat() for _, plan in Source.calls] == (
        ["2024-02-29"]
        + (["2024-03-31"] if fault == "before" else [])
        + ["2024-03-31", "2024-04-01"]
    )
    assert len({plan.snapshot_at for _, plan in Source.calls}) == 1
    final = client.get(path + "/progress").json()
    assert final["stage"] == "completed"
    assert final["committedSources"] == 1
    assert final["windows"]["committed"] == 3


@pytest.mark.parametrize("mode", ["local", "remote"])
def test_multiple_window_questions_and_partial_source(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    monkeypatch.setenv("MONORI_SYNC_WINDOWS", "1")
    runner = remote_runner() if mode == "remote" else LocalRunner()
    monkeypatch.setattr(runtime, "get_runner", lambda: runner)
    _link(client, cid, api.default_account(), "partial")
    _link(client, cid, api.account("Second"), "ask")
    path = f"/api/connections/{cid}"
    response = client.post(path + "/sync", json=RANGE, headers=KEY).json()
    for index in range(3):
        saved = client.get(path + "/sync/progress").json()
        assert saved["stage"] == "awaiting_user"
        assert saved["committedSources"] == 1
        assert saved["windows"]["committed"] == index + 3
        answer = {"challengeId": response["challengeId"], "code": "0000"}
        monkeypatch.delenv("MONORI_SYNC_WINDOWS")
        assert client.post(path + "/sms", json=answer).status_code == 409
        assert client.post(path + "/sync", json=RANGE, headers=KEY).status_code == 409
        monkeypatch.setenv("MONORI_SYNC_WINDOWS", "1")
        response = client.post(path + "/sms", json=answer).json()
        assert client.post(path + "/sms", json=answer).status_code == 409
    assert response["inserted"] == 3
    assert [item["outcome"] for item in response["periods"]] == ["partial"] * 3 + ["complete"] * 3
    assert client.get(path + "/sync/progress").json()["stage"] == "partial"
    with closing(db.connect()) as c:
        assert c.execute("SELECT COUNT(*) FROM sync_coverage").fetchone()[0] == 3
        assert c.execute("SELECT COUNT(*) FROM sync_receipts").fetchone()[0] == 6


def test_window_budget_checks_before_dispatch(
    cid: int, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = f"/api/connections/{cid}/sync"
    monkeypatch.setenv("MONORI_SYNC_WINDOWS", "1")
    large = {"period": {"kind": "custom", "start": "0001-01-01", "end": "2024-01-01"}}
    for endpoint in (path, path + "/preview"):
        response = client.post(endpoint, json=large)
        assert response.status_code == 422
        assert response.json() == {"detail": "too many sync windows"}
    assert not Source.calls
    assert client.get(path + "/progress").json() is None


def test_cancel_during_second_window_preserves_first_receipt(
    cid: int, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MONORI_SYNC_WINDOWS", "1")
    path = f"/api/connections/{cid}"
    started = Event()
    release = Event()
    original = Source.pull

    def pause(self: Source, plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        if window.end == date(2024, 3, 31):
            started.set()
            assert release.wait(10)
        return original(self, plan, window)

    monkeypatch.setattr(Source, "pull", pause)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.post, path + "/sync", json=RANGE, headers=KEY)
        try:
            assert started.wait(10)
            client.post(path + "/cancel").raise_for_status()
        finally:
            release.set()
        assert pending.result().status_code == 409
    saved = client.get(path + "/sync/progress").json()
    assert saved["stage"] == "cancelled"
    assert saved["inserted"] == 1
    assert saved["windows"]["committed"] == 1
    done = client.post(f"{path}/sync/{saved['runId']}/resume").json()
    assert done["inserted"] == 3
    assert [plan.period.end.isoformat() for _, plan in Source.calls] == [
        "2024-02-29",
        "2024-03-31",
        "2024-03-31",
        "2024-04-01",
    ]


@pytest.fixture
def background(monkeypatch: pytest.MonkeyPatch) -> Event:
    monkeypatch.setenv("MONORI_SYNC_BACKGROUND", "1")
    finished = Event()
    slots = BoundedSemaphore(4)
    release = slots.release

    def tracked() -> None:
        release()
        finished.set()

    monkeypatch.setattr(slots, "release", tracked)
    monkeypatch.setattr(runtime, "slots", slots)
    return finished


@pytest.mark.parametrize("cancel", [False, True])
def test_background_returns_before_pull_and_renews(
    cid: int,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    background: Event,
    *,
    cancel: bool,
) -> None:
    path = f"/api/connections/{cid}/sync"
    release = Event()
    renewed = Event()
    pull = Source.pull
    renew = sync_lease.renew

    def pause(self: Source, plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        assert release.wait(10)
        return pull(self, plan, window)

    def pulse(c: db.DatabaseConnection, identity: int, token: str) -> None:
        renew(c, identity, token)
        renewed.set()

    monkeypatch.setattr(Source, "pull", pause)
    monkeypatch.setattr(sync_lease, "HEARTBEAT_SECONDS", 0.05)
    monkeypatch.setattr(sync_lease, "renew", pulse)
    try:
        accepted = client.post(path + "?background=true", json=CUSTOM, headers=KEY)
        assert accepted.status_code == 202
        assert accepted.json()["stage"] == "running"
        assert renewed.wait(5)
        assert client.get(path + "/progress").json() == accepted.json()
        assert client.post(path, json=CUSTOM).status_code == 409
        if cancel:
            client.post(f"/api/connections/{cid}/cancel").raise_for_status()
    finally:
        release.set()
        assert background.wait(5)
    done = client.get(path + "/progress").json()
    assert done["stage"] == ("cancelled" if cancel else "completed")
    assert done["inserted"] == (0 if cancel else 1)
    resume = f"{path}/{done['runId']}/resume?background=true"
    background.clear()
    retry = client.post(resume)
    if cancel:
        assert retry.status_code == 202
        assert retry.json()["runId"] == done["runId"]
        assert background.wait(5)
    else:
        assert retry.status_code == 200
        assert retry.json()["inserted"] == 1
    assert client.get(path + "/progress").json()["stage"] == "completed"


def test_background_question(cid: int, client: TestClient, api: Api, background: Event) -> None:
    _link(client, cid, api.account("Second"), "ask")
    path = f"/api/connections/{cid}"
    accepted = client.post(path + "/sync?background=true", json=CUSTOM)
    assert accepted.status_code == 202
    assert background.wait(5)
    saved = client.get(path + "/sync/progress").json()
    assert saved["stage"] == "awaiting_user"
    resume = f"{path}/sync/{saved['runId']}/resume?background=true"
    question = client.post(resume)
    assert question.status_code == 200
    background.clear()
    answer = {"code": "1234", "challengeId": question.json()["challengeId"]}
    assert client.post(path + "/sms?background=true", json=answer).status_code == 202
    assert background.wait(5)
    assert client.get(path + "/sync/progress").json()["inserted"] == 2


def test_background_gates(cid: int, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    path = f"/api/connections/{cid}/sync?background=true"
    assert client.post(path).status_code == 422
    monkeypatch.delenv("MONORI_SYNC_BACKGROUND", raising=False)
    assert client.post(path, json=CUSTOM).status_code == 409
    monkeypatch.setenv("MONORI_SYNC_BACKGROUND", "1")
    monkeypatch.setattr(runtime, "slots", BoundedSemaphore(0))
    assert client.post(path, json=CUSTOM).status_code == 503
    assert client.get(f"/api/connections/{cid}/sync/progress").json() is None
    assert not Source.calls


def test_heartbeat_budget_and_takeover(cid: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sync_lease, "HEARTBEAT_SECONDS", 0)
    observed = Mock(wraps=sync_lease.renew)
    monkeypatch.setattr(sync_lease, "renew", observed)
    with closing(db.connect()) as c:
        token = sync_lease.claim(c, cid)
        c.commit()
        _pulse(Event(), cid, token)
        assert observed.call_count == 6
        sync_lease.release(c, cid, token)
        successor = sync_lease.claim(c, cid)
        c.commit()
        _pulse(Event(), cid, token)
        assert observed.call_count == 7
        assert sync_lease.owner(c, cid) == successor


def test_background_reuses_current_session_without_logging_it(
    cid: int,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    background: Event,
    caplog: pytest.LogCaptureFixture,
) -> None:
    sessions: list[JsonObject | None] = []
    credentials: list[JsonObject] = []
    pull = Source.pull

    def record(self: Source, plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        sessions.append(self.session)
        credentials.append(self.credentials)
        self.session = {"token": "private-session"}
        return pull(self, plan, window)

    monkeypatch.setattr(Source, "pull", record)
    path = f"/api/connections/{cid}/sync"
    client.post(path, json=CUSTOM).raise_for_status()
    accepted = client.post(path + "?background=true", json=CUSTOM)
    assert accepted.status_code == 202
    assert background.wait(5)
    assert sessions == [None, {"token": "private-session"}]
    assert credentials[0]["phone"] == "+7"
    assert credentials[1] == credentials[0]
    assert "private-session" not in caplog.text
    progress = client.get(path + "/progress")
    assert progress.json()["stage"] == "completed"
    assert "private-session" not in progress.text


def test_background_crash_is_resumable(
    cid: int,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    background: Event,
    caplog: pytest.LogCaptureFixture,
) -> None:
    path = f"/api/connections/{cid}/sync"
    with monkeypatch.context() as failed:
        failed.setattr(receipts, "apply_manual", Mock(side_effect=RuntimeError("private payload")))
        accepted = client.post(path + "?background=true", json=CUSTOM)
        assert accepted.status_code == 202
        assert background.wait(5)
    assert "Background sync interrupted" in caplog.messages
    assert "Worker error redacted" in caplog.text
    assert "private payload" not in caplog.text
    saved = client.get(path + "/progress").json()
    assert saved["stage"] == "interrupted"
    assert saved["inserted"] == 0
    assert client.post(f"{path}/{saved['runId']}/resume").json()["inserted"] == 1


def test_scoped_cancel_cannot_stop_new_run(cid: int, client: TestClient, api: Api) -> None:
    path = f"/api/connections/{cid}"
    client.post(path + "/sync", json=CUSTOM).raise_for_status()
    stale = client.get(path + "/sync/progress").json()["runId"]
    _link(client, cid, api.account("Second"), "ask")
    client.post(path + "/sync", json=CUSTOM).raise_for_status()
    current = client.get(path + "/sync/progress").json()
    assert client.post(f"{path}/cancel?run_id={stale}").status_code == 409
    assert client.get(path + "/sync/progress").json() == current
    client.post(f"{path}/cancel?run_id={current['runId']}").raise_for_status()
    assert client.get(path + "/sync/progress").json()["stage"] == "cancelled"


def test_invalid_manual_scope_never_dispatches(
    cid: int, api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = f"/api/connections/{cid}/sync"
    bad = {"Idempotency-Key": "a0000000-1234-1abc-8123-123456789abc"}
    rejected = client.post(path, json=CUSTOM, headers=bad)
    assert rejected.status_code == 422
    assert rejected.json() == {"detail": "invalid idempotency key"}
    assert client.post(path, json=CUSTOM, headers=[*KEY.items(), *KEY.items()]).status_code == 422
    assert client.post(path + "/00000000-0000-4000-8000-000000000001/resume").status_code == 404
    monkeypatch.delitem(base.REGISTRY, ("period", "fake"))
    response = client.post(path + "/preview", json=CUSTOM)
    assert response.status_code == 409
    assert response.json() == {"detail": "connector unavailable"}
    _link(client, 0, api.default_account(), "first")
    assert client.post(path + "/preview", json=CUSTOM).status_code == 400
    assert not Source.calls


@pytest.mark.parametrize(("field", "changed"), [("start", "2024-02-28"), ("end", "2024-03-02")])
def test_replay_checks_both_receipt_bounds(
    cid: int, client: TestClient, field: str, changed: str
) -> None:
    path = f"/api/connections/{cid}/sync"
    client.post(path, json=CUSTOM, headers=KEY).raise_for_status()
    with closing(db.connect()) as c:
        summary = json.loads(c.execute("SELECT summary FROM sync_receipts").fetchone()[0])
        summary["outcome"]["requested"][field] = changed
        c.execute("UPDATE sync_receipts SET summary=?", (json.dumps(summary),))
        c.commit()
    replay = client.post(path, json=CUSTOM, headers=KEY)
    assert replay.status_code == 409
    assert replay.json()["detail"] == "delivery period changed"
    assert len(Source.calls) == 1


def test_receipt_from_another_source_cannot_be_replayed(cid: int, client: TestClient) -> None:
    path = f"/api/connections/{cid}/sync"
    client.post(path, json=CUSTOM, headers=KEY).raise_for_status()
    with closing(db.connect()) as c:
        summary = json.loads(c.execute("SELECT summary FROM sync_receipts").fetchone()[0])
        summary["outcome"]["account_id"] += 1
        c.execute("UPDATE sync_receipts SET summary=?", (json.dumps(summary),))
        c.commit()
    replay = client.post(path, json=CUSTOM, headers=KEY)
    assert replay.status_code == 409
    assert replay.json()["detail"] == "delivery period changed"
    assert len(Source.calls) == 1


def test_unknown_cards_preserved_on_replay(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    def pull(_self: Source, _plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        rows = tuple(
            SyncRow(window.end.isoformat(), -100, "Cafe", "", "", tail)
            for tail in ("1234", "5678", "5678")
        )
        return SyncBatch(window=window, rows=rows, evidence="export")

    _link(client, cid, api.account("Second"), "second")
    monkeypatch.setattr(Source, "pull", pull)
    path = f"/api/connections/{cid}/sync"
    result = client.post(path, json=CUSTOM, headers=KEY).json()
    assert result["unmappedTails"] == [{"tail": "1234", "rows": 2}, {"tail": "5678", "rows": 4}]
    assert client.post(path, json=CUSTOM, headers=KEY).json() == result


def test_background_lost_journal_releases_claim(
    cid: int, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = f"/api/connections/{cid}/sync"
    monkeypatch.setenv("MONORI_SYNC_BACKGROUND", "1")
    monkeypatch.setattr(runtime, "slots", BoundedSemaphore(1))
    with monkeypatch.context() as missing:
        missing.setattr(connections.sync_progress, "latest", Mock(return_value=None))
        result = client.post(path + "?background=true", json=CUSTOM)
        assert result.status_code == 409
        assert result.json()["detail"] == "sync interrupted"
    assert not Source.calls
    progress = client.get(path + "/progress").json()
    assert progress["stage"] == "interrupted"
    assert client.post(f"{path}/{progress['runId']}/resume").json()["inserted"] == 1


def test_stale_journal_cannot_commit(cid: int, client: TestClient, api: Api) -> None:
    with closing(db.connect()) as c:
        c.execute(
            "CREATE TRIGGER lose_journal BEFORE UPDATE OF committed_sources ON sync_runs"
            " BEGIN SELECT RAISE(IGNORE); END"
        )
        c.commit()
        response = client.post(f"/api/connections/{cid}/sync", json=CUSTOM)
        assert response.status_code == 409
        assert response.json()["detail"] == "sync journal no longer matches the attempt"
        assert not c.execute("SELECT 1 FROM sync_receipts").fetchall()
    assert not api.snapshot().transactions


def test_heartbeat_shutdown_and_db_failure(
    cid: int, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(sync_lease, "HEARTBEAT_SECONDS", 0)
    stop = Event()
    with monkeypatch.context() as shutting_down:

        def stop_after_lock(c: sqlite3.Connection) -> None:
            assert isinstance(c, sqlite3.Connection)
            stop.set()

        shutting_down.setattr(db, "begin_write", stop_after_lock)
        renew = Mock()
        shutting_down.setattr(sync_lease, "renew", renew)
        _pulse(stop, cid, "expired")
        renew.assert_not_called()
    broken = Mock(side_effect=sqlite3.OperationalError("private database details"))
    monkeypatch.setattr(db, "connect", broken)
    _pulse(Event(), cid, "expired")
    broken.assert_called_once()
    assert (
        sync_lease.__name__,
        logging.WARNING,
        "Sync lease renewal failed",
    ) in caplog.record_tuples
    assert "private database details" not in caplog.text
    c = Mock()
    c.execute.return_value.fetchone.return_value = None
    with pytest.raises(RuntimeError, match=r"^Database clock unavailable$"):
        sync_lease.database_time(c)


def test_lost_worker_question_does_not_restart(cid: int, client: TestClient, api: Api) -> None:
    _link(client, cid, api.default_account(), "ask")
    path = f"/api/connections/{cid}"
    question = client.post(path + "/sync", json=CUSTOM).json()
    runtime.get_runner().cancel(cid)
    answer = client.post(
        path + "/sms", json={"challengeId": question["challengeId"], "code": "0000"}
    )
    assert answer.status_code == 409
    assert answer.json()["detail"] == "no matching challenge"
    assert len(Source.calls) == 1


@pytest.mark.usefixtures("refresh_clock")
def test_disconnected_baseline_requires_reverification(
    cid: int, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    coverage = manual_sync.sync_coverage
    orphan = coverage.SourceHistory(date(2024, 3, 1), [])
    monkeypatch.setattr(coverage, "history", Mock(return_value=orphan))
    response = client.post(
        f"/api/connections/{cid}/sync/preview", json={"period": {"kind": "incremental"}}
    )
    assert response.status_code == 409
    assert response.json()["detail"]["reason"] == "missing_baseline"
    assert not Source.calls


@pytest.mark.parametrize("race", ["none", "before_code", "before_claim"])
def test_legacy_credentials_upgrade_is_guarded(cid: int, client: TestClient, race: str) -> None:
    crypto = connections.crypto
    with closing(db.connect()) as c:
        c.execute(
            "UPDATE bank_connections SET credentials_encrypted=? WHERE id=?",
            (crypto.encrypt({"phone": "+7"}), cid),
        )
        if race == "before_code":
            c.execute(
                "CREATE TRIGGER skip_code BEFORE UPDATE OF credentials_encrypted"
                " ON bank_connections BEGIN SELECT RAISE(IGNORE); END"
            )
        if race == "before_claim":
            c.execute(
                "CREATE TRIGGER change_link AFTER UPDATE OF credentials_encrypted"
                " ON bank_connections BEGIN UPDATE accounts SET bank_ref='other'"
                " WHERE connection_id=NEW.id; END"
            )
        c.commit()
        result = client.post(f"/api/connections/{cid}/sync", json=CUSTOM)
        if race == "none":
            assert result.status_code == 200
            encrypted = c.execute("SELECT credentials_encrypted FROM bank_connections").fetchone()[
                0
            ]
            saved = crypto.decrypt(encrypted)
            assert saved
            assert len(str(saved["code"])) == 4
        else:
            assert result.status_code == 409
            assert "restart sync" in result.json()["detail"]
            assert not Source.calls


def test_lease_conflicts_cannot_extend_or_release_another_owner(cid: int) -> None:
    with closing(db.connect()) as c:
        db.begin_write(c)
        token = sync_lease.claim(c, cid)
        with pytest.raises(HTTPException) as busy:
            sync_lease.claim(c, cid)
        assert (busy.value.status_code, busy.value.detail) == (409, "manual sync already active")
        with pytest.raises(HTTPException) as stale:
            sync_lease.renew(c, cid, "superseded")
        assert (stale.value.status_code, stale.value.detail) == (409, "manual sync lease lost")
        sync_lease.release(c, cid, "superseded")
        assert sync_lease.owner(c, cid) == token
        sync_lease.release(c, cid, token)
        assert sync_lease.owner(c, cid) is None


def test_postgres_lease_clock_reads_wall_time_not_transaction_start() -> None:
    c = Mock()
    c.execute.return_value.fetchone.return_value = {"epoch": 123}
    assert sync_lease.database_time(c) == 123
    c.execute.assert_called_once_with(
        "SELECT FLOOR(EXTRACT(EPOCH FROM clock_timestamp()))::bigint AS epoch"
    )


@pytest.mark.parametrize("missing", ["attempt", "window", "part_attempt"])
def test_stored_plan_never_truncates_mismatched_sources(
    missing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MONORI_SYNC_WINDOWS", "1")
    body = manual_sync.Preset(kind="preset", value="last_7_days")
    plan = PullPlan.resolve(body.value, datetime(2024, 3, 7, tzinfo=UTC), Source.capabilities)
    sources = manual_sync.Sources(1, 7, [2, 3], "bindings")
    saved = manual_sync.RequestPlan(body, plan, sources.bindings, [uuid4(), uuid4()])
    if missing == "window":
        saved.windows = [plan.period]
    else:
        saved.attempts.pop()
        if missing == "part_attempt":
            saved.parts = [plan.period]
    with pytest.raises(ValueError, match="zip"):
        saved.deliveries(sources)


@pytest.mark.usefixtures("refresh_clock")
def test_today_only_baseline_and_gap_independence(
    cid: int, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = f"/api/connections/{cid}/sync"
    today = _march(7, 7)
    client.post(path, json=today).raise_for_status()
    preview = client.post(path + "/preview", json=INCREMENTAL)
    assert preview.json()[0]["requested"] == {"start": "2024-03-07", "end": "2024-03-07"}
    monkeypatch.setenv("MONORI_SYNC_OVERLAP_DAYS", "invalid")
    gap = client.post(path + "/preview", json=_march(6, 7, "next_gap"))
    assert gap.json()[0]["requested"] == {"start": "2024-03-06", "end": "2024-03-06"}
    assert len(Source.calls) == 1


@pytest.mark.usefixtures("cid")
def test_calendar_hidden_for_limited_sources_and_uses_bank_midnight(
    monkeypatch: pytest.MonkeyPatch, refresh_clock: Mock
) -> None:
    info = base.ConnectorInfo(
        bank="period", kind="fake", label="Demo", connection_params=[], account_params=[]
    )
    manual_sync.advertise(info)
    assert info.manual_periods is None
    caps = SyncCapabilities(
        timezone=ZoneInfo("America/New_York"), selection="range", history="unknown", resume="window"
    )
    monkeypatch.setattr(Source, "capabilities", caps)
    refresh_clock.now.return_value = datetime(2024, 3, 1, 2, tzinfo=UTC)
    manual_sync.advertise(info)
    assert info.manual_periods is not None
    assert info.manual_periods["today"] == "2024-02-29"
    assert info.manual_periods["this_month"] == "2024-02-01"
    assert info.manual_periods["last_month_end"] == "2024-01-31"


def test_archive_requires_independent_proof_and_single_source_limit(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = f"/api/connections/{cid}/sync"
    monkeypatch.setenv("MONORI_SYNC_ARCHIVE", "1")
    unsupported = client.post(path, json={"period": {"kind": "all_available"}})
    assert unsupported.status_code == 422
    assert unsupported.json() == {"detail": "verified archive boundary unavailable"}
    monkeypatch.setattr(Source, "single_source", True)
    _link(client, cid, api.account("Second"), "second")
    refused = client.post(path, json=CUSTOM)
    assert refused.status_code == 409
    assert refused.json() == {"detail": "this connector requires one linked account"}
    assert not Source.calls


@pytest.mark.parametrize("generation", [None, "obsolete"])
def test_unknown_receipt_generation_blocks_retry_before_pull(
    cid: int, client: TestClient, api: Api, generation: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = f"/api/connections/{cid}/sync"
    client.post(path, json=CUSTOM, headers=KEY).raise_for_status()
    run = client.get(path + "/progress").json()
    with closing(db.connect()) as c:
        c.execute("UPDATE sync_receipts SET generation=? WHERE connection_id=?", (generation, cid))
        c.commit()
    monkeypatch.setenv("MONORI_VERIFIED_REFRESH", "1")
    gap = client.post(path + "/preview", json=_march(1, 1, "next_gap"))
    assert gap.json()[0]["requested"] == {"start": "2024-03-01", "end": "2024-03-01"}
    for response in (
        client.post(path, json=CUSTOM, headers=KEY),
        client.post(f"{path}/{run['runId']}/resume"),
    ):
        assert response.status_code == 409
        assert response.json() == {"detail": "delivery source generation changed"}
    assert len(Source.calls) == 1
    assert len(api.snapshot().transactions) == 1
    assert client.get(path + "/progress").json() == run


def test_foreground_close_is_scoped_through_replay_and_new_challenges(
    cid: int, client: TestClient, api: Api
) -> None:
    _link(client, cid, api.default_account(), "ask")
    path = f"/api/connections/{cid}"
    headers = {"Idempotency-Key": str(uuid4())}
    first = client.post(path + "/sync", json=CUSTOM, headers=headers)
    run = first.headers["X-Sync-Run-Id"]
    assert run == client.get(path + "/sync/progress").json()["runId"]
    replay = client.post(path + "/sync", json=CUSTOM, headers=headers)
    assert replay.headers["X-Sync-Run-Id"] == run
    answer = {"code": "retry", "challengeId": first.json()["challengeId"]}
    assert client.post(path + "/sms", json=answer).headers["X-Sync-Run-Id"] == run
    assert client.post(f"{path}/cancel?run_id={run}").status_code == 200
    second = client.post(path + "/sync", json=CUSTOM).headers["X-Sync-Run-Id"]
    assert client.post(f"{path}/cancel?run_id={run}").status_code == 409
    assert client.post(f"{path}/cancel?run_id={second}").status_code == 200


def test_active_login_rejects_duplicate_then_releases(
    cid: int, client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    entered, finish = Event(), Event()

    start = runtime.get_runner().start

    def pause(request: SyncRequest) -> base.SyncResult:
        if request.scope is not None:
            return start(request)
        entered.set()
        assert finish.wait(10)
        return base.SyncResult([])

    monkeypatch.setattr(runtime.get_runner(), "start", pause)
    path = f"/api/connections/{cid}/sync"
    with ThreadPoolExecutor(max_workers=1) as pool:
        original = pool.submit(client.post, path)
        try:
            assert entered.wait(5)
            conflict = client.post(path, json=CUSTOM)
            assert conflict.status_code == 409
            assert "bank_sync stage=connection_busy" in caplog.messages
            assert conflict.json() == {
                "detail": "This bank login is already syncing. "
                "Wait for it to finish before retrying."
            }
            assert not Source.calls
        finally:
            finish.set()
        assert original.result().status_code == 200
    assert client.post(path, json=CUSTOM).status_code == 200
    assert len(Source.calls) == 1
    assert Source.calls[0][0] == "first"
    assert Source.calls[0][1].period == SyncPeriod(date(2024, 2, 29), date(2024, 3, 1))


@pytest.mark.parametrize("mode", ["local", "remote"])
def test_tbank_selected_account_survives_login_and_replay(
    mode: str, api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Bank(Source):
        def pull(self, plan: PullPlan, window: SyncPeriod) -> SyncBatch:
            super().pull(plan, window)
            rows = tuple(
                SyncRow(window.end.isoformat(), -100, "Cafe", "", "", tail)
                for tail in ("1234", "7777")
            )
            return SyncBatch(window=window, rows=rows)

    monkeypatch.setenv("MONORI_MANUAL_PERIODS", "1")
    monkeypatch.setenv("MONORI_SYNC_BACKGROUND", "1")
    monkeypatch.setitem(base.REGISTRY, ("tbank", "fake"), Bank)
    runner = remote_runner() if mode == "remote" else LocalRunner()
    monkeypatch.setattr(runtime, "get_runner", lambda: runner)
    Bank.calls = []
    cid = client.post(
        "/api/connections", json={"bank": "tbank", "kind": "fake", "credentials": {"phone": "+7"}}
    ).json()["id"]
    black = api.default_account()
    piggy = api.account("Piggy")
    client.patch(f"/api/accounts/{black}", json={"cardTails": ["1234"]}).raise_for_status()
    _link(client, cid, black, "ask")
    _link(client, cid, piggy, "savings")
    path = f"/api/connections/{cid}/sync"
    first = {**CUSTOM, "accountId": black}
    second = {**CUSTOM, "accountId": piggy}
    for invalid in [True, 0, "1", None]:
        assert client.post(path, json={**CUSTOM, "accountId": invalid}).status_code == 422
    foreign = api.account("Not linked")
    assert client.post(path, json={**CUSTOM, "accountId": foreign}).status_code == 404
    preview = client.post(path + "/preview", json=second).json()
    assert [item["accountId"] for item in preview] == [piggy]
    assert not Bank.calls
    question = client.post(path, json=first, headers=KEY).json()
    assert client.post(path, json=first, headers=KEY).json() == question
    assert client.post(path, json=second, headers=KEY).status_code == 409
    result = client.post(
        f"/api/connections/{cid}/sms", json={"challengeId": question["challengeId"], "code": "1234"}
    ).json()
    assert [a["accountId"] for a in result["accounts"]] == [black]
    assert client.post(path, json=first, headers=KEY).json() == result
    assert [ref for ref, _ in Bank.calls] == ["ask", "ask"]
    assert client.post(path, json=second, headers=KEY).status_code == 409
    assert client.post(path, json=CUSTOM, headers=KEY).status_code == 409
    run = client.get(path + "/progress").json()["runId"]
    assert client.post(f"{path}/{run}/resume").json()["inserted"] == 1
    for inserted, skipped in [(2, 0), (0, 2)]:
        result = client.post(path, json=second).json()
        assert [a["accountId"] for a in result["periods"]] == [piggy]
        assert (result["inserted"], result["skipped"]) == (inserted, skipped)
        assert result["unmappedTails"] == []
    assert [ref for ref, _ in Bank.calls] == ["ask", "ask", "savings", "savings"]
    assert sorted(tx.account_id for tx in api.snapshot().transactions) == [black, piggy, piggy]


def test_other_connectors_reject_account_scope(cid: int, client: TestClient, api: Api) -> None:
    response = client.post(
        f"/api/connections/{cid}/sync", json={**CUSTOM, "accountId": api.default_account()}
    )
    assert response.status_code == 422
    assert not Source.calls


def test_period_replay_fills_only_missing_unambiguous_cards(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    cards = iter(["", "*0012", "*9999"])

    class Runner:
        def start(self, request: SyncRequest) -> PeriodResult:
            assert request.scope is not None
            card = next(cards)
            window = request.scope.plan.period
            rows = tuple(
                SyncRow(window.end.isoformat(), -100, name, "", "", card)
                for name in ("Shop", "Cafe", "Cafe")
            )
            return PeriodResult(SyncBatch(window=window, rows=rows, evidence="export"), None)

    monkeypatch.setattr(runtime, "get_runner", Runner)
    for inserted in (3, 0, 0):
        body = client.post(f"/api/connections/{cid}/sync", json=CUSTOM).json()
        assert body["inserted"] == inserted
    assert sorted(tx.card for tx in api.snapshot().transactions) == ["", "", "*0012"]


@pytest.mark.parametrize("source", ["sheets", "workbook", "import", "sync"])
def test_period_replay_enriches_legacy_rows_only_on_the_same_account(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    other = api.account("Other")
    for account in (api.default_account(), other):
        for name in ("Cafe!", "Foreign", "Same!", "Same."):
            api.tx("2024-03-01", -100, TransactionOptions(account_id=account, description=name))
    with closing(db.connect()) as c:
        c.execute(
            "UPDATE transactions SET source=?, currency=CASE "
            "WHEN description='Foreign' THEN 'USD' ELSE '' END",
            (source,),
        )
        c.commit()

    class Runner:
        def start(self, request: SyncRequest) -> PeriodResult:
            assert request.scope is not None
            rows = tuple(
                SyncRow("2024-03-01T10:00:00", -100, name, "", "", "*0012", currency="RUB")
                for name in ("CAFE", "Foreign", "Same")
            )
            return PeriodResult(
                SyncBatch(window=request.scope.plan.period, rows=rows, evidence="export"), None
            )

    monkeypatch.setattr(runtime, "get_runner", Runner)
    body = client.post(f"/api/connections/{cid}/sync", json=CUSTOM).json()
    assert (body["inserted"], body["skipped"]) == (0, 3)
    assert [
        (tx.account_id, tx.description, tx.card) for tx in api.snapshot().transactions if tx.card
    ] == [(api.default_account(), "Cafe!", "*0012")]


@pytest.mark.parametrize("ref", ["tbank:123", "yandex_pay:history:card:detail:123"])
def test_period_replay_restores_missing_links(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch, ref: str
) -> None:
    refs = iter([None, ref, ref])

    class Runner:
        def start(self, request: SyncRequest) -> PeriodResult:
            assert request.scope is not None
            window = request.scope.plan.period
            link = next(refs)
            rows = tuple(
                SyncRow(
                    window.end.isoformat(),
                    -100,
                    name,
                    "",
                    "",
                    card,
                    bank_operation=link if name == "Shop" else None,
                )
                for name, card in [("Shop", "*0012"), ("Cafe", "")]
            )
            return PeriodResult(SyncBatch(window=window, rows=rows, evidence="export"), None)

    monkeypatch.setattr(runtime, "get_runner", Runner)
    for inserted in (2, 0, 0):
        body = client.post(f"/api/connections/{cid}/sync", json=CUSTOM).json()
        assert body["inserted"] == inserted
        assert [tx.description for tx in api.snapshot().transactions if tx.bank_url] == (
            [] if inserted else ["Shop"]
        )


def test_replay_distinguishes_repeated_payments_by_card_or_time(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = iter([False, True])

    class Runner:
        def start(self, request: SyncRequest) -> PeriodResult:
            assert request.scope is not None
            replay = next(runs)
            window = request.scope.plan.period
            rows = tuple(
                SyncRow(
                    f"{window.end.isoformat()}T{hour}:00:00",
                    -100,
                    "Cafe",
                    "",
                    "",
                    card,
                    bank_operation=f"tbank:{number}" if replay else None,
                )
                for number, (hour, card) in enumerate(
                    [
                        ("10", "1234"),
                        ("11", "1234"),
                        ("11", "5678"),
                        ("12", "5678"),
                        ("12", "5678"),
                    ],
                    1,
                )
            )
            return PeriodResult(
                SyncBatch(window=window, rows=rows[::-1] if replay else rows, evidence="export"),
                None,
            )

    monkeypatch.setattr(runtime, "get_runner", Runner)
    for inserted in (5, 0):
        body = client.post(f"/api/connections/{cid}/sync", json=CUSTOM).json()
        assert body["inserted"] == inserted
    assert sorted(
        (tx.date[11:13], tx.card, tx.bank_url.rsplit("/", 1)[1])
        for tx in api.snapshot().transactions
        if tx.bank_url
    ) == [("10", "*1234", "1"), ("11", "*1234", "2"), ("11", "*5678", "3")]


def test_old_tbank_heading_does_not_duplicate_on_previous_day_replay(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    stamp = int(datetime(2024, 2, 29, 20, 59, 59, tzinfo=UTC).timestamp()) * 1000
    ref = f"tbank:detail:123:{stamp}"
    runs = iter(
        [
            ("2024-03-01T00:00:00", ref),
            ("2024-02-29T23:59:59", None),
            ("2024-02-29T23:59:59", ref),
            ("2024-02-29T12:00:00", None),
        ]
    )

    class Runner:
        def start(self, request: SyncRequest) -> PeriodResult:
            assert request.scope is not None
            when, link = next(runs)
            row = SyncRow(when, -100, "Shop", "", "", "", bank_operation=link)
            batch = SyncBatch(window=request.scope.plan.period, rows=(row,), evidence="export")
            return PeriodResult(batch, None)

    monkeypatch.setattr(runtime, "get_runner", Runner)
    path = f"/api/connections/{cid}/sync"
    assert client.post(path, json=CUSTOM).json()["inserted"] == 1
    previous = {"period": {"kind": "custom", "start": "2024-02-29", "end": "2024-02-29"}}
    for inserted in (0, 0, 1):
        assert client.post(path, json=previous).json()["inserted"] == inserted
    assert len(api.snapshot().transactions) == 2
