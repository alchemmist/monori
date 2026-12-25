# Copyright (c) 2026
"""
Where bank syncs actually run.

The connections router talks to a :class:`SyncRunner` instead of driving
connectors directly. Two implementations exist: :class:`LocalRunner` executes
the connector in-process (dev, tests, single-container setups) and
:class:`RemoteRunner` forwards the run to the standalone sync service over the
private network (production). ``MONORI_SYNC_URL`` selects the remote one.

Both raise the same exceptions the connectors do — ``SmsRequiredError`` when a login
parks on an OTP, ``ConnectorError`` on failure — plus :class:`NoPendingLoginError`
when an OTP code arrives with no login waiting for it.
"""

import contextlib
import logging
import os
import threading
from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
from time import monotonic
from uuid import UUID

import httpx
from cryptography.fernet import Fernet, InvalidToken
from pydantic import TypeAdapter, ValidationError

from monori.common import JsonObject
from monori.server.app.connectors import base as connectors
from monori.server.app.connectors.base import (
    CONNECTOR_CHALLENGE_ADAPTER,
    JSON_OBJECT_ADAPTER,
    PUBLIC_ERROR_STATUS,
    SYNC_RESULT_ADAPTER,
    ConnectorError,
    PublicConnectorError,
    SmsRequiredError,
    SyncResult,
)
from monori.server.app.connectors.fns import FnsConnector
from monori.server.app.connectors.periods import PullPlan
from monori.server.app.connectors.playwright import PlaywrightConnector
from monori.server.app.connectors.preview import (
    MAX_PREVIEW_BYTES,
    PREVIEW_TIMEOUT,
    preview_cipher,
    preview_key,
)
from monori.server.app.sync_protocol import (
    ACK,
    ANSWER,
    CLOSE,
    REPLY,
    SCOPE,
    AnswerKey,
    BatchAck,
    PeriodAttempt,
    PeriodChallengeError,
    PeriodResult,
    Scope,
    StaleAckError,
    StreamClose,
)

HTTP_CONFLICT = 409
RECEIPT_PLAN = TypeAdapter(PullPlan)


class NoPendingLoginError(Exception):
    """The login or batch is no longer parked for this connection."""


@dataclass(frozen=True, slots=True)
class SyncRequest:
    """Represent one account pull requested from a sync runner."""

    connection_id: int
    bank: str
    kind: str
    credentials: JsonObject
    session: JsonObject | None
    since: str | None
    account_ref: str | None = None
    scope: Scope | None = None
    receipt_plan: PullPlan | None = None

    def __post_init__(self) -> None:
        """Keep legacy and typed selection mutually exclusive."""
        if self.receipt_plan is not None and (self.since is not None or self.scope is not None):
            msg = "Cannot combine a receipt period with another selection"
            raise ValueError(msg)
        if self.scope is not None and self.since is not None:
            msg = "Cannot combine since and a period"
            raise ValueError(msg)


@dataclass(slots=True)
class _LocalRun:
    connector: connectors.Connector
    parked: bool = False
    deadline: float | None = None

    def close(self) -> None:
        """Do not mask the run outcome with browser cleanup failures."""
        with contextlib.suppress(Exception):
            self.connector.close()


def start_connector(
    connector: connectors.Connector, since: str | None, receipt_plan: PullPlan | None
) -> SyncResult:
    """Receipt periods use the account-independent login and result flow."""
    if receipt_plan is None:
        return connector.sync(since)
    if since is not None or not isinstance(connector, FnsConnector):
        msg = "Invalid receipt period"
        raise ConnectorError(msg)
    return connector.sync_receipts(receipt_plan)


def browser_preview(connector: connectors.Connector) -> bytes | None:
    """
    Unwrap the currently registered connector without starting a browser.
    """
    if isinstance(connector, PeriodAttempt):
        connector = connector.adapter
    if not isinstance(connector, PlaywrightConnector) or connector.preview is None:
        return None
    if connector.cancelled.is_set():
        return None
    return connector.preview.request()


