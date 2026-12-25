# Copyright (c) 2026
"""
Standalone bank-sync service.

Runs connectors (Playwright, Chromium) in their own container so the API stays
slim and a browser crash cannot take the API down. Exposed only on the private
compose network — credentials and sessions arrive decrypted from the API, are
held in memory for the duration of a run, and are never written to disk here.

A login that parks on an OTP stays live in ``PENDING`` until the code arrives
on ``/runs/{cid}/sms``, the run is cancelled, or it is replaced by a new run.
"""

import contextlib
import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from time import monotonic

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import ConfigDict, Field
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.common import JsonObject
from monori.server.app.connectors import base as connectors
from monori.server.app.connectors.base import (
    ConnectorError,
    PublicConnectorError,
    SmsRequiredError,
    SyncResult,
)
from monori.server.app.connectors.periods import PullPlan, UnsupportedPeriodError
from monori.server.app.connectors.preview import PREVIEW_HEADERS, authorized_preview, preview_cipher
from monori.server.app.fns import Receipt
from monori.server.app.sync_protocol import (
    SCOPE,
    AnswerKey,
    BatchAck,
    PeriodAttempt,
    PeriodChallengeError,
    PeriodReply,
    StaleAckError,
    StreamClose,
)
from monori.server.app.sync_runner import RECEIPT_PLAN, browser_preview, start_connector


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Release every pending connector when FastAPI stops."""
    yield
    shutdown()


app = FastAPI(title="monori-sync", lifespan=lifespan)

log = logging.getLogger(__name__)

SMS_SENT = "A confirmation code was sent to your phone."
CODE_REJECTED = "The bank rejected the code — check it and try again."
SYNC_FAILED = "The bank sync could not be completed."

PENDING_TTL_SECONDS = 600
PENDING_CAPACITY = 8


@dataclass(frozen=True)
class RunToken:
    """Identify one run generation for a connection."""


@dataclass(frozen=True)
class PendingSession:
    """Own a connector until its SMS deadline."""

    token: RunToken
    connector: connectors.Connector
    expires_at: float


PENDING: dict[int, PendingSession] = {}
PENDING_LOCK = threading.RLock()


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class RunStatusResponse:
    """Represent RunStatusResponse."""

    status: str
    message: str | None = None
    challenge: connectors.ConnectorChallenge | None = None
    checkpoint: JsonObject | None = None


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class RunDoneResponse:
    """Represent RunDoneResponse."""

    status: str
    rows: list[connectors.SyncRow]
    session: JsonObject | None
    receipts: list[Receipt] | None = Field(default=None, exclude_if=lambda value: value is None)
    manual_receipts: bool = Field(default=False, exclude_if=lambda value: not value)


def _error(cid: int, error: Exception) -> RunStatusResponse:
    log.warning("sync run %s failed: %s", cid, type(error).__name__)
    checkpoint = error.checkpoint if isinstance(error, ConnectorError) else None
    if isinstance(error, PublicConnectorError):
        return RunStatusResponse(
            status=connectors.PUBLIC_ERROR_STATUS, message=str(error), checkpoint=checkpoint
        )
    return RunStatusResponse(status="error", message=SYNC_FAILED, checkpoint=checkpoint)


@pydantic_dataclass(config=ConfigDict(populate_by_name=True, extra="forbid"))
class RunBody:
    """Represent RunBody."""

    bank: str
    kind: str
    credentials: JsonObject
    session: JsonObject | None = None
    since: str | None = None
    receipt_plan: JsonObject | None = None
    account_ref: str | None = Field(default=None, alias="accountRef")


@pydantic_dataclass(config=ConfigDict(populate_by_name=True, extra="forbid"))
class SmsBody:
    """Represent SmsBody."""

    code: str


def _close_connector(connector: connectors.Connector) -> None:
    with contextlib.suppress(Exception):
        connector.close()


def _expire_pending() -> list[connectors.Connector]:
    now = monotonic()
    expired = []
    for cid, pending in list(PENDING.items()):
        if pending.expires_at <= now:
            del PENDING[cid]
            expired.append(pending.connector)
    return expired


def _reserve(
    cid: int,
    connector: connectors.Connector,
) -> tuple[RunToken, list[connectors.Connector]]:
    expired = _expire_pending()
    replaced = PENDING.pop(cid, None)
    if replaced is not None:
        expired.append(replaced.connector)
    if len(PENDING) >= PENDING_CAPACITY:
        raise HTTPException(429, "too many logins awaiting a code")
    token = RunToken()
    PENDING[cid] = PendingSession(token, connector, monotonic() + PENDING_TTL_SECONDS)
    return token, expired


def _park_if_owned(cid: int, token: RunToken, connector: connectors.Connector) -> bool:
    current = PENDING.get(cid)
    if current is None or current.token is not token:
        return False
    PENDING[cid] = PendingSession(token, connector, monotonic() + PENDING_TTL_SECONDS)
    return True


def _release_if_owned(cid: int, token: RunToken) -> bool:
    with PENDING_LOCK:
        current = PENDING.get(cid)
        if current is None or current.token is not token:
            return False
        PENDING.pop(cid)
        return True


def close_all_pending() -> None:
    """Close and forget every connector waiting for SMS."""
    with PENDING_LOCK:
        pending = list(PENDING.values())
        PENDING.clear()
    for session in pending:
        _close_connector(session.connector)


def shutdown() -> None:
    """Release pending browser sessions during application shutdown."""
    close_all_pending()


def _done(result: SyncResult) -> RunDoneResponse:
    return RunDoneResponse(
        status="done",
        rows=result.rows,
        session=result.session,
        receipts=result.receipts,
        manual_receipts=result.manual_receipts,
    )


@app.get("/health")
def health() -> dict[str, bool]:
    """Handle health."""
    return {"ok": True}


def _receipt_plan(payload: JsonObject | None) -> PullPlan | None:
    if payload is None:
        return None
    try:
        return RECEIPT_PLAN.validate_json(connectors.JSON_OBJECT_ADAPTER.dump_json(payload))
    except (ValueError, UnsupportedPeriodError):
        raise HTTPException(422, "invalid receipt plan") from None


@app.post("/runs/{cid}")
def start_run(cid: int, body: RunBody) -> RunDoneResponse | RunStatusResponse:
    """Handle start run."""
    try:
        cls = connectors.get_connector_class(body.bank, body.kind)
    except ConnectorError as e:
        return _error(cid, e)
    plan = _receipt_plan(body.receipt_plan)
    connector = cls(body.credentials, body.session, account_ref=body.account_ref)
    try:
        with PENDING_LOCK:
            token, stale = _reserve(cid, connector)
    except HTTPException:
        _close_connector(connector)
        raise
    for old in stale:
        _close_connector(old)
    try:
        result = _done(start_connector(connector, body.since, plan))
    except SmsRequiredError as error:
        with PENDING_LOCK:
            parked = _park_if_owned(cid, token, connector)
        if parked:
            return RunStatusResponse(
                status="awaiting_sms",
                message=SMS_SENT,
                challenge=error.challenge,
                checkpoint=error.checkpoint,
            )
        raise HTTPException(409, "login was cancelled or superseded") from None
    except ConnectorError as e:
        if not _release_if_owned(cid, token):
            raise HTTPException(409, "login was cancelled or superseded") from None
        _close_connector(connector)
        return _error(cid, e)
    if not _release_if_owned(cid, token):
        raise HTTPException(409, "login was cancelled or superseded")
    _close_connector(connector)
    return result


@app.post("/runs/{cid}/preview", include_in_schema=False)
def preview_run(cid: int, request: Request) -> Response:
    """
    Return a single transient image to the authorized API.
    """
    supplied = request.headers.get("X-Monori-Preview", "")
    if not authorized_preview(cid, supplied):
        raise HTTPException(404)
    with PENDING_LOCK:
        pending = PENDING.get(cid)
        if not pending or pending.expires_at <= monotonic():
            raise HTTPException(409)
    image = browser_preview(pending.connector)
    with PENDING_LOCK:
        if not image or PENDING.get(cid) is not pending or pending.expires_at <= monotonic():
            raise HTTPException(409)
    cipher = preview_cipher()
    if cipher:
        return Response(
            cipher.encrypt(supplied.encode() + image),
            media_type="application/octet-stream",
            headers=PREVIEW_HEADERS,
        )
    return Response(image, media_type="image/png", headers=PREVIEW_HEADERS)


@app.post("/runs/{cid}/sms")
def submit_sms(cid: int, body: SmsBody) -> RunDoneResponse | RunStatusResponse:
    """Handle submit sms."""
    with PENDING_LOCK:
        expired = _expire_pending()
        pending = PENDING.get(cid)
    for old in expired:
        _close_connector(old)
    if pending is None or isinstance(pending.connector, PeriodAttempt):
        raise HTTPException(409, "no login awaiting a code")
    token = pending.token
    connector = pending.connector
    try:
        result = _done(connector.resume_sync(body.code))
    except SmsRequiredError as error:
        with PENDING_LOCK:
            parked = _park_if_owned(cid, token, connector)
        if parked:
            return RunStatusResponse(
                status="awaiting_sms",
                message=CODE_REJECTED,
                challenge=error.challenge,
                checkpoint=error.checkpoint,
            )
        raise HTTPException(409, "login was cancelled or superseded") from None
    except ConnectorError as e:
        if not _release_if_owned(cid, token):
            raise HTTPException(409, "login was cancelled or superseded") from None
        _close_connector(connector)
        return _error(cid, e)
    if not _release_if_owned(cid, token):
        raise HTTPException(409, "login was cancelled or superseded")
    _close_connector(connector)
    return result


@app.post("/runs/{cid}/cancel")
def cancel_run(cid: int) -> dict[str, int]:
    """Handle cancel run."""
    with PENDING_LOCK:
        expired = _expire_pending()
        pending = PENDING.pop(cid, None)
    for connector in expired:
        _close_connector(connector)
    if pending is not None:
        _close_connector(pending.connector)
    return {"cancelled": cid}


@pydantic_dataclass(config=ConfigDict(extra="forbid"), kw_only=True)
class PeriodBody(RunBody):
    """The nested JSON preserves strict calendar and timezone validation."""

    scope: JsonObject


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class PeriodAnswer:
    """No plan overrides are accepted while a challenge is parked."""

    code: str
    key: AnswerKey


@app.get("/v2/capabilities")
def capabilities() -> dict[str, int]:
    """Advertise support separately from legacy health probes."""
    return {"protocol": 2}


def _advance_period(
    cid: int, token: RunToken, attempt: PeriodAttempt, code: str | None
) -> PeriodReply:
    identity = attempt.scope.attempt_id
    parked = False
    try:
        result = attempt.advance(code)
        if attempt.scope.stream_id is not None:
            with PENDING_LOCK:
                parked = _park_if_owned(cid, token, attempt)
                if parked:
                    attempt.pending = result
            return PeriodReply(
                identity,
                "batch",
                stream_id=attempt.scope.stream_id,
                batch=result.batch,
                session=result.session,
            )
        return PeriodReply(identity, "done", batch=result.batch, session=result.session)
    except PeriodChallengeError as error:
        with PENDING_LOCK:
            parked = _park_if_owned(cid, token, attempt)
        return PeriodReply(
            identity,
            "awaiting_sms",
            challenge=error.challenge,
            checkpoint=error.checkpoint,
            key=error.key,
        )
    except ConnectorError as error:
        if (
            isinstance(error, connectors.TemporaryReadError)
            and error.checkpoint is None
            and code is None
            and attempt.scope.stream_id is None
        ):
            return PeriodReply(identity, "temporary_read", retry_after=error.retry_after)
        status = _error(cid, error)
        return PeriodReply(
            identity, status.status, message=status.message, checkpoint=status.checkpoint
        )
    finally:
        if not parked:
            if not _release_if_owned(cid, token):
                raise HTTPException(409, "login was cancelled or superseded")
            _close_connector(attempt)


@app.post("/v2/runs/{cid}")
def start_period(cid: int, body: PeriodBody) -> PeriodReply:
    """Reserve one typed run using the legacy worker's capacity and ownership lock."""
    if body.since is not None or body.receipt_plan is not None:
        raise HTTPException(422, "ambiguous period")
    try:
        scope = SCOPE.validate_json(connectors.JSON_OBJECT_ADAPTER.dump_json(body.scope))
    except (ValueError, UnsupportedPeriodError):
        raise HTTPException(422, "invalid sync plan") from None
    try:
        cls = connectors.get_connector_class(body.bank, body.kind)
        attempt = PeriodAttempt(
            cls(body.credentials, body.session, account_ref=body.account_ref), scope
        )
    except ConnectorError as error:
        status = _error(cid, error)
        return PeriodReply(scope.attempt_id, status.status, message=status.message)
    try:
        with PENDING_LOCK:
            token, stale = _reserve(cid, attempt)
    except HTTPException:
        _close_connector(attempt)
        raise
    for old in stale:
        _close_connector(old)
    return _advance_period(cid, token, attempt, None)


