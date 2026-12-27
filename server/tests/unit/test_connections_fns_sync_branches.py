# Copyright (c) 2026

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pytest
from fastapi import HTTPException

import monori.server.app.db as dbmod
import monori.server.app.routers.connections as conns
from monori.server.app import crypto
from monori.server.app.connectors.base import (
    ConnectorChallenge,
    PublicConnectorError,
    SmsRequiredError,
    SyncResult,
)
from monori.server.app.db import DatabaseConnection
from monori.server.app.domain_types import ConnectionStatus
from monori.server.app.fns import FNS_CONFIRMATION_REQUIRED, FNS_SIGN_IN_EXPIRED, Receipt
from monori.server.app.routers import connection_fns as fns_sync
from monori.server.app.routers import fns_receipts, manual_sync
from monori.server.app.routers import sync_runtime as runtime
from monori.server.app.routers.connection_fns import _sync_fns
from monori.server.app.routers.connections_models import SmsBody, SyncResponse, SyncStatusResponse
from monori.server.app.routers.sync_runtime import load as _load
from monori.server.app.sync_runner import NoPendingLoginError, SyncRequest


def _receipt() -> Receipt:
    return Receipt(
        key="f:1:2",
        issued="2026-01-01T00:00:00",
        total=10000,
        amount=5000,
        operation=1,
        seller="Seller",
        inn="1",
        place="Place",
    )


class FakeRunner:
    def __init__(self, result: SyncResult | None = None, error: Exception | None = None) -> None:
        self.result = result
        self.error = error
        self.started: list[SyncRequest] = []
        self.resumed: list[tuple[int, str]] = []
        self.cancelled: list[int] = []

    def start(self, request: SyncRequest) -> SyncResult:
        self.started.append(request)
        if self.error is not None:
            raise self.error
        assert self.result is not None
        return self.result

    def resume(self, cid: int, code: str) -> SyncResult:
        self.resumed.append((cid, code))
        if self.error is not None:
            raise self.error
        assert self.result is not None
        return self.result

    def cancel(self, cid: int) -> None:
        self.cancelled.append(cid)


class FakeLease:
    def __init__(self) -> None:
        self.claimed: list[int] = []
        self.renewed: list[tuple[int, str]] = []
        self.released: list[str] = []

    def claim(self, _c: DatabaseConnection, cid: int) -> str:
        self.claimed.append(cid)
        return "token-1"

    def renew(self, _c: DatabaseConnection, cid: int, token: str) -> None:
        self.renewed.append((cid, token))

    def release(self, _c: DatabaseConnection, _cid: int, token: str) -> None:
        self.released.append(token)

    @staticmethod
    def owner(_c: DatabaseConnection, _cid: int) -> str | None:
        return None

    @contextmanager
    def heartbeat(self, _cid: int, _token: str) -> Iterator[None]:
        yield


class FakeSchedule:
    def __init__(self) -> None:
        self.reserved: list[tuple[uuid.UUID, str]] = []
        self.finished: list[tuple[uuid.UUID, str, bool]] = []

    @staticmethod
    def enabled() -> bool:
        return True

    def reserve(
        self, _c: DatabaseConnection, _sources: manual_sync.Sources, key: uuid.UUID, zone: str
    ) -> None:
        self.reserved.append((key, zone))

    def finish(
        self, _c: DatabaseConnection, key: uuid.UUID, outcome: str, *, claimed: bool
    ) -> None:
        self.finished.append((key, outcome, claimed))


def _result(session: dict[str, int]) -> SyncResult:
    return SyncResult(rows=[], session=session, receipts=[_receipt()])


def _make_db(
    tmp_path: Path,
    *,
    status: ConnectionStatus,
    session: dict[str, int],
) -> DatabaseConnection:
    c = dbmod.connect(str(tmp_path / "fns.db"))
    c.execute(
        "INSERT INTO users (email, email_canonical, password_hash, created_at)"
        " VALUES ('u@e.co', 'u@e.co', 'h', 't')",
    )
    c.execute(
        "INSERT INTO bank_connections (id, user_id, bank, kind, status,"
        " credentials_encrypted, session_encrypted, created_at, updated_at)"
        " VALUES (1, 1, 'fns', 'api', ?, ?, ?, 't', 't')",
        (
            status.value,
            crypto.encrypt({"phone": "+7"}),
            crypto.encrypt(session),
        ),
    )
    c.commit()
    return c


class FakeMatcher:
    def __init__(self) -> None:
        self.calls: list[tuple[int, bool]] = []

    def __call__(
        self, _db: DatabaseConnection, _uid: int, incoming: list[Receipt], *, auto_link: bool
    ) -> fns_receipts.Report:
        self.calls.append((len(incoming), auto_link))
        return fns_receipts.Report(new=1)


