# Copyright (c) 2026
"""Offline API connector through the standard import path and private worker."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, call
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from monori.common import JsonObject
from monori.server.app import db, sync_coverage, sync_lease, sync_schedule
from monori.server.app.connectors import base
from monori.server.app.connectors.periods import PullPlan, SyncBatch, SyncPeriod
from monori.server.app.main import app
from monori.server.app.pg_runtime import Record, record_factory
from monori.server.app.routers import connections, manual_sync, sync_progress
from monori.server.app.routers import sync_execution as execution
from monori.server.app.routers import sync_runtime as runtime
from monori.server.app.sync_runner import LocalRunner
from monori.server.tests.conftest import Api, login_as
from monori.server.tests.cursor_bank import CursorBank, Page
from monori.server.tests.sync_worker import remote_runner

PLAN = PullPlan.resolve("last_7_days", datetime(2024, 3, 1, tzinfo=UTC), CursorBank.capabilities)
WINDOW = PLAN.period
END = Page("source", WINDOW, "statement", (), None, complete=True)


@pytest.fixture(params=["local", "remote"])
def path(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, client: TestClient, api: Api
) -> str:
    monkeypatch.setenv("MONORI_MANUAL_PERIODS", "1")
    monkeypatch.setenv("MONORI_VERIFIED_REFRESH", "1")
    monkeypatch.delenv("MONORI_SYNC_OVERLAP_DAYS", raising=False)
    clock = Mock()
    clock.now.return_value = datetime(2024, 3, 1, tzinfo=UTC)
    monkeypatch.setattr(manual_sync, "datetime", clock)
    monkeypatch.setitem(base.REGISTRY, (CursorBank.bank, CursorBank.kind), CursorBank)
    runner = remote_runner() if request.param == "remote" else LocalRunner()
    monkeypatch.setattr(runtime, "get_runner", lambda: runner)
    created = client.post(
        "/api/connections",
        json={"bank": CursorBank.bank, "kind": CursorBank.kind, "credentials": {}},
    )
    cid = created.json()["id"]
    client.patch(
        f"/api/accounts/{api.default_account()}", json={"connectionId": cid, "bankRef": "source"}
    ).raise_for_status()
    return f"/api/connections/{cid}/sync"


def test_cursor_import(
    client: TestClient, api: Api, path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    rotations = []
    read = CursorBank.page

    def track(self: CursorBank, account: str, window: SyncPeriod, cursor: str | None) -> Page:
        rotations.append((self.session or {}).get("rotation"))
        return read(self, account, window, cursor)

    monkeypatch.setattr(CursorBank, "page", track)
    headers = {"Idempotency-Key": str(uuid4())}
    body = {"period": {"kind": "preset", "value": "last_7_days"}}
    start = client.post(path, json=body, headers=headers)
    assert start.status_code == 200, start.text
    assert start.json()["inserted"] == 2
    assert client.post(path, json=body, headers=headers).json() == start.json()
    refresh = client.post(path, json={"period": {"kind": "incremental"}})
    assert refresh.json()["skipped"] == 2
    assert rotations == [None, 1, 2, 3]
    assert len(api.snapshot().transactions) == 2
    assert "rotation" not in start.text
    assert "second" not in start.text


def test_loop_rolls_back(
    client: TestClient, path: str, monkeypatch: pytest.MonkeyPatch, api: Api
) -> None:
    read = CursorBank.page

    def loop(self: CursorBank, account: str, window: SyncPeriod, _cursor: str | None) -> Page:
        return read(self, account, window, None)

    monkeypatch.setattr(CursorBank, "page", loop)
    response = client.post(path, json={"period": {"kind": "preset", "value": "last_7_days"}})
    assert response.status_code == 502
    assert not api.snapshot().transactions
    with closing(db.connect()) as c:
        assert c.execute("SELECT session_encrypted FROM bank_connections").fetchone()[0] is None


@pytest.mark.parametrize(
    "bad",
    [
        replace(END, account="other"),
        replace(END, export="changed"),
        replace(END, window=replace(WINDOW, start=WINDOW.end)),
        replace(END, complete=False),
        replace(END, following="extra"),
        replace(END, events=(("a", base.SyncRow("2024-03-01", 100, "Changed", "", "", "")),)),
    ],
)
def test_reject_inconsistent_pages(bad: Page, monkeypatch: pytest.MonkeyPatch) -> None:
    bank = CursorBank({}, account_ref="source")
    first = bank.page("source", WINDOW, None)
    monkeypatch.setattr(bank, "page", Mock(side_effect=[first, bad]))
    with pytest.raises(base.ConnectorError):
        bank.pull(PLAN, WINDOW)


def test_empty_and_page_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    bank = CursorBank({}, account_ref="source")
    pages = Mock(
        side_effect=[END, *[replace(END, complete=False, following=str(i)) for i in range(32)]]
    )
    monkeypatch.setattr(bank, "page", pages)
    assert bank.pull(PLAN, WINDOW).status == "empty"
    with pytest.raises(base.ConnectorError, match="limit"):
        bank.pull(PLAN, WINDOW)


def test_invalid_session_requires_user() -> None:
    bank = CursorBank({}, session={"rotation": "expired"}, account_ref="source")
    with pytest.raises(base.PublicConnectorError, match="confirm access"):
        bank.pull(PLAN, WINDOW)
    assert bank.session == {"rotation": "expired"}


def test_reject_expired_cursor_and_missing_source() -> None:
    bank = CursorBank({})
    with pytest.raises(base.ConnectorError, match="scope"):
        bank.pull(PLAN, WINDOW)
    with pytest.raises(base.ConnectorError, match="continuation"):
        bank.page("source", WINDOW, "expired")


@pytest.fixture
def scheduled(client: TestClient, path: str, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("MONORI_SYNC_BACKGROUND", "1")
    monkeypatch.setenv("MONORI_SYNC_SCHEDULES", "1")
    endpoint = path + "/schedule"
    assert client.get(endpoint).json() is None
    assert client.put(endpoint, json={"hours": 6}).status_code == 409
    client.post(
        path, json={"period": {"kind": "preset", "value": "last_7_days"}}
    ).raise_for_status()
    return endpoint


def _due(client: TestClient, endpoint: str) -> str:
    created = client.put(endpoint, json={"hours": 6})
    assert created.status_code == 200, created.text
    assert created.json()["timezone"] == "UTC"
    assert created.json()["enabled"]
    connections.schedule_tick()
    assert client.get(endpoint).json() == created.json()
    with closing(db.connect()) as c:
        c.execute("UPDATE sync_schedules SET next_at=1")
        key = c.execute("SELECT slot_key FROM sync_schedules").fetchone()[0]
        c.commit()
    return str(key)


def test_scheduler_with_case_sensitive_postgres_records(
    client: TestClient, scheduled: str, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Use PostgreSQL record semantics with offline SQLite queries, not a live PostgreSQL server."""
    connect = db.connect
    now = datetime(2024, 3, 1, 23, 55, tzinfo=UTC)
    monkeypatch.setattr(sync_lease, "database_time", lambda _c: int(now.timestamp()))

    def record(
        cursor: sqlite3.Cursor, values: tuple[int | float | str | bytes | None, ...]
    ) -> Record:
        description = [SimpleNamespace(name=column[0].lower()) for column in cursor.description]
        return record_factory(Mock(description=description))(values)

    def strict_connection() -> sqlite3.Connection:
        c = connect()
        assert isinstance(c, sqlite3.Connection)
        c.row_factory = record
        return c

    monkeypatch.setattr(db, "connect", strict_connection)
    created = client.put(scheduled, json={"hours": 12})
    assert created.json()["nextAt"] == "2024-03-02T11:55:00Z"
    with closing(db.connect()) as c:
        uid, cid, bindings, key = c.execute(
            "SELECT user_id,connection_id,bindings,slot_key FROM sync_schedules"
        ).fetchone()
        account = api.default_account()
        assert sync_coverage.covered(c, uid, cid, account) == [WINDOW]
        assert sync_coverage.history(c, uid, cid, account, ZoneInfo("UTC")).baseline == WINDOW.start
        assert (
            sync_coverage.history(c, uid, cid, account, ZoneInfo("America/New_York")).baseline
            is None
        )
        assert sync_schedule.due(c) is None
        c.execute("UPDATE sync_schedules SET next_at=?", (int(now.timestamp()),))
        c.commit()
        assert sync_schedule.due(c) == (uid, cid, UUID(key))
        sources = manual_sync.Sources(uid, cid, [account], bindings)
        with pytest.raises(HTTPException) as stale:
            sync_schedule.reserve(c, sources, uuid4(), "UTC")
        assert (stale.value.status_code, stale.value.detail) == (409, "schedule changed")
        c.rollback()
    connections.schedule_tick()
    with closing(db.connect()) as c:
        new_key = c.execute("SELECT slot_key FROM sync_schedules").fetchone()[0]
        assert UUID(new_key).version == 4
        assert new_key != key
        progress = sync_progress.latest(c, uid, cid)
        assert progress is not None
        assert progress.stage == "completed"
        assert (progress.inserted, progress.skipped) == (0, 2)
        assert sync_progress.intent(c, uid, cid, progress.run_id).key == UUID(key)
        with pytest.raises(HTTPException) as missing:
            sync_progress.intent(c, uid, cid, uuid4())
        assert (missing.value.status_code, missing.value.detail) == (404, "sync run not found")
        token = sync_lease.claim(c, cid)
        with pytest.raises(HTTPException) as lost:
            sync_lease.renew(c, cid, str(uuid4()))
        assert (lost.value.status_code, lost.value.detail) == (409, "manual sync lease lost")
        assert sync_lease.owner(c, cid) == token


