# Copyright (c) 2026
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import ClassVar, override
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import TypeAdapter

import monori.server.app.connectors.fake
from monori.common import JsonObject
from monori.server.app import sync_protocol, sync_service
from monori.server.app.connectors import base
from monori.server.app.connectors.base import (
    ConnectorChallenge,
    ConnectorError,
    PublicConnectorError,
    SmsRequiredError,
    SyncResult,
)
from monori.server.app.connectors.fns import FnsConnector
from monori.server.app.connectors.periods import PullPlan, SyncBatch, SyncCapabilities, SyncPeriod
from monori.server.app.fns import Receipt
from monori.server.app.sync_protocol import PeriodChallengeError, PeriodResult, Scope
from monori.server.app.sync_runner import (
    LocalRunner,
    NoPendingLoginError,
    RemoteRunner,
    SyncRequest,
    get_runner,
)
from monori.server.tests.sync_worker import remote_runner

CREDS: JsonObject = {"phone": "+70000000000", "password": "pw"}
PUBLIC_ERROR = "Start bank sync again."
type Runner = LocalRunner | RemoteRunner


@pytest.fixture(params=["local", "remote"])
def runner(request: pytest.FixtureRequest) -> Runner:
    sync_service.PENDING.clear()
    if request.param == "local":
        return LocalRunner()
    return remote_runner()


def test_otp_flow(runner: Runner) -> None:
    with pytest.raises(SmsRequiredError):
        runner.start(SyncRequest(1, "fake", "fake", CREDS, None, None))
    result = runner.resume(1, "0000")
    assert len(result.rows) == 2
    assert result.session == {"token": "ok"}


def test_cached_session_skips_otp(runner: Runner) -> None:
    result = runner.start(SyncRequest(1, "fake", "fake", CREDS, {"token": "ok"}, None))
    assert len(result.rows) == 2


@pytest.mark.parametrize(
    "receipts",
    [[], [Receipt("1:2:3", "2026-02-01T09:00:00", 5000, -4500, 1, "Shop", "123", "Market")]],
)
def test_receipts_survive_start_and_resume(
    runner: Runner, monkeypatch: pytest.MonkeyPatch, receipts: list[Receipt]
) -> None:
    class ReceiptConnector(base.Connector):
        @override
        def sync(self, since: str | None = None) -> SyncResult:
            if self.session is None:
                raise SmsRequiredError(ConnectorChallenge(kind="code", prompt="Enter code"))
            return SyncResult([], session=self.session, receipts=receipts)

        @override
        def resume_sync(self, code: str) -> SyncResult:
            return SyncResult([], session={"token": "ok"}, receipts=receipts)

    monkeypatch.setitem(base.REGISTRY, ("test", "receipts"), ReceiptConnector)
    request = SyncRequest(1, "test", "receipts", {}, None, None)
    with pytest.raises(SmsRequiredError):
        runner.start(request)
    resumed = runner.resume(1, "0000")
    assert resumed.rows == []
    assert resumed.session == {"token": "ok"}
    assert resumed.receipts == receipts
    assert runner.start(replace(request, session=resumed.session)) == resumed


def test_connector_error(runner: Runner) -> None:
    expected = sync_service.SYNC_FAILED if isinstance(runner, RemoteRunner) else "missing phone"
    with pytest.raises(ConnectorError) as ei:
        runner.start(SyncRequest(1, "fake", "fake", {}, None, None))
    assert expected in str(ei.value)


class PublicFailureConnector(base.Connector):
    bank = "public-failure"
    kind = "public-failure"
    hidden = True

    @override
    def sync(self, since: str | None = None) -> SyncResult:
        raise PublicConnectorError(PUBLIC_ERROR)