def _patch(
    monkeypatch: pytest.MonkeyPatch, runner: FakeRunner, lease: FakeLease
) -> tuple[FakeSchedule, FakeMatcher]:
    schedule = FakeSchedule()
    matcher = FakeMatcher()
    monkeypatch.setattr(fns_sync, "sync_lease", lease)
    monkeypatch.setattr(fns_sync, "sync_schedule", schedule)
    monkeypatch.setattr(runtime, "get_runner", lambda: runner)
    monkeypatch.setattr(fns_receipts, "match_receipts", matcher)
    return schedule, matcher


def _armed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: ConnectionStatus, runner: FakeRunner
) -> tuple[DatabaseConnection, FakeLease, FakeSchedule, FakeMatcher]:
    c = _make_db(tmp_path, status=status, session={"sid": 1})
    lease = FakeLease()
    schedule, matcher = _patch(monkeypatch, runner, lease)
    return c, lease, schedule, matcher


@pytest.mark.parametrize(
    "period",
    [
        manual_sync.Incremental(kind="incremental"),
        manual_sync.NextGap(kind="next_gap", start=date(2020, 1, 1), end=date(2020, 1, 3)),
    ],
)
def test_fns_verified_refresh_still_requires_rollout_flags(
    monkeypatch: pytest.MonkeyPatch, period: manual_sync.Selection
) -> None:
    body = manual_sync.ManualBody(period=period)
    monkeypatch.delenv("MONORI_MANUAL_PERIODS", raising=False)
    monkeypatch.delenv("MONORI_VERIFIED_REFRESH", raising=False)
    with pytest.raises(HTTPException, match="manual periods are disabled") as disabled:
        manual_sync.capabilities(body, "fns", "playwright", 0)
    assert disabled.value.status_code == 409
    monkeypatch.setenv("MONORI_MANUAL_PERIODS", "1")
    with pytest.raises(HTTPException, match="verified refresh is disabled") as gated:
        manual_sync.capabilities(body, "fns", "playwright", 0)
    assert gated.value.status_code == 409


def test_rejects_answer_when_no_login_is_awaiting_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    c, lease, _, _ = _armed(tmp_path, monkeypatch, ConnectionStatus.CONNECTED, FakeRunner())
    row = _load(c, 1, 1)
    with pytest.raises(HTTPException) as caught:
        _sync_fns(c, 1, row, manual=SmsBody(code="1234"))
    assert caught.value.status_code == 409
    assert caught.value.detail == FNS_SIGN_IN_EXPIRED
    assert not lease.claimed
    c.close()


def test_successful_start_saves_session_and_reports_connected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = FakeRunner(result=_result({"sid": 2}))
    c, lease, schedule, matcher = _armed(tmp_path, monkeypatch, ConnectionStatus.CONNECTED, runner)
    row = _load(c, 1, 1)
    response = _sync_fns(c, 1, row)
    assert isinstance(response, SyncResponse)
    assert response.status == ConnectionStatus.CONNECTED
    assert response.inserted == 1
    assert response.skipped == 0
    assert matcher.calls == [(1, False)]
    request = runner.started[0]
    assert request.connection_id == 1
    assert request.credentials == {"phone": "+7"}
    assert request.session == {"sid": 1}
    saved = c.execute(
        "SELECT status, session_encrypted FROM bank_connections WHERE id=1"
    ).fetchone()
    assert saved[0] == "connected"
    assert crypto.decrypt(saved[1]) == {"sid": 2}
    assert lease.claimed == [1]
    assert lease.released == ["token-1"]
    assert not schedule.finished
    c.close()