@app.post("/v2/runs/{cid}/sms")
def answer_period(cid: int, body: PeriodAnswer) -> PeriodReply:
    """Consume exactly the challenge for this attempt before forwarding a code."""
    with PENDING_LOCK:
        expired = _expire_pending()
        pending = PENDING.get(cid)
        if (
            pending is not None
            and isinstance(pending.connector, PeriodAttempt)
            and pending.connector.key == body.key
        ):
            attempt = pending.connector
            attempt.key = None
        else:
            attempt = None
    for old in expired:
        _close_connector(old)
    if pending is None or attempt is None:
        raise HTTPException(409, "no matching challenge")
    return _advance_period(cid, pending.token, attempt, body.code)


@app.post("/v2/runs/{cid}/discard")
def discard_question(cid: int, key: AnswerKey) -> dict[str, bool]:
    """Discard an obsolete parked question without cancelling a newer owner."""
    with PENDING_LOCK:
        pending = PENDING.get(cid)
        if (
            pending is None
            or not isinstance(pending.connector, PeriodAttempt)
            or pending.connector.key != key
        ):
            return {"discarded": False}
        del PENDING[cid]
    _close_connector(pending.connector)
    return {"discarded": True}


@app.get("/v3/capabilities")
def stream_capabilities() -> dict[str, int]:
    """Require explicit support before sending a stream to the typed start route."""
    return {"protocol": 3}