class LocalRunner:
    """Use instance identity to reject late results from replaced runs."""

    def __init__(self) -> None:
        """Protect ownership transitions, not browser execution."""
        self._lock = threading.Lock()
        self._pending: dict[int, _LocalRun] = {}

    def preview(self, cid: int) -> bytes | None:
        """
        Read a transient preview for the active connector only.
        """
        with self._lock:
            run = self._pending.get(cid)
        if not run or not preview_key():
            return None
        data = browser_preview(run.connector)
        with self._lock:
            return data if self._pending.get(cid) is run else None

    def _expire_streams(self) -> None:
        now = monotonic()
        with self._lock:
            expired = [
                self._pending.pop(cid)
                for cid, run in list(self._pending.items())
                if run.parked and run.deadline is not None and run.deadline <= now
            ]
        for old in expired:
            old.close()

    def start(self, request: SyncRequest) -> SyncResult:
        """Register a new owner before opening a browser."""
        self._expire_streams()
        cls = connectors.get_connector_class(request.bank, request.kind)
        connector = cls(request.credentials, request.session, account_ref=request.account_ref)
        if request.scope is not None:
            connector = PeriodAttempt(connector, request.scope)
        run = _LocalRun(connector)
        with self._lock:
            old = self._pending.get(request.connection_id)
            self._pending[request.connection_id] = run
        if old is not None:
            old.close()
        return self._advance(
            request.connection_id, run, since=request.since, receipt_plan=request.receipt_plan
        )

    def resume(self, cid: int, code: str, key: AnswerKey | None = None) -> SyncResult:
        """Claim the parked challenge exactly once."""
        self._expire_streams()
        with self._lock:
            run = self._pending.get(cid)
            if run is None or not run.parked:
                raise NoPendingLoginError
            expected = run.connector.key if isinstance(run.connector, PeriodAttempt) else None
            if key != expected or (isinstance(run.connector, PeriodAttempt) and key is None):
                raise NoPendingLoginError
            if isinstance(run.connector, PeriodAttempt):
                run.connector.key = None
            run.parked = False
        return self._advance(cid, run, code=code)

    def next_batch(self, cid: int, ack: BatchAck, expected: Scope) -> SyncResult:
        """Atomically consume the prior receipt or replay its bounded successor."""
        self._expire_streams()
        with self._lock:
            run = self._pending.get(cid)
            if run is None or not run.parked or not isinstance(run.connector, PeriodAttempt):
                raise NoPendingLoginError
            try:
                replay = run.connector.accept(ack, expected)
            except StaleAckError:
                raise NoPendingLoginError from None
            if replay is None:
                run.parked = False
        return deepcopy(replay) if replay is not None else self._advance(cid, run)

    def close_stream(self, cid: int, close: StreamClose) -> None:
        """Release only the acknowledged or abandoned generation."""
        with self._lock:
            run = self._pending.get(cid)
            if (
                run is None
                or not isinstance(run.connector, PeriodAttempt)
                or not run.connector.matches(close)
            ):
                return
            del self._pending[cid]
        run.close()

    def _advance(
        self,
        cid: int,
        run: _LocalRun,
        *,
        since: str | None = None,
        code: str | None = None,
        receipt_plan: PullPlan | None = None,
    ) -> SyncResult:
        parked = False
        streaming = (
            isinstance(run.connector, PeriodAttempt) and run.connector.scope.stream_id is not None
        )
        try:
            if isinstance(run.connector, PeriodAttempt):
                result = run.connector.advance(code)
                if streaming:
                    run.connector.pending = deepcopy(result)
                    parked = True
                return result
            if code is None:
                return start_connector(run.connector, since, receipt_plan)
            return run.connector.resume_sync(code)
        except SmsRequiredError:
            parked = True
            raise
        finally:
            with self._lock:
                if self._pending.get(cid) is not run:
                    if streaming:
                        raise NoPendingLoginError
                    msg = "Sync attempt superseded"
                    raise ConnectorError(msg)
                if parked:
                    run.parked = True
                    if streaming:
                        run.deadline = monotonic() + 600
                else:
                    del self._pending[cid]
            if not parked:
                run.close()

    def discard_question(self, cid: int, key: AnswerKey) -> None:
        """Close only this parked question, never a successor on the same connection."""
        with self._lock:
            run = self._pending.get(cid)
            if (
                run is None
                or not run.parked
                or not isinstance(run.connector, PeriodAttempt)
                or run.connector.key != key
            ):
                return
            del self._pending[cid]
        run.close()

    def cancel(self, cid: int) -> None:
        """Invalidate the owner before closing a pending browser."""
        with self._lock:
            old = self._pending.pop(cid, None)
        if old is not None:
            old.close()


def _decrypt_preview(response: httpx.Response, cipher: Fernet, ticket: str) -> bytes | None:
    """
    Reject expired or substituted snapshots, including those from earlier requests.
    """
    if response.status_code != httpx.codes.OK:
        return None
    try:
        payload = cipher.decrypt(response.content, ttl=15)
    except InvalidToken:
        return None
    data = payload[len(ticket) :]
    return data if payload.startswith(ticket.encode()) and len(data) <= MAX_PREVIEW_BYTES else None