def test_public_connector_error_is_preserved(
    runner: Runner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(
        base.REGISTRY,
        (PublicFailureConnector.bank, PublicFailureConnector.kind),
        PublicFailureConnector,
    )

    with pytest.raises(PublicConnectorError, match=PUBLIC_ERROR):
        runner.start(
            SyncRequest(
                1,
                PublicFailureConnector.bank,
                PublicFailureConnector.kind,
                CREDS,
                None,
                None,
            )
        )


def test_resume_without_login(runner: Runner) -> None:
    with pytest.raises(NoPendingLoginError):
        runner.resume(7, "0000")


def test_cancel_drops_pending(runner: Runner) -> None:
    with pytest.raises(SmsRequiredError):
        runner.start(SyncRequest(1, "fake", "fake", CREDS, None, None))
    runner.cancel(1)
    with pytest.raises(NoPendingLoginError):
        runner.resume(1, "0000")


def test_remote_maps_transport_failure_to_connector_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/runs/1"
        msg = "refused"
        raise httpx.ConnectError(msg)

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://sync")
    r = RemoteRunner("http://sync", client=client)
    with pytest.raises(ConnectorError, match="sync service unavailable"):
        r.start(SyncRequest(1, "fake", "fake", CREDS, None, None))


@pytest.mark.parametrize("challenge", [None, {"kind": "missing", "prompt": "sensitive"}])
def test_invalid_remote_challenge_is_a_sanitized_failure(challenge: JsonObject | None) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "awaiting_sms", "challenge": challenge})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://sync")
    runner = RemoteRunner("http://sync", client=client)
    with pytest.raises(ConnectorError, match=r"^sync service returned an invalid challenge$"):
        runner.start(SyncRequest(1, "fake", "fake", CREDS, None, None))


@pytest.mark.parametrize("content", [b"not json", b"[1, 2]"])
def test_remote_maps_malformed_response_to_connector_error(content: bytes) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/runs/1"
        return httpx.Response(200, content=content)

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://sync")
    r = RemoteRunner("http://sync", client=client)
    with pytest.raises(ConnectorError, match="invalid response"):
        r.start(SyncRequest(1, "fake", "fake", CREDS, None, None))


class ClosableConnector(base.Connector):
    bank = "closable"
    kind = "closable"
    hidden = True
    closed: int = 0

    def __init__(
        self,
        credentials: JsonObject | None,
        session: JsonObject | None = None,
        account_ref: str | None = None,
    ) -> None:
        self.account_ref = account_ref
        self.credentials = credentials or {}
        self.session = session

    @override
    def sync(self, since: str | None = None) -> SyncResult:
        msg = "code sent"
        raise SmsRequiredError(ConnectorChallenge(kind="code", prompt=msg))

    @override
    def resume_sync(self, code: str) -> SyncResult:
        msg = "bad code"
        raise ConnectorError(msg)

    @override
    def close(self) -> None:
        type(self).closed += 1