def test_schedule_consent(
    client: TestClient, scheduled: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for invalid in ({"hours": 1}, {"hours": 6, "enabled": True}, {"hours": "6"}):
        assert client.put(scheduled, json=invalid).status_code == 422

    def option() -> JsonObject:
        options = client.get("/api/connections/available").json()
        return next(item for item in options if item["bank"] == CursorBank.bank)

    assert option()["scheduleSync"] is True
    monkeypatch.setattr(CursorBank, "scheduled_session", False)
    assert "scheduleSync" not in option()
    denied = client.put(scheduled, json={"hours": 6})
    assert denied.status_code == 409
    assert denied.json()["detail"] == "connector requires manual sync"
    monkeypatch.setattr(CursorBank, "scheduled_session", True)
    _due(client, scheduled)
    other = login_as(client, "other@example.org")
    assert client.get(scheduled, headers=other).status_code == 404
    assert client.delete(scheduled, headers=other).status_code == 404
    assert client.put(scheduled, headers=other, json={"hours": 12}).status_code == 404
    monkeypatch.delenv("MONORI_SYNC_SCHEDULES")
    assert option()["scheduleSync"] is False
    connections.schedule_tick()
    denied = client.put(scheduled, json={"hours": 6})
    assert denied.status_code == 409
    assert denied.json()["detail"] == "scheduled sync disabled"
    assert not client.get(scheduled).json()["enabled"]
    assert client.delete(scheduled).status_code == 204
    assert client.get(scheduled).json() is None


def test_schedule_coalesces(
    client: TestClient, scheduled: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = _due(client, scheduled)
    pull = CursorBank.pull

    def verify(self: CursorBank, plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        assert not self.credentials
        assert self.session == {"rotation": 2}
        assert window.start == date(2024, 2, 28)
        return pull(self, plan, window)

    monkeypatch.setattr(CursorBank, "pull", verify)
    connections.schedule_tick()
    connections.schedule_tick()
    status = client.get(scheduled).json()
    assert status["outcome"] == "completed"
    assert status["enabled"]
    assert key not in str(status)
    with closing(db.connect()) as c:
        assert c.execute("SELECT COUNT(*) FROM sync_runs").fetchone()[0] == 2
        assert (
            c.execute("SELECT skipped FROM sync_runs WHERE request_key=?", (key,)).fetchone()[0]
            == 2
        )
        assert c.execute("SELECT slot_key FROM sync_schedules").fetchone()[0] != key


@pytest.mark.parametrize("mode", ["confirmation_required", "partial", "failed"])
def test_schedule_stops(
    client: TestClient, scheduled: str, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    _due(client, scheduled)
    challenge = base.SmsRequiredError(base.ConnectorChallenge(kind="code", prompt="Enter code"))
    pull = Mock(side_effect=challenge if mode == "confirmation_required" else base.ConnectorError())
    if mode == "partial":
        pull = Mock(side_effect=lambda _plan, window: SyncBatch(window=window, rows=()))
    monkeypatch.setattr(CursorBank, "pull", pull)
    connections.schedule_tick()
    connections.schedule_tick()
    pull.assert_called_once()
    status = client.get(scheduled).json()
    assert status["outcome"] == mode
    assert not status["enabled"]
    assert status["nextAt"] is None
    if mode == "confirmation_required":
        path = scheduled.removesuffix("/schedule")
        assert client.get(path + "/progress").json()["stage"] == "awaiting_user"
        client.post(path.removesuffix("/sync") + "/cancel").raise_for_status()


@pytest.mark.parametrize("binding", ["account", "connection"])
def test_schedule_rebinding(
    client: TestClient, scheduled: str, api: Api, monkeypatch: pytest.MonkeyPatch, binding: str
) -> None:
    _due(client, scheduled)
    if binding == "account":
        for ref in ("replacement", "source"):
            client.patch(
                f"/api/accounts/{api.default_account()}", json={"bankRef": ref}
            ).raise_for_status()
    else:
        with closing(db.connect()) as c:
            cid, kind = c.execute("SELECT id, kind FROM bank_connections").fetchone()
            for value in ("replacement", kind):
                c.execute("UPDATE bank_connections SET kind=? WHERE id=?", (value, cid))
            c.commit()
            assert (
                c.execute(
                    "SELECT COUNT(*) FROM sync_coverage WHERE connection_id=?", (cid,)
                ).fetchone()[0]
                == 0
            )
            assert (
                c.execute(
                    "SELECT COUNT(*) FROM sync_sources WHERE connection_id=?", (cid,)
                ).fetchone()[0]
                == 0
            )
    pull = Mock()
    monkeypatch.setattr(CursorBank, "pull", pull)
    connections.schedule_tick()
    pull.assert_not_called()
    assert not client.get(scheduled).json()["enabled"]


def test_schedule_fences_late_worker(
    client: TestClient, scheduled: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _due(client, scheduled)
    started = Event()
    release = Event()
    pull = CursorBank.pull

    def block(self: CursorBank, plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        started.set()
        assert release.wait(10)
        return pull(self, plan, window)

    monkeypatch.setattr(CursorBank, "pull", block)
    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(connections.schedule_tick)
        try:
            assert started.wait(5)
            assert client.get(scheduled).json()["outcome"] == "running"
            connections.schedule_tick()
            assert (
                client.post(
                    scheduled.removesuffix("/schedule"), json={"period": {"kind": "incremental"}}
                ).status_code
                == 409
            )
            client.delete(scheduled).raise_for_status()
        finally:
            release.set()
        worker.result()
    assert client.get(scheduled).json() is None


def test_schedule_crash_requires_new_consent(
    client: TestClient, scheduled: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _due(client, scheduled)
    crash = Mock(side_effect=RuntimeError("worker stopped"))
    monkeypatch.setattr(execution, "_manual_pull", crash)
    with pytest.raises(RuntimeError, match="worker stopped"):
        connections.schedule_tick()
    connections.schedule_tick()
    crash.assert_called_once()
    assert client.get(scheduled).json()["outcome"] == "interrupted"


def test_schedule_defers_to_manual_owner(client: TestClient, scheduled: str) -> None:
    key = _due(client, scheduled)
    cid = int(scheduled.split("/")[3])
    with closing(db.connect()) as c:
        token = sync_lease.claim(c, cid)
        c.commit()
        connections.schedule_tick()
        assert client.get(scheduled).json()["outcome"] == "scheduled"
        sync_lease.release(c, cid, token)
        c.commit()
    connections.schedule_tick()
    with closing(db.connect()) as c:
        assert (
            c.execute("SELECT stage FROM sync_runs WHERE request_key=?", (key,)).fetchone()[0]
            == "completed"
        )


def test_full_background_pool_leaves_scheduled_slot_due(
    client: TestClient, scheduled: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = _due(client, scheduled)
    slots = Mock()
    slots.acquire.return_value = False
    monkeypatch.setattr(runtime, "slots", slots)
    connections.schedule_tick()
    slots.acquire.assert_called_once_with(blocking=False)
    slots.release.assert_not_called()
    with closing(db.connect()) as c:
        due = sync_schedule.due(c)
        assert due is not None
        assert due[2] == UUID(key)


def test_schedule_loop_redacts_and_continues(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    stop = Mock()
    stop.wait.side_effect = [False, False, True]
    tick = Mock(side_effect=[RuntimeError("private token"), None])
    monkeypatch.setattr(connections, "schedule_tick", tick)
    connections.schedule_loop(stop)
    assert tick.call_count == 2
    assert stop.wait.call_args_list == [call(60)] * 3
    assert "Worker error redacted" in caplog.text
    assert "private token" not in caplog.text
    assert "Scheduled sync interrupted" in caplog.text


def test_schedule_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    started = Event()
    stopped = Event()

    def worker(stop: Event) -> None:
        started.set()
        if stop.wait(5):
            stopped.set()

    monkeypatch.setattr(connections, "schedule_loop", worker)
    for flag in (
        "MONORI_SYNC_SCHEDULES",
        "MONORI_MANUAL_PERIODS",
        "MONORI_VERIFIED_REFRESH",
        "MONORI_SYNC_BACKGROUND",
    ):
        monkeypatch.setenv(flag, "1")
    with TestClient(app):
        assert started.wait(2)
    assert stopped.is_set()


def test_other_connection_occupies_global_slot(
    client: TestClient, scheduled: str, api: Api
) -> None:
    _due(client, scheduled)
    created = client.post(
        "/api/connections",
        json={"bank": CursorBank.bank, "kind": CursorBank.kind, "credentials": {}},
    )
    other = created.json()["id"]
    account = api.account("Another")
    client.patch(
        f"/api/accounts/{account}", json={"connectionId": other, "bankRef": "other"}
    ).raise_for_status()
    client.post(
        f"/api/connections/{other}/sync",
        json={"period": {"kind": "preset", "value": "last_7_days"}},
    ).raise_for_status()
    with closing(db.connect()) as c:
        token = sync_lease.claim(c, other)
        c.execute(
            "UPDATE sync_runs SET stage='running',lease_token=? WHERE connection_id=?",
            (token, other),
        )
        c.commit()
        connections.schedule_tick()
        assert client.get(scheduled).json()["outcome"] == "scheduled"
        sync_lease.release(c, other, token)
        c.commit()
    connections.schedule_tick()
    assert client.get(scheduled).json()["outcome"] == "completed"


def _advance_retry(key: str, count: int, delay: int) -> None:
    with closing(db.connect()) as c:
        row = c.execute(
            "SELECT next_at,retry_count FROM sync_schedules WHERE slot_key=?", (key,)
        ).fetchone()
        assert row["retry_count"] == count
        assert row["next_at"] == delay
        c.execute("UPDATE sync_schedules SET next_at=1")
        c.commit()


def test_schedule_transient_budget(
    client: TestClient, scheduled: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = _due(client, scheduled)
    monkeypatch.setattr(sync_lease, "database_time", lambda _c: 10000)
    monkeypatch.setattr(sync_schedule.secrets, "randbelow", lambda bound: bound - 1)
    pull = Mock(side_effect=base.TemporaryReadError())
    monkeypatch.setattr(CursorBank, "pull", pull)
    path = scheduled.removesuffix("/schedule")
    for count, delay in enumerate((375, 750, 1500), 1):
        connections.schedule_tick()
        connections.schedule_tick()
        assert pull.call_count == count
        retry = client.get(scheduled).json()
        assert retry["enabled"]
        assert retry["outcome"] == "retry_wait"
        journal = client.get(path + "/progress").json()
        assert journal["stage"] == "retry_wait"
        resume = client.post(f"{path}/{journal['runId']}/resume")
        assert resume.status_code == 409
        assert resume.json()["detail"] == "scheduled retry pending"
        _advance_retry(key, count, 10000 + delay)
    connections.schedule_tick()
    connections.schedule_tick()
    assert pull.call_count == 4
    assert client.get(scheduled).json()["outcome"] == "failed"
    assert client.get(path + "/progress").json()["stage"] == "failed"


@pytest.mark.parametrize("partial", [False, True])
def test_retry_preserves_receipts(
    client: TestClient, scheduled: str, api: Api, monkeypatch: pytest.MonkeyPatch, *, partial: bool
) -> None:
    path = scheduled.removesuffix("/schedule")
    cid = int(path.split("/")[3])
    account = api.account("Another")
    client.patch(
        f"/api/accounts/{account}", json={"connectionId": cid, "bankRef": "other"}
    ).raise_for_status()
    client.post(
        path, json={"period": {"kind": "preset", "value": "last_7_days"}}
    ).raise_for_status()
    key = _due(client, scheduled)
    monkeypatch.setattr(sync_lease, "database_time", lambda _c: 10000)
    monkeypatch.setattr(sync_schedule.secrets, "randbelow", lambda _bound: 0)
    original = CursorBank.pull
    calls = []

    def temporary(self: CursorBank, plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        assert not self.credentials
        calls.append((self.account_ref, plan))
        if len(calls) == 2:
            raise base.TemporaryReadError(retry_after=900)
        if partial:
            return SyncBatch(window=window, rows=())
        return original(self, plan, window)

    monkeypatch.setattr(CursorBank, "pull", temporary)
    connections.schedule_tick()
    journal = client.get(path + "/progress").json()
    assert journal["committedSources"] == 1
    if partial:
        assert journal["stage"] == "failed"
        assert not client.get(scheduled).json()["enabled"]
        return
    _advance_retry(key, 1, 10900)
    clock = Mock()
    clock.now.return_value = datetime(2024, 3, 2, tzinfo=UTC)
    monkeypatch.setattr(manual_sync, "datetime", clock)
    connections.schedule_tick()
    done = client.get(path + "/progress").json()
    assert done["stage"] == "completed"
    assert done["runId"] == journal["runId"]
    assert done["committedSources"] == 2
    assert len(calls) == 3
    assert calls[1] == calls[2]
    assert calls[0][0] != calls[1][0]
    assert len(api.snapshot().transactions) == 4
    with closing(db.connect()) as c:
        assert c.execute("SELECT retry_count FROM sync_schedules").fetchone()[0] == 0


def test_retry_revocation(
    client: TestClient, scheduled: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _due(client, scheduled)
    pull = Mock(side_effect=base.TemporaryReadError())
    monkeypatch.setattr(CursorBank, "pull", pull)
    connections.schedule_tick()
    assert client.get(scheduled).json()["outcome"] == "retry_wait"
    client.delete(scheduled).raise_for_status()
    connections.schedule_tick()
    pull.assert_called_once()
    assert client.get(scheduled).json() is None


def test_temporary_checkpoint_fails_closed(
    client: TestClient, scheduled: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _due(client, scheduled)
    error = base.TemporaryReadError()
    error.checkpoint = {"token": "sensitive"}
    monkeypatch.setattr(CursorBank, "pull", Mock(side_effect=error))
    connections.schedule_tick()
    status = client.get(scheduled)
    assert status.json()["outcome"] == "failed"
    assert "sensitive" not in status.text


def test_revoked_during_temporary_failure(
    client: TestClient, scheduled: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _due(client, scheduled)

    def revoke(_plan: PullPlan, _window: SyncPeriod) -> SyncBatch:
        client.delete(scheduled).raise_for_status()
        raise base.TemporaryReadError

    pull = Mock(side_effect=revoke)
    monkeypatch.setattr(CursorBank, "pull", pull)
    connections.schedule_tick()
    connections.schedule_tick()
    pull.assert_called_once()
    assert client.get(scheduled).json() is None


def test_temporary_manual_read_does_not_schedule(
    client: TestClient, path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    pull = Mock(side_effect=base.TemporaryReadError(retry_after=60))
    monkeypatch.setattr(CursorBank, "pull", pull)
    result = client.post(path, json={"period": {"kind": "preset", "value": "last_7_days"}})
    assert result.status_code == 502
    assert client.get(path + "/schedule").json() is None
    assert client.get(path + "/progress").json()["stage"] == "failed"
    pull.assert_called_once()


def test_schedule_disabled_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MONORI_SYNC_SCHEDULES", raising=False)
    worker = Mock()
    monkeypatch.setattr(connections, "schedule_loop", worker)
    with TestClient(app):
        pass
    worker.assert_not_called()


def test_session_required_for_dispatch_and_consent(
    client: TestClient, scheduled: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _due(client, scheduled)
    with closing(db.connect()) as c:
        c.execute("UPDATE bank_connections SET session_encrypted=NULL")
        c.commit()
    pull = Mock()
    monkeypatch.setattr(CursorBank, "pull", pull)
    connections.schedule_tick()
    status = client.get(scheduled).json()
    assert not status["enabled"]
    assert status["outcome"] == "confirmation_required"
    denied = client.put(scheduled, json={"hours": 6})
    assert denied.status_code == 409
    assert denied.json()["detail"] == "confirmation required"
    pull.assert_not_called()


@pytest.mark.parametrize("same_key", [True, False])
def test_manual_question_between_selection_and_claim(
    client: TestClient, scheduled: str, monkeypatch: pytest.MonkeyPatch, *, same_key: bool
) -> None:
    key = _due(client, scheduled)
    challenge = base.SmsRequiredError(base.ConnectorChallenge(kind="code", prompt="Enter code"))
    pull = Mock(side_effect=challenge)
    monkeypatch.setattr(CursorBank, "pull", pull)
    path = scheduled.removesuffix("/schedule")
    with closing(db.connect()) as c:
        due = sync_schedule.due(c)
        assert due is not None
        headers = {"Idempotency-Key": key if same_key else str(uuid4())}
        intent = {"period": {"kind": "incremental"}}
        question = client.post(path, json=intent, headers=headers).json()
        assert "challengeId" in question
        monkeypatch.setattr(sync_schedule, "due", Mock(return_value=due))
        connections.schedule_tick()
        assert client.get(scheduled).json()["outcome"] == "scheduled"
        assert client.post(path, json=intent, headers=headers).json() == question
        pull.assert_called_once()
    client.post(path.removesuffix("/sync") + "/cancel").raise_for_status()


@pytest.mark.parametrize("answer", [False, True])
def test_legacy_io_excludes_other_starts(
    client: TestClient, scheduled: str, monkeypatch: pytest.MonkeyPatch, *, answer: bool
) -> None:
    path = scheduled.removesuffix("/schedule")
    sms = path.removesuffix("/sync") + "/sms"
    _due(client, scheduled)
    entered = Event()
    release = Event()

    def wait() -> base.SyncResult:
        entered.set()
        assert release.wait(10)
        return base.SyncResult([])

    def legacy(_self: CursorBank, _since: str | None = None) -> base.SyncResult:
        if answer:
            raise base.SmsRequiredError(base.ConnectorChallenge(kind="code", prompt="Enter code"))
        return wait()

    monkeypatch.setattr(CursorBank, "sync", legacy)
    monkeypatch.setattr(CursorBank, "resume_sync", lambda _self, _code: wait())
    if answer:
        assert client.post(path).json()["challenge"]["kind"] == "code"
    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = (
            pool.submit(client.post, sms, json={"code": "0000"})
            if answer
            else pool.submit(client.post, path)
        )
        try:
            assert entered.wait(5)
            connections.schedule_tick()
            assert client.get(scheduled).json()["outcome"] == "scheduled"
            assert client.post(path, json={"period": {"kind": "incremental"}}).status_code == 409
            assert client.post(path).status_code == 409
            assert client.post(sms, json={"code": "0000"}).status_code == 409
        finally:
            release.set()
        worker.result().raise_for_status()
    connections.schedule_tick()
    assert client.get(scheduled).json()["outcome"] == "completed"