class RemoteRunner:
    """Represent RemoteRunner."""

    def __init__(self, base_url: str, client: httpx.Client | None = None) -> None:
        """Initialize the instance."""
        self._client = client or httpx.Client(
            base_url=base_url,
            trust_env=False,
            timeout=httpx.Timeout(600, connect=10),
        )

    def preview(self, cid: int) -> bytes | None:
        """
        Read a transient preview for the active connector only.
        """
        key = preview_key()
        base = self._client.base_url
        if not key:
            return None
        cipher = preview_cipher()
        if cipher:
            key = cipher.encrypt(f"preview:{cid}".encode()).decode()
        elif base.host != "127.0.0.1" or base.scheme != "http":
            logging.getLogger(__name__).warning(
                "Browser preview requires an http://127.0.0.1 worker"
            )
            return None
        try:
            response = self._client.post(
                f"/runs/{cid}/preview",
                headers={"X-Monori-Preview": key},
                timeout=PREVIEW_TIMEOUT + 2,
            )
        except httpx.HTTPError:
            return None
        if cipher:
            return _decrypt_preview(response, cipher, key)
        if (
            response.status_code != httpx.codes.OK
            or response.headers.get("content-type", "").partition(";")[0].strip().lower()
            != "image/png"
            or len(response.content) > MAX_PREVIEW_BYTES
        ):
            return None
        return response.content

    @staticmethod
    def _unpack(response: httpx.Response) -> SyncResult:
        try:
            payload = response.json()
        except ValueError as e:
            msg = "sync service returned an invalid response"
            raise ConnectorError(msg) from e
        if not isinstance(payload, dict):
            msg = "sync service returned an invalid response"
            raise ConnectorError(msg)
        status = payload.get("status")
        if status == "done":
            return SYNC_RESULT_ADAPTER.validate_python(
                {
                    "rows": payload.get("rows") or [],
                    "session": payload.get("session"),
                    "receipts": payload.get("receipts"),
                    "manual_receipts": payload.get("manual_receipts", False),
                },
            )
        error: ConnectorError | SmsRequiredError
        if status == "awaiting_sms":
            try:
                challenge = CONNECTOR_CHALLENGE_ADAPTER.validate_python(payload.get("challenge"))
            except ValidationError:
                msg = "sync service returned an invalid challenge"
                raise ConnectorError(msg) from None
            error = SmsRequiredError(challenge)
        elif status == PUBLIC_ERROR_STATUS:
            error = PublicConnectorError(payload.get("message") or "sync failed")
        else:
            error = ConnectorError(payload.get("message") or "sync failed")
        if payload.get("checkpoint") is not None:
            error.checkpoint = JSON_OBJECT_ADAPTER.validate_python(payload["checkpoint"])
        raise error

    @staticmethod
    def _period_reply(
        response: httpx.Response, attempt: UUID, stream_id: UUID | None = None
    ) -> PeriodResult:
        msg = "Invalid period sync response"
        try:
            reply = REPLY.validate_json(response.content)
        except ValidationError:
            raise ConnectorError(msg) from None
        if reply.attempt != attempt:
            raise ConnectorError(msg)
        if reply.retry_after is not None:
            if (
                stream_id is not None
                or reply.status != "temporary_read"
                or any(
                    value is not None
                    for value in (
                        reply.stream_id,
                        reply.key,
                        reply.batch,
                        reply.session,
                        reply.challenge,
                        reply.checkpoint,
                        reply.message,
                    )
                )
            ):
                raise ConnectorError(msg)
            raise connectors.TemporaryReadError(retry_after=reply.retry_after)
        if (
            reply.status == ("done" if stream_id is None else "batch")
            and reply.batch is not None
            and reply.stream_id == stream_id
        ):
            return PeriodResult(reply.batch, reply.session)
        if (
            reply.status == "awaiting_sms"
            and reply.challenge
            and reply.key
            and reply.key.attempt_id == attempt
            and reply.key.stream_id == stream_id
        ):
            challenge = PeriodChallengeError(SmsRequiredError(reply.challenge), reply.key)
            challenge.checkpoint = reply.checkpoint
            raise challenge
        if reply.status not in (PUBLIC_ERROR_STATUS, "error"):
            raise ConnectorError(msg)
        error = PublicConnectorError if reply.status == PUBLIC_ERROR_STATUS else ConnectorError
        failure = error(reply.message or "sync failed")
        failure.checkpoint = reply.checkpoint
        raise failure

    def start(self, request: SyncRequest) -> SyncResult:
        """Never send a scoped request to a legacy route, even on mixed deployments."""
        body: JsonObject = {
            "bank": request.bank,
            "kind": request.kind,
            "credentials": request.credentials,
            "session": request.session,
            "since": request.since,
            "accountRef": request.account_ref,
        }
        if request.receipt_plan is not None:
            body["receipt_plan"] = JSON_OBJECT_ADAPTER.validate_json(
                RECEIPT_PLAN.dump_json(request.receipt_plan)
            )
        path = f"/runs/{request.connection_id}"
        try:
            if request.scope is not None:
                if request.scope.stream_id is not None:
                    stream = self._client.get("/v3/capabilities")
                    if stream.status_code != httpx.codes.OK or stream.json() != {"protocol": 3}:
                        msg = "Streaming requires worker protocol v3"
                        raise ConnectorError(msg)
                version = self._client.get("/v2/capabilities")
                if version.status_code != httpx.codes.OK or version.json() != {"protocol": 2}:
                    msg = "Period sync requires worker protocol v2"
                    raise ConnectorError(msg)
                path = "/v2" + path
                body["scope"] = JSON_OBJECT_ADAPTER.validate_json(SCOPE.dump_json(request.scope))
            r = self._client.post(path, json=body)
            r.raise_for_status()
        except (httpx.HTTPError, ValueError) as e:
            msg = f"sync service unavailable: {e}"
            raise ConnectorError(msg) from e
        if request.scope is None:
            return self._unpack(r)
        result = self._period_reply(r, request.scope.attempt_id, request.scope.stream_id)
        if result.batch.window != request.scope.plan.period:
            msg = "Unexpected sync window"
            raise ConnectorError(msg)
        return result

    def resume(self, cid: int, code: str, key: AnswerKey | None = None) -> SyncResult:
        """Route scoped answers only to a worker that checks their identity."""
        path = f"/runs/{cid}/sms"
        body: JsonObject = {"code": code}
        if key is not None:
            path = "/v2" + path
            body["key"] = JSON_OBJECT_ADAPTER.validate_json(ANSWER.dump_json(key))
        try:
            r = self._client.post(path, json=body)
            if r.status_code == HTTP_CONFLICT:
                raise NoPendingLoginError
            r.raise_for_status()
        except httpx.HTTPError as e:
            msg = f"sync service unavailable: {e}"
            raise ConnectorError(msg) from e
        return (
            self._unpack(r) if key is None else self._period_reply(r, key.attempt_id, key.stream_id)
        )

    def next_batch(self, cid: int, ack: BatchAck, expected: Scope) -> PeriodResult:
        """Send no dates, account overrides, cookies or credentials on continuation."""
        try:
            response = self._client.post(
                f"/v3/runs/{cid}/next", json=JSON_OBJECT_ADAPTER.validate_json(ACK.dump_json(ack))
            )
            if response.status_code == HTTP_CONFLICT:
                raise NoPendingLoginError
            response.raise_for_status()
        except httpx.HTTPError as error:
            msg = "Stream continuation unavailable"
            raise ConnectorError(msg) from error
        result = self._period_reply(response, expected.attempt_id, expected.stream_id)
        if result.batch.window != expected.plan.period:
            msg = "Unexpected sync window"
            raise ConnectorError(msg)
        return result

    def close_stream(self, cid: int, close: StreamClose) -> None:
        """Best-effort cleanup cannot invalidate a committed delivery."""
        with contextlib.suppress(httpx.HTTPError):
            self._client.post(
                f"/v3/runs/{cid}/close",
                json=JSON_OBJECT_ADAPTER.validate_json(CLOSE.dump_json(close)),
                timeout=httpx.Timeout(5, connect=2),
            )

    def discard_question(self, cid: int, key: AnswerKey) -> None:
        """Never fall back to connection-wide cancellation on older workers."""
        with contextlib.suppress(httpx.HTTPError):
            self._client.post(
                f"/v2/runs/{cid}/discard",
                json=JSON_OBJECT_ADAPTER.validate_json(ANSWER.dump_json(key)),
                timeout=httpx.Timeout(5, connect=2),
            )

    def cancel(self, cid: int) -> None:
        """Handle cancel."""
        with contextlib.suppress(httpx.HTTPError):
            self._client.post(f"/runs/{cid}/cancel", timeout=httpx.Timeout(5, connect=2))


@lru_cache(maxsize=1)
def get_runner() -> LocalRunner | RemoteRunner:
    """Handle get runner."""
    url = (os.environ.get("MONORI_SYNC_URL") or "").strip()
    return RemoteRunner(url) if url else LocalRunner()
