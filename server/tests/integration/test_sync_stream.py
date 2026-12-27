# Copyright (c) 2026
"""Exercise the same closed-day feed on a local runner and the private HTTP worker."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Event
from typing import ClassVar, override
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient

from monori.server.app import db, sync_protocol, sync_runner, sync_service
from monori.server.app.connectors import base
from monori.server.app.connectors.periods import PullPlan, SyncBatch, SyncCapabilities, SyncPeriod
from monori.server.app.routers import connections, manual_sync
from monori.server.app.routers import sync_runtime as runtime
from monori.server.app.sync_protocol import BatchAck, Scope, StaleAckError, StreamClose
from monori.server.app.sync_runner import (
    LocalRunner,
    NoPendingLoginError,
    RemoteRunner,
    SyncRequest,
)
from monori.server.tests.conftest import Api
from monori.server.tests.sync_worker import remote_runner

BODY = {"period": {"kind": "custom", "start": "2024-02-28", "end": "2024-03-03"}}
END_DAYS = ["2024-03-03", "2024-03-01", "2024-02-28"]
type Runner = LocalRunner | RemoteRunner


class Feed(base.Connector):
    capabilities = SyncCapabilities(
        timezone=ZoneInfo("Europe/Moscow"),
        selection="newest_first",
        history="unknown",
        resume="replay",
        stream_days=2,
    )
    calls: ClassVar[list[tuple[str, str]]] = []
    closed: ClassVar[list[str]] = []
    position = ""

    def pull(self, plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        assert window == plan.period
        assert not self.position
        return self._read("start", plan)

    def pull_next(self, plan: PullPlan) -> SyncBatch:
        assert self.position
        if self.account_ref == "ask" and self.position == END_DAYS[0]:
            raise base.SmsRequiredError(base.ConnectorChallenge(kind="pin", prompt="PIN"))
        if self.account_ref == "partial":
            return SyncBatch(window=plan.period, rows=())
        return self._read("next", plan)

    def resume_pull(self, plan: PullPlan, code: str) -> SyncBatch:
        assert code == "0000"
        return self._read("answer", plan)

    def _read(self, operation: str, plan: PullPlan) -> SyncBatch:
        self.position = plan.period.end.isoformat()
        self.calls.append((operation, self.position))
        row = base.SyncRow(self.position, -100, "Cafe", "", "", "")
        return SyncBatch(window=plan.period, rows=(row,), evidence="crossed_start")

    @override
    def close(self) -> None:
        self.closed.append(self.position)


@pytest.fixture(params=["local", "remote"], autouse=True)
def runner(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Runner:
    sync_service.close_all_pending()
    Feed.calls = []
    Feed.closed = []
    monkeypatch.setitem(base.REGISTRY, ("feed", "test"), Feed)
    monkeypatch.setenv("MONORI_SYNC_STREAMS", "1")
    monkeypatch.setenv("MONORI_MANUAL_PERIODS", "1")
    worker = LocalRunner() if request.param == "local" else remote_runner()
    monkeypatch.setattr(runtime, "get_runner", lambda: worker)
    return worker


@pytest.fixture
def path(client: TestClient, api: Api) -> str:
    created = client.post(
        "/api/connections", json={"bank": "feed", "kind": "test", "credentials": {"phone": "+7"}}
    )
    cid = created.json()["id"]
    client.patch(
        f"/api/accounts/{api.default_account()}", json={"connectionId": cid, "bankRef": "first"}
    ).raise_for_status()
    return f"/api/connections/{cid}"


@pytest.fixture
def scopes() -> list[Scope]:
    plan = PullPlan.resolve("last_7_days", datetime(2024, 3, 3, 12, tzinfo=UTC), Feed.capabilities)
    parts = list(plan.stream_windows())
    body = manual_sync.Preset(kind="preset", value="last_7_days")
    saved = manual_sync.RequestPlan(body, plan, "", [uuid4() for _ in parts], parts=parts)
    return saved.deliveries(manual_sync.Sources(1, 7, [2], ""))


def start(worker: Runner, scope: Scope) -> base.SyncResult:
    return worker.start(SyncRequest(7, "feed", "test", {}, None, None, "ready", scope))


def test_ack_replay_and_final_close(runner: Runner, scopes: list[Scope]) -> None:
    first, second, third, last = scopes
    start(runner, first)
    assert first.stream_id is not None
    runner.close_stream(7, StreamClose(stream_id=first.stream_id, final_attempt=first.attempt_id))
    with pytest.raises(NoPendingLoginError):
        runner.resume(7, "legacy")
    with pytest.raises(NoPendingLoginError):
        runner.next_batch(7, replace(first.ack(), stream_id=uuid4()), second)
    result = runner.next_batch(7, first.ack(), second)
    result.rows[0].description = "changed by importer"
    replay = runner.next_batch(7, first.ack(), second)
    assert replay.rows[0].description == "Cafe"
    assert len(Feed.calls) == 2
    runner.next_batch(7, second.ack(), third)
    with pytest.raises(NoPendingLoginError):
        runner.next_batch(7, first.ack(), second)
    runner.next_batch(7, third.ack(), last)
    close = StreamClose(stream_id=first.stream_id, final_attempt=last.attempt_id)
    runner.close_stream(7, close)
    runner.close_stream(7, close)
    assert len(Feed.closed) == 1
    assert len(Feed.calls) == 4


def test_concurrent_ack_cannot_skip_a_window(
    runner: Runner, scopes: list[Scope], monkeypatch: pytest.MonkeyPatch
) -> None:
    entered = Event()
    release = Event()
    original = Feed.pull_next

    def slow(self: Feed, plan: PullPlan) -> SyncBatch:
        entered.set()
        assert release.wait(10)
        return original(self, plan)

    monkeypatch.setattr(Feed, "pull_next", slow)
    start(runner, scopes[0])
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(runner.next_batch, 7, scopes[0].ack(), scopes[1])
        try:
            assert entered.wait(10)
            with pytest.raises(NoPendingLoginError):
                runner.next_batch(7, scopes[0].ack(), scopes[1])
        finally:
            release.set()
        assert pending.result().rows[0].date == END_DAYS[1]
    runner.cancel(7)
    assert len(Feed.calls) == 2


def test_replacement_and_invalid_suffix(runner: Runner, scopes: list[Scope]) -> None:
    first = scopes[0]
    with pytest.raises(base.ConnectorError):
        start(runner, replace(first, following=first.following[1:]))
    assert not Feed.calls
    start(runner, first)
    newer = uuid4()
    start(runner, replace(first, stream_id=newer))
    assert first.stream_id is not None
    runner.close_stream(7, StreamClose(stream_id=first.stream_id))
    with pytest.raises(NoPendingLoginError):
        runner.next_batch(7, first.ack(), scopes[1])
    runner.next_batch(7, replace(first.ack(), stream_id=newer), replace(scopes[1], stream_id=newer))
    runner.cancel(7)


def test_old_worker_receives_no_credentials(scopes: list[Scope]) -> None:
    def old(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/v3/capabilities"
        return httpx.Response(404)

    with (
        httpx.Client(base_url="http://sync", transport=httpx.MockTransport(old)) as client,
        pytest.raises(base.ConnectorError, match=r"^Streaming requires worker protocol v3$"),
    ):
        start(RemoteRunner("http://sync", client), scopes[0])


def test_stream_otp_after_first_commit(
    path: str, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.patch(
        f"/api/accounts/{api.default_account()}", json={"bankRef": "ask"}
    ).raise_for_status()
    monkeypatch.delenv("MONORI_SYNC_STREAMS")
    assert client.post(path + "/sync", json=BODY).status_code == 409
    monkeypatch.setenv("MONORI_SYNC_STREAMS", "1")
    question = client.post(path + "/sync", json=BODY).json()
    progress = client.get(path + "/sync/progress").json()
    assert progress["stage"] == "awaiting_user"
    assert progress["windows"]["committed"] == 1
    assert len(api.snapshot().transactions) == 1
    answer = {"code": "0000", "challengeId": question["challengeId"]}
    done = client.post(path + "/sms", json=answer).json()
    assert done["inserted"] == 3
    assert [p["requested"]["end"] for p in done["periods"]] == END_DAYS
    assert [op for op, _ in Feed.calls] == ["start", "answer", "next"]
    assert Feed.closed == [END_DAYS[-1]]
    assert client.post(path + "/sms", json=answer).status_code == 409
    assert client.post(f"{path}/sync/{progress['runId']}/resume").json() == done
    assert len(Feed.calls) == 3


def test_no_ack_before_commit_and_reopen(path: str, client: TestClient, api: Api) -> None:
    with closing(db.connect()) as c:
        c.execute(
            "CREATE TRIGGER stop_second BEFORE INSERT ON sync_receipts"
            " WHEN (SELECT count(*) FROM sync_receipts)=1 BEGIN SELECT RAISE(ABORT,'crash'); END"
        )
        c.commit()
        with pytest.raises(sqlite3.IntegrityError, match="crash"):
            client.post(path + "/sync", json=BODY)
        c.execute("DROP TRIGGER stop_second")
        c.commit()
    assert Feed.calls == [("start", END_DAYS[0]), ("next", END_DAYS[1])]
    assert Feed.closed == [END_DAYS[1]]
    saved = client.get(path + "/sync/progress").json()
    assert saved["inserted"] == 1
    assert saved["stage"] == "interrupted"
    done = client.post(f"{path}/sync/{saved['runId']}/resume").json()
    assert done["inserted"] == 3
    assert Feed.calls[2:] == [("start", END_DAYS[1]), ("next", END_DAYS[2])]
    assert len(api.snapshot().transactions) == 3


def test_unclosed_stream_stops_at_last_committed_day(
    path: str, client: TestClient, api: Api
) -> None:
    client.patch(
        f"/api/accounts/{api.default_account()}", json={"bankRef": "partial"}
    ).raise_for_status()
    assert client.post(path + "/sync", json=BODY).status_code == 502
    saved = client.get(path + "/sync/progress").json()
    assert saved["stage"] == "failed"
    assert saved["windows"]["committed"] == 1
    assert len(api.snapshot().transactions) == 1
    assert not sync_service.PENDING


def test_parked_batch_expires(
    runner: Runner, scopes: list[Scope], monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [100.0]
    for module in (sync_runner, sync_service):
        monkeypatch.setattr(module, "monotonic", lambda: clock[0])
    start(runner, scopes[0])
    clock[0] += 600
    with pytest.raises(NoPendingLoginError):
        runner.next_batch(7, scopes[0].ack(), scopes[1])
    assert Feed.closed == [END_DAYS[0]]


def test_worker_loss_after_commit_restarts_at_unacknowledged_window(
    runner: Runner, path: str, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def lose_worker(cid: int, ack: BatchAck, expected: Scope) -> base.SyncResult:
        with closing(db.connect()) as c:
            receipt = c.execute(
                "SELECT 1 FROM sync_receipts WHERE attempt_id=?", (str(ack.attempt_id),)
            ).fetchone()
            assert receipt is not None
        runner.cancel(cid)
        fresh = remote_runner() if isinstance(runner, RemoteRunner) else LocalRunner()
        monkeypatch.setattr(runtime, "get_runner", lambda: fresh)
        return fresh.next_batch(cid, ack, expected)

    monkeypatch.setattr(runner, "next_batch", lose_worker)
    interrupted = client.post(path + "/sync", json=BODY)
    assert interrupted.status_code == 409
    assert "stream interrupted" in interrupted.text
    saved = client.get(path + "/sync/progress").json()
    assert saved["stage"] == "interrupted"
    done = client.post(f"{path}/sync/{saved['runId']}/resume").json()
    assert done["inserted"] == 3
    assert Feed.calls == [("start", END_DAYS[0]), ("start", END_DAYS[1]), ("next", END_DAYS[2])]


def test_late_stream_response_cannot_replace_newer_generation(
    runner: Runner, scopes: list[Scope], monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = scopes[:2]
    original = Feed.pull_next
    newer = uuid4()

    def replace_before_return(self: Feed, plan: PullPlan) -> SyncBatch:
        start(runner, replace(first, stream_id=newer))
        return original(self, plan)

    start(runner, first)
    with monkeypatch.context() as takeover:
        takeover.setattr(Feed, "pull_next", replace_before_return)
        with pytest.raises(NoPendingLoginError):
            runner.next_batch(7, first.ack(), second)
    runner.next_batch(7, replace(first.ack(), stream_id=newer), replace(second, stream_id=newer))
    runner.cancel(7)


def test_ack_requires_a_stream_and_matching_successor(scopes: list[Scope], runner: Runner) -> None:
    first, second, third, _ = scopes
    ordinary = replace(
        first,
        stream_id=None,
        following=(),
        plan=replace(first.plan, capabilities=replace(Feed.capabilities, stream_days=None)),
    )
    with pytest.raises(StaleAckError):
        ordinary.ack()
    assert not replace(first, plan=ordinary.plan).valid_stream()
    with pytest.raises(base.ConnectorError):
        start(runner, replace(first, plan=ordinary.plan))
    start(runner, first)
    with pytest.raises((NoPendingLoginError, base.ConnectorError)):
        runner.next_batch(7, first.ack(), third)
    if isinstance(runner, LocalRunner):
        assert len(Feed.calls) == 1
    runner.next_batch(7, first.ack(), second)
    with pytest.raises((NoPendingLoginError, base.ConnectorError)):
        runner.next_batch(7, first.ack(), third)
    assert len(Feed.calls) == 2
    assert first.stream_id is not None
    runner.close_stream(7, StreamClose(stream_id=first.stream_id))


@pytest.mark.parametrize("bad_status", [True, False])
def test_stream_unavailable_or_wrong_window(scopes: list[Scope], *, bad_status: bool) -> None:
    first, second, *_ = scopes

    def reply(_request: httpx.Request) -> httpx.Response:
        if bad_status:
            return httpx.Response(503, text="private")
        return httpx.Response(
            200,
            json={
                "attempt": str(second.attempt_id),
                "stream_id": str(second.stream_id),
                "status": "batch",
                "batch": {
                    "window": {"start": "2024-01-01", "end": "2024-01-01"},
                    "rows": [],
                    "evidence": "empty",
                },
            },
        )

    message = "Stream continuation unavailable" if bad_status else "Unexpected sync window"
    with (
        httpx.Client(base_url="http://sync", transport=httpx.MockTransport(reply)) as client,
        pytest.raises(base.ConnectorError, match=f"^{message}$"),
    ):
        RemoteRunner("http://sync", client).next_batch(7, first.ack(), second)


def test_stream_refuses_incremental(
    path: str, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MONORI_VERIFIED_REFRESH", "1")
    result = client.post(path + "/sync", json={"period": {"kind": "incremental"}})
    assert result.status_code == 409
    assert "explicit finite period" in result.json()["detail"]
    assert not Feed.calls


def test_stream_mutated_after_worker_rejected(
    path: str, client: TestClient, api: Api, runner: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = runner.start

    def mutate(request: SyncRequest) -> base.SyncResult:
        result = original(request)
        result.rows.clear()
        return result

    monkeypatch.setattr(runner, "start", mutate)
    assert client.post(path + "/sync", json=BODY).status_code == 502
    assert not api.snapshot().transactions
    assert client.get(path + "/sync/progress").json()["windows"]["committed"] == 0
    assert len(Feed.calls) == 1


def test_stream_identity_and_exact_window_limit(scopes: list[Scope]) -> None:
    first, second, *_ = scopes
    assert first.valid_stream()
    assert not replace(first, stream_id=None, following=()).valid_stream()
    assert not replace(first, following=first.following[1:]).valid_stream()
    assert not replace(first, attempt_id=second.attempt_id).valid_stream()
    step = first.following[0]
    assert step.period.start is not None
    oversized = replace(step.period, start=step.period.start - timedelta(days=1))
    assert not replace(first, following=(replace(step, period=oversized),)).valid_stream()
    incompatible = replace(first.plan, capabilities=replace(Feed.capabilities, stream_days=3))
    with pytest.raises(base.ConnectorError, match=r"^Unsupported sync plan$"):
        sync_protocol.PeriodAttempt(Feed({}), replace(first, plan=incompatible))
    assert Feed.closed == [""]
    assert not Feed.calls


def test_exact_payload_limit_then_unclosed_window(
    scopes: list[Scope], monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second, *_ = scopes
    attempt = sync_protocol.PeriodAttempt(Feed({}, account_ref="partial"), first)
    assert attempt.key is None
    assert attempt.pending is None
    expected = Feed({}).pull(first.plan, first.plan.period)
    monkeypatch.setattr(sync_protocol, "MAX_BATCH_ROWS", len(expected.rows))
    monkeypatch.setattr(
        sync_protocol, "MAX_BATCH_BYTES", len(sync_protocol.BATCH.dump_json(expected))
    )
    attempt.pending = attempt.advance()
    assert attempt.pending.batch == expected
    assert attempt.accept(first.ack(), second) is None
    with pytest.raises(base.ConnectorError, match=r"^Stream window was not closed$"):
        attempt.advance()
    assert attempt.pending is None