@app.post("/v3/runs/{cid}/next")
def next_batch(cid: int, ack: BatchAck) -> PeriodReply:
    """Advance outside the lock only after atomically claiming the previous batch."""
    with PENDING_LOCK:
        expired = _expire_pending()
        pending = PENDING.get(cid)
    for old in expired:
        _close_connector(old)
    with PENDING_LOCK:
        if (
            pending is None
            or PENDING.get(cid) is not pending
            or not isinstance(pending.connector, PeriodAttempt)
        ):
            raise HTTPException(409, "no matching stream")
        attempt = pending.connector
        try:
            replay = attempt.accept(ack)
        except StaleAckError:
            raise HTTPException(409, "no matching batch") from None
        if replay is not None:
            return PeriodReply(
                attempt.scope.attempt_id,
                "batch",
                stream_id=attempt.scope.stream_id,
                batch=replay.batch,
                session=replay.session,
            )
    return _advance_period(cid, pending.token, attempt, None)


@app.post("/v3/runs/{cid}/close")
def close_stream(cid: int, close: StreamClose) -> dict[str, bool]:
    """Release only the matching generation after a final receipt or an abort."""
    with PENDING_LOCK:
        pending = PENDING.get(cid)
        if (
            pending is None
            or not isinstance(pending.connector, PeriodAttempt)
            or not pending.connector.matches(close)
        ):
            return {"closed": False}
        del PENDING[cid]
    _close_connector(pending.connector)
    return {"closed": True}