def test_resume_completes_an_awaiting_sms_login(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = FakeRunner(result=_result({"sid": 9}))
    c, _, _, _ = _armed(tmp_path, monkeypatch, ConnectionStatus.AWAITING_SMS, runner)
    row = _load(c, 1, 1)
    response = _sync_fns(c, 1, row, manual=SmsBody(code="42"))
    assert isinstance(response, SyncResponse)
    assert response.status == ConnectionStatus.CONNECTED
    assert runner.resumed == [(1, "42")]
    saved = c.execute("SELECT status FROM bank_connections WHERE id=1").fetchone()
    assert saved[0] == "connected"
    c.close()


def test_resume_of_a_missing_login_conflicts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = FakeRunner(error=NoPendingLoginError("gone"))
    c, lease, _, _ = _armed(tmp_path, monkeypatch, ConnectionStatus.AWAITING_SMS, runner)
    row = _load(c, 1, 1)
    with pytest.raises(HTTPException) as caught:
        _sync_fns(c, 1, row, manual=SmsBody(code="42"))
    assert caught.value.status_code == 409
    assert caught.value.detail == FNS_SIGN_IN_EXPIRED
    assert lease.released == ["token-1"]
    c.close()


def test_sms_challenge_parks_a_manual_sync_as_awaiting_sms(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    challenge = ConnectorChallenge(kind="code", prompt="enter the code")
    error = SmsRequiredError(challenge)
    error.checkpoint = {"parked": True}
    runner = FakeRunner(error=error)
    c, _, _, _ = _armed(tmp_path, monkeypatch, ConnectionStatus.CONNECTED, runner)
    row = _load(c, 1, 1)
    response = _sync_fns(c, 1, row)
    assert isinstance(response, SyncStatusResponse)
    assert response.status == ConnectionStatus.AWAITING_SMS
    assert response.message == "enter the code"
    assert response.challenge is challenge
    saved = c.execute(
        "SELECT status, last_error, session_encrypted FROM bank_connections WHERE id=1"
    ).fetchone()
    assert saved[0] == "awaiting_sms"
    assert saved[1] is None
    assert crypto.decrypt(saved[2]) == {"parked": True}
    c.close()


def test_sms_challenge_on_a_scheduled_slot_conflicts_and_marks_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    error = SmsRequiredError(ConnectorChallenge(kind="code", prompt="enter the code"))
    runner = FakeRunner(error=error)
    c, _, schedule, _ = _armed(tmp_path, monkeypatch, ConnectionStatus.CONNECTED, runner)
    row = _load(c, 1, 1)
    slot = uuid.uuid4()
    with pytest.raises(HTTPException) as caught:
        _sync_fns(c, 1, row, slot=slot)
    assert caught.value.status_code == 409
    assert caught.value.detail == "confirmation required"
    saved = c.execute("SELECT status, last_error FROM bank_connections WHERE id=1").fetchone()
    assert saved[0] == "error"
    assert saved[1] == FNS_CONFIRMATION_REQUIRED
    assert runner.cancelled == [1]
    assert schedule.finished == [(slot, "confirmation_required", True)]
    c.close()


def test_connector_error_fails_the_connection_and_reports_the_slot_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = FakeRunner(error=PublicConnectorError("fns is down"))
    c, lease, schedule, _ = _armed(tmp_path, monkeypatch, ConnectionStatus.CONNECTED, runner)
    row = _load(c, 1, 1)
    slot = uuid.uuid4()
    with pytest.raises(HTTPException) as caught:
        _sync_fns(c, 1, row, slot=slot)
    assert caught.value.status_code == 502
    assert caught.value.detail == "fns is down"
    saved = c.execute("SELECT status, last_error FROM bank_connections WHERE id=1").fetchone()
    assert saved[0] == "error"
    assert saved[1] == "fns is down"
    assert lease.released == ["token-1"]
    assert schedule.finished == [(slot, "failed", True)]
    c.close()


def test_public_confirmation_required_error_finishes_the_slot_as_confirmation_required(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = FakeRunner(error=PublicConnectorError(FNS_CONFIRMATION_REQUIRED))
    c, _, schedule, _ = _armed(tmp_path, monkeypatch, ConnectionStatus.CONNECTED, runner)
    row = _load(c, 1, 1)
    slot = uuid.uuid4()
    with pytest.raises(HTTPException) as caught:
        _sync_fns(c, 1, row, slot=slot)
    assert caught.value.status_code == 502
    assert caught.value.detail == FNS_CONFIRMATION_REQUIRED
    assert schedule.finished == [(slot, "confirmation_required", True)]
    c.close()


def test_scheduled_slot_send_empty_credentials_and_finishes_completed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = FakeRunner(result=_result({"sid": 3}))
    c, _, schedule, _ = _armed(tmp_path, monkeypatch, ConnectionStatus.CONNECTED, runner)
    row = _load(c, 1, 1)
    slot = uuid.uuid4()
    response = _sync_fns(c, 1, row, slot=slot)
    assert isinstance(response, SyncResponse)
    assert runner.started[0].credentials == {}
    assert schedule.finished == [(slot, "completed", True)]
    assert schedule.reserved == [(slot, "Europe/Moscow")]
    c.close()


@pytest.mark.parametrize("lost", ["credentials", "session"])
def test_unreadable_fns_connection_returns_conflict_before_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lost: str
) -> None:
    monkeypatch.setenv("MONORI_ENCRYPTION_KEY", crypto.generate_key())
    c, lease, _, _ = _armed(tmp_path, monkeypatch, ConnectionStatus.CONNECTED, FakeRunner())
    try:
        monkeypatch.setenv("MONORI_ENCRYPTION_KEY", crypto.generate_key())
        if lost == "session":
            c.execute(
                "UPDATE bank_connections SET credentials_encrypted=? WHERE id=1",
                (crypto.encrypt({"phone": "+7"}),),
            )
            c.commit()
        row = _load(c, 1, 1)
        with pytest.raises(HTTPException) as error:
            _sync_fns(c, 1, row)
        assert error.value.status_code == 409
        assert "Re-enter your credentials" in error.value.detail
        assert not lease.claimed
        assert _load(c, 1, 1) == row
    finally:
        c.close()