def test_failed_resume_closes_connector(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(base.REGISTRY, ("closable", "closable"), ClosableConnector)
    ClosableConnector.closed = 0
    runner = LocalRunner()
    with pytest.raises(SmsRequiredError):
        runner.start(SyncRequest(1, "closable", "closable", CREDS, None, None))
    with pytest.raises(ConnectorError, match="bad code"):
        runner.resume(1, "0000")
    assert ClosableConnector.closed == 1
    with pytest.raises(NoPendingLoginError):
        runner.resume(1, "0000")


def test_service_failed_resume_closes_connector(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(base.REGISTRY, ("closable", "closable"), ClosableConnector)
    ClosableConnector.closed = 0
    sync_service.PENDING.clear()
    service = TestClient(sync_service.app)
    service.post("/runs/1", json={"bank": "closable", "kind": "closable", "credentials": CREDS})
    r = service.post("/runs/1/sms", json={"code": "0000"})
    assert r.json()["status"] == "error"
    assert ClosableConnector.closed == 1
    assert 1 not in sync_service.PENDING


class RecordingConnector(base.Connector):
    bank = "recording"
    kind = "recording"
    hidden = True
    last_since: str | None = None

    def __init__(
        self,
        credentials: JsonObject | None,
        session: JsonObject | None = None,
        account_ref: str | None = None,
    ) -> None:
        self.account_ref = account_ref
        self.credentials = credentials or {}
        self.session = session

    @override
    def sync(self, since: str | None = None) -> SyncResult:
        type(self).last_since = since
        return SyncResult([], session=None)

    @override
    def resume_sync(self, code: str) -> SyncResult:
        msg = "no login in progress"
        raise ConnectorError(msg)

    @override
    def close(self) -> None:
        return None


class RetryOtpConnector(base.Connector):
    bank = "retryotp"
    kind = "retryotp"
    hidden = True
    closed: int = 0

    def __init__(
        self,
        credentials: JsonObject | None,
        session: JsonObject | None = None,
        account_ref: str | None = None,
    ) -> None:
        self.account_ref = account_ref
        self.credentials = credentials or {}
        self.session = session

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
        type(self).closed += 1


class FailingCloseConnector(ClosableConnector):
    bank = "failclose"
    kind = "failclose"

    @override
    def close(self) -> None:
        type(self).closed += 1
        msg = "close blew up"
        raise RuntimeError(msg)


def test_since_is_passed_through(runner: Runner, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(base.REGISTRY, ("recording", "recording"), RecordingConnector)
    RecordingConnector.last_since = None
    runner.start(SyncRequest(1, "recording", "recording", CREDS, None, "2026-01-01"))
    assert RecordingConnector.last_since == "2026-01-01"


def test_new_start_closes_previous_pending(runner: Runner, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(base.REGISTRY, ("closable", "closable"), ClosableConnector)
    ClosableConnector.closed = 0
    with pytest.raises(SmsRequiredError):
        runner.start(SyncRequest(1, "closable", "closable", CREDS, None, None))
    with pytest.raises(SmsRequiredError):
        runner.start(SyncRequest(1, "closable", "closable", CREDS, None, None))
    assert ClosableConnector.closed == 1


def test_cancel_closes_pending_connector(runner: Runner, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(base.REGISTRY, ("closable", "closable"), ClosableConnector)
    ClosableConnector.closed = 0
    with pytest.raises(SmsRequiredError):
        runner.start(SyncRequest(1, "closable", "closable", CREDS, None, None))
    runner.cancel(1)
    assert ClosableConnector.closed == 1


def test_failing_close_never_masks_the_flow(
    runner: Runner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(base.REGISTRY, ("failclose", "failclose"), FailingCloseConnector)
    FailingCloseConnector.closed = 0
    with pytest.raises(SmsRequiredError):
        runner.start(SyncRequest(1, "failclose", "failclose", CREDS, None, None))
    runner.cancel(1)
    assert FailingCloseConnector.closed == 1
    with pytest.raises(SmsRequiredError):
        runner.start(SyncRequest(2, "failclose", "failclose", CREDS, None, None))
    expected = sync_service.SYNC_FAILED if isinstance(runner, RemoteRunner) else "bad code"
    with pytest.raises(ConnectorError) as ei:
        runner.resume(2, "0000")
    assert expected in str(ei.value)
    assert FailingCloseConnector.closed == 2


def test_rejected_code_keeps_login_alive(runner: Runner, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(base.REGISTRY, ("retryotp", "retryotp"), RetryOtpConnector)
    RetryOtpConnector.closed = 0
    with pytest.raises(SmsRequiredError):
        runner.start(SyncRequest(1, "retryotp", "retryotp", CREDS, None, None))
    with pytest.raises(SmsRequiredError) as ei:
        runner.resume(1, "0000")
    assert str(ei.value) == "the bank rejected the code — check it and try again"
    assert RetryOtpConnector.closed == 0
    result = runner.resume(1, "4242")
    assert result.rows == []


def test_remote_error_messages_are_exact() -> None:
    responses: dict[bytes, str] = {
        b"not json": "sync service returned an invalid response",
        b"[1, 2]": "sync service returned an invalid response",
        b'{"status": "error"}': "sync failed",
    }
    for content, expected in responses.items():

        def handler(request: httpx.Request, content: bytes = content) -> httpx.Response:
            assert request.method == "POST"
            assert request.url.path == "/runs/1"
            return httpx.Response(200, content=content)

        client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://sync")
        r = RemoteRunner("http://sync", client=client)
        with pytest.raises(ConnectorError) as ei:
            r.start(SyncRequest(1, "fake", "fake", CREDS, None, None))
        assert str(ei.value) == expected


def test_remote_awaiting_sms_message() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/runs/1"
        return httpx.Response(
            200,
            json={
                "status": "awaiting_sms",
                "challenge": {
                    "kind": "code",
                    "prompt": "Enter the code sent by the bank.",
                    "codeLength": None,
                    "imageUrl": None,
                    "canResend": True,
                },
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://sync")
    r = RemoteRunner("http://sync", client=client)
    with pytest.raises(SmsRequiredError) as ei:
        r.start(SyncRequest(1, "fake", "fake", CREDS, None, None))
    assert ei.value.challenge == ConnectorChallenge(
        kind="code", prompt="Enter the code sent by the bank.", can_resend=True
    )


def test_remote_resume_transport_failure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/runs/1/sms"
        msg = "refused"
        raise httpx.ConnectError(msg)

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://sync")
    r = RemoteRunner("http://sync", client=client)
    with pytest.raises(ConnectorError, match="sync service unavailable"):
        r.resume(1, "0000")


@dataclass
class CapturedRequest:
    path: str = ""
    timeout: dict[str, float] | None = None


TIMEOUT_ADAPTER: TypeAdapter[dict[str, float]] = TypeAdapter(dict[str, float])


def test_remote_cancel_uses_short_timeout() -> None:
    captured = CapturedRequest()

    def handler(request: httpx.Request) -> httpx.Response:
        captured.path = request.url.path
        captured.timeout = TIMEOUT_ADAPTER.validate_python(request.extensions.get("timeout"))
        return httpx.Response(200, json={"cancelled": 5})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://sync")
    RemoteRunner("http://sync", client=client).cancel(5)
    assert captured.path == "/runs/5/cancel"
    assert captured.timeout == {"connect": 2.0, "read": 5.0, "write": 5.0, "pool": 5.0}


def test_remote_cancel_swallows_transport_failure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/runs/5/cancel"
        msg = "refused"
        raise httpx.ConnectError(msg)

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://sync")
    RemoteRunner("http://sync", client=client).cancel(5)


def test_get_runner_selects_by_env(monkeypatch: pytest.MonkeyPatch) -> None:
    get_runner.cache_clear()
    monkeypatch.delenv("MONORI_SYNC_URL", raising=False)
    assert isinstance(get_runner(), LocalRunner)

    get_runner.cache_clear()
    monkeypatch.setenv("MONORI_SYNC_URL", "http://sync:8010")
    assert isinstance(get_runner(), RemoteRunner)

    get_runner.cache_clear()


def test_checkpoint_survives_runner_boundary(
    runner: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    class CheckpointConnector(base.Connector):
        @override
        def sync(self, since: str | None = None) -> SyncResult:
            error = SmsRequiredError(ConnectorChallenge(kind="pin", prompt="Enter PIN"))
            error.checkpoint = {"cookies": ["test"]}
            raise error

        @override
        def resume_sync(self, code: str) -> SyncResult:
            error = PublicConnectorError(PUBLIC_ERROR)
            error.checkpoint = {"profile": "example"}
            raise error

    monkeypatch.setitem(base.REGISTRY, ("test", "test"), CheckpointConnector)
    with pytest.raises(SmsRequiredError) as pin:
        runner.start(SyncRequest(1, "test", "test", CREDS, None, None))
    assert pin.value.checkpoint == {"cookies": ["test"]}
    with pytest.raises(PublicConnectorError) as failed:
        runner.resume(1, "0000")
    assert failed.value.checkpoint == {"profile": "example"}


class WindowConnector(base.Connector):
    selection = "unselected"
    capabilities = SyncCapabilities(
        timezone=ZoneInfo("Europe/Moscow"), selection="range", history="unknown", resume="window"
    )
    seen: ClassVar[list[tuple[PullPlan, str]]] = []

    def pull(self, plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        assert window == plan.period
        self.seen.append((plan, "start"))
        if self.account_ref == "ready":
            return SyncBatch(window=window, rows=(), evidence="empty")
        if self.account_ref == "wrong":
            return SyncBatch(
                window=SyncPeriod(start=window.end, end=window.end), rows=(), evidence="empty"
            )
        error = SmsRequiredError(
            ConnectorChallenge(kind="account", prompt="Choose", accounts=["first", "second"])
        )
        error.checkpoint = {"profile": "private"}
        raise error

    def resume_pull(self, plan: PullPlan, code: str) -> SyncBatch:
        self.seen.append((plan, code))
        if code in {"first", "second"}:
            self.selection = code
        if code in {"first", "second", "incorrect"}:
            raise SmsRequiredError(ConnectorChallenge(kind="captcha", prompt="Captcha"))
        if code == "captcha":
            raise SmsRequiredError(ConnectorChallenge(kind="code", prompt="Code"))
        if code == "code":
            raise SmsRequiredError(ConnectorChallenge(kind="pin", prompt="PIN"))
        if code == "fail":
            msg = "private adapter failure"
            raise ConnectorError(msg)
        self.session = {"token": "updated"}
        row = base.SyncRow(plan.period.end.isoformat(), -100, self.selection, "", "", "")
        return SyncBatch(window=plan.period, rows=(row,), evidence="export")


@pytest.fixture
def scoped(monkeypatch: pytest.MonkeyPatch) -> SyncRequest:
    monkeypatch.setitem(base.REGISTRY, ("window", "fake"), WindowConnector)
    WindowConnector.seen = []
    plan = PullPlan.resolve(
        "last_7_days", datetime(2024, 2, 29, 21, 30, tzinfo=UTC), WindowConnector.capabilities
    )
    scope = Scope(user_id=1, account_id=2, attempt_id=uuid4(), plan=plan)
    return SyncRequest(7, "window", "fake", CREDS, None, None, "ask", scope)


def test_receipt_plan_rejects_other_selections_and_non_fns_connectors(scoped: SyncRequest) -> None:
    plan = PullPlan.resolve("last_month", datetime.now(UTC), FnsConnector.capabilities)
    with pytest.raises(ValueError, match="Cannot combine a receipt period"):
        replace(scoped, receipt_plan=plan)
    with pytest.raises(ValueError, match="Cannot combine a receipt period"):
        replace(scoped, scope=None, since="2024-01-01", receipt_plan=plan)
    with pytest.raises(ConnectorError, match="Invalid receipt period"):
        LocalRunner().start(SyncRequest(1, "fake", "fake", CREDS, None, None, receipt_plan=plan))


def test_scoped_challenges_freeze_plan_and_rotate_keys(runner: Runner, scoped: SyncRequest) -> None:
    with pytest.raises(PeriodChallengeError) as first:
        runner.start(scoped)
    assert first.value.checkpoint == {"profile": "private"}
    assert first.value.challenge.kind == "account"
    key = first.value.key
    with pytest.raises(NoPendingLoginError):
        runner.resume(7, "legacy")
    assert scoped.scope is not None
    assert first.value.challenge.accounts == ["first", "second"]
    seen = {key.challenge_id}
    for answer, kind in [
        ("second", "captcha"),
        ("incorrect", "captcha"),
        ("captcha", "code"),
        ("code", "pin"),
    ]:
        with pytest.raises(PeriodChallengeError) as retry:
            runner.resume(7, answer, key)
        assert retry.value.challenge.kind == kind
        assert retry.value.key.attempt_id == scoped.scope.attempt_id
        assert retry.value.key.challenge_id not in seen
        seen.add(retry.value.key.challenge_id)
        runner.discard_question(7, key)
        with pytest.raises(NoPendingLoginError):
            runner.resume(7, "stale", key)
        key = retry.value.key
    result = runner.resume(7, "pin", key)
    assert isinstance(result, PeriodResult)
    assert result.session == {"token": "updated"}
    assert result.batch.status == "complete"
    assert result.rows[0].date == "2024-03-01"
    assert result.rows[0].description == "second"
    assert WindowConnector.seen == [
        (scoped.scope.plan, value)
        for value in ("start", "second", "incorrect", "captcha", "code", "pin")
    ]
    with pytest.raises(NoPendingLoginError):
        runner.resume(7, "again", key)


def test_discard_only_matching_question(runner: Runner, scoped: SyncRequest) -> None:
    with pytest.raises(PeriodChallengeError) as first:
        runner.start(scoped)
    runner.discard_question(7, first.value.key)
    runner.discard_question(7, first.value.key)
    with pytest.raises(NoPendingLoginError):
        runner.resume(7, "account", first.value.key)


def test_new_attempt_rejects_old_answer_and_cancel(runner: Runner, scoped: SyncRequest) -> None:
    assert scoped.scope is not None
    with pytest.raises(PeriodChallengeError) as first:
        runner.start(scoped)
    second = replace(scoped.scope, attempt_id=uuid4(), account_id=3)
    with pytest.raises(PeriodChallengeError) as current:
        runner.start(replace(scoped, scope=second))
    with pytest.raises(NoPendingLoginError):
        runner.resume(7, "old", first.value.key)
    runner.cancel(7)
    with pytest.raises(NoPendingLoginError):
        runner.resume(7, "cancelled", current.value.key)
    assert [code for _, code in WindowConnector.seen] == ["start", "start"]


def test_scoped_direct_result_and_incompatible_sources(runner: Runner, scoped: SyncRequest) -> None:
    result = runner.start(replace(scoped, account_ref="ready"))
    assert isinstance(result, PeriodResult)
    assert result.batch.status == "empty"
    with pytest.raises(ConnectorError):
        runner.start(replace(scoped, bank="fake"))
    with pytest.raises(ConnectorError):
        runner.start(replace(scoped, account_ref="wrong"))
    with pytest.raises(ValueError, match="Cannot combine"):
        replace(scoped, since="2024-01-01")


def test_scoped_failure_drops_pending(runner: Runner, scoped: SyncRequest) -> None:
    with pytest.raises(PeriodChallengeError) as first:
        runner.start(scoped)
    with pytest.raises(ConnectorError):
        runner.resume(7, "fail", first.value.key)
    with pytest.raises(NoPendingLoginError):
        runner.resume(7, "retry", first.value.key)


def test_old_worker_never_receives_scoped_credentials(scoped: SyncRequest) -> None:
    def legacy(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/v2/capabilities"
        assert not request.content
        return httpx.Response(404)

    with (
        httpx.Client(base_url="http://sync", transport=httpx.MockTransport(legacy)) as client,
        pytest.raises(ConnectorError, match=r"^Period sync requires worker protocol v2$"),
    ):
        RemoteRunner("http://sync", client).start(scoped)


@pytest.mark.parametrize("bad_status", ["malformed", "legacy", "stale", "wrong-window"])
def test_period_worker_cannot_downgrade_reply(scoped: SyncRequest, bad_status: str) -> None:
    assert scoped.scope is not None
    identity = str(scoped.scope.attempt_id)

    def respond(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"protocol": 2})
        assert request.url.path == "/v2/runs/7"
        if bad_status == "malformed":
            return httpx.Response(200, content=b"private")
        if bad_status == "legacy":
            return httpx.Response(200, json={"status": "done", "attempt": identity})
        return httpx.Response(
            200,
            json={
                "status": "done",
                "attempt": str(uuid4()) if bad_status == "stale" else identity,
                "batch": {
                    "window": {"start": "2023-01-01", "end": "2023-01-02"},
                    "rows": [],
                    "evidence": "empty",
                },
            },
        )

    with (
        httpx.Client(base_url="http://sync", transport=httpx.MockTransport(respond)) as client,
        pytest.raises(ConnectorError, match=r"Invalid period|Unexpected sync") as error,
    ):
        RemoteRunner("http://sync", client).start(scoped)
    assert str(error.value) == (
        "Unexpected sync window" if bad_status == "wrong-window" else "Invalid period sync response"
    )


def test_cancel_during_typed_pull_discards_late_result(
    runner: Runner, scoped: SyncRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    def cancelled(_connector: WindowConnector, _plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        runner.cancel(7)
        return SyncBatch(window=window, rows=(), evidence="empty")

    monkeypatch.setattr(WindowConnector, "pull", cancelled)
    with pytest.raises(ConnectorError):
        runner.start(scoped)
    with pytest.raises(NoPendingLoginError):
        runner.resume(7, "late")


def test_private_worker_rejects_bad_scope_before_start(scoped: SyncRequest) -> None:
    body = {
        "bank": scoped.bank,
        "kind": scoped.kind,
        "credentials": CREDS,
        "scope": {"plan": "private"},
    }
    with TestClient(sync_service.app) as service:
        invalid = service.post("/v2/runs/7", json=body)
        assert invalid.status_code == 422
        assert "private" not in invalid.text
        assert service.post("/runs/7", json=body).status_code == 422
        assert service.post("/v2/runs/7", json={**body, "since": "legacy"}).status_code == 422
    assert not WindowConnector.seen


@pytest.mark.parametrize("limit", ["MAX_BATCH_ROWS", "MAX_BATCH_BYTES"])
def test_oversized_typed_result_never_claims_coverage(
    runner: Runner, scoped: SyncRequest, monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    monkeypatch.setattr(sync_protocol, limit, 0)
    with pytest.raises(PeriodChallengeError) as first:
        runner.start(scoped)
    result = runner.resume(7, "pin", first.value.key)
    assert isinstance(result, PeriodResult)
    assert result.rows == []
    assert result.batch.status == "partial"
    assert result.batch.verified is None


def test_scoped_capacity_and_expiry_release_worker(
    scoped: SyncRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [0.0]
    monkeypatch.setattr(sync_service, "monotonic", lambda: now[0])
    monkeypatch.setattr(sync_service, "PENDING_CAPACITY", 1)
    worker = remote_runner()
    with pytest.raises(PeriodChallengeError) as first:
        worker.start(scoped)
    with pytest.raises(ConnectorError, match="429"):
        worker.start(replace(scoped, connection_id=8))
    now[0] += sync_service.PENDING_TTL_SECONDS
    with pytest.raises(NoPendingLoginError):
        worker.resume(7, "expired", first.value.key)
    assert not sync_service.PENDING


def test_scoped_malformed_rows_fail_without_echo(
    runner: Runner, scoped: SyncRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    def invalid(_connector: WindowConnector, _plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        row = base.SyncRow("2000-01-01", -100, "private merchant", "", "", "")
        return SyncBatch(window=window, rows=(row,), evidence="export")

    monkeypatch.setattr(WindowConnector, "pull", invalid)
    with pytest.raises(ConnectorError) as error:
        runner.start(scoped)
    assert "private" not in str(error.value)
    if isinstance(runner, LocalRunner):
        assert str(error.value) == "Invalid sync batch"


def test_no_legacy_resume_fallback(
    runner: Runner, scoped: SyncRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    class StaticConnector(base.Connector):
        capabilities = WindowConnector.capabilities

        def pull(self, _plan: PullPlan, _window: SyncPeriod) -> SyncBatch:
            raise SmsRequiredError(ConnectorChallenge(kind="code", prompt="Code"))

    monkeypatch.setitem(base.REGISTRY, ("window", "fake"), StaticConnector)
    with pytest.raises(PeriodChallengeError) as first:
        runner.start(scoped)
    with pytest.raises(ConnectorError) as failure:
        runner.resume(7, "answer", first.value.key)
    if isinstance(runner, LocalRunner):
        assert str(failure.value) == "Unsupported sync challenge"


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"retry_after": -1},
        {"retry_after": 86401},
        {"retry_after": True},
        {"retry_after": "5"},
        {"retry_after": 0, "checkpoint": {}},
        {"retry_after": 30, "message": "unexpected"},
        {"status": "error", "retry_after": 30},
    ],
)
def test_invalid_temporary_reply(extra: JsonObject, scoped: SyncRequest) -> None:
    assert scoped.scope is not None
    attempt = scoped.scope.attempt_id
    reply = httpx.Response(200, json={"status": "temporary_read", "attempt": str(attempt), **extra})

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"protocol": 2}) if request.method == "GET" else reply

    with (
        httpx.Client(base_url="http://sync", transport=httpx.MockTransport(respond)) as client,
        pytest.raises(ConnectorError, match=r"^Invalid period sync response$"),
    ):
        RemoteRunner("http://sync", client).start(scoped)


@pytest.mark.parametrize("delay", [-1, 86401, True])
def test_invalid_provider_delay(delay: int) -> None:
    with pytest.raises(ValueError, match=r"^Invalid retry delay$"):
        base.TemporaryReadError(retry_after=delay)


def test_temporary_read_delay_includes_both_bounds() -> None:
    failure = base.TemporaryReadError()
    assert str(failure) == "Temporary read failure"
    assert failure.retry_after == 0
    assert base.TemporaryReadError(retry_after=86_400).retry_after == 86_400


def test_scoped_cleanup_times_out_without_broad_cancellation() -> None:
    paths = []

    def unavailable(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        assert request.extensions["timeout"] == {"connect": 2, "pool": 5, "read": 5, "write": 5}
        msg = "worker unavailable"
        raise httpx.ReadTimeout(msg)

    with httpx.Client(
        base_url="http://sync", timeout=60, transport=httpx.MockTransport(unavailable)
    ) as client:
        worker = RemoteRunner("http://sync", client)
        worker.close_stream(7, sync_protocol.StreamClose(stream_id=uuid4()))
        worker.discard_question(
            7, sync_protocol.AnswerKey(attempt_id=uuid4(), challenge_id=uuid4())
        )
    assert paths == ["/v3/runs/7/close", "/v2/runs/7/discard"]


@pytest.mark.parametrize("status", ["error", "public_error"])
@pytest.mark.parametrize("message", [None, "Please reconnect"])
def test_remote_failure_retains_visibility_and_checkpoint(
    status: str, message: str | None, scoped: SyncRequest
) -> None:
    assert scoped.scope is not None
    identity = str(scoped.scope.attempt_id)
    checkpoint = {"position": "saved"}

    def respond(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"protocol": 2})
        return httpx.Response(
            200,
            json={
                "status": status,
                "attempt": identity,
                "message": message,
                "checkpoint": checkpoint,
            },
        )

    with (
        httpx.Client(base_url="http://sync", transport=httpx.MockTransport(respond)) as client,
        pytest.raises(ConnectorError) as failure,
    ):
        RemoteRunner("http://sync", client).start(scoped)
    assert isinstance(failure.value, PublicConnectorError) == (status == "public_error")
    assert str(failure.value) == (message or "sync failed")
    assert failure.value.checkpoint == checkpoint


def test_remote_preview_refuses_nonlocal_workers_and_network_errors(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.delenv("MONORI_LOCAL_PREVIEW_KEY", raising=False)
    assert RemoteRunner("http://worker").preview(1) is None
    monkeypatch.setenv("MONORI_LOCAL_PREVIEW_KEY", "fixture")

    def fail(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "127.0.0.1"
        msg = "offline"
        raise httpx.ConnectError(msg)

    for url in ("http://worker", "http://127.0.0.1"):
        with httpx.Client(base_url=url, transport=httpx.MockTransport(fail)) as client:
            assert RemoteRunner(url, client=client).preview(1) is None
    assert "preview requires an http://127.0.0.1 worker" in caplog.text


def test_deployed_preview_rejects_replayed_or_invalid_images(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = Fernet.generate_key()
    monkeypatch.setenv("MONORI_BANK_PREVIEW_KEY", key.decode())
    cipher = Fernet(key)
    results = iter(
        [
            httpx.Response(409),
            httpx.Response(200, content=b"plaintext"),
            httpx.Response(200, content=cipher.encrypt(b"unrelated")),
        ]
    )
    with httpx.Client(
        base_url="http://worker", transport=httpx.MockTransport(lambda _: next(results))
    ) as client:
        runner = RemoteRunner("http://worker", client=client)
        for _ in range(3):
            assert runner.preview(1) is None
