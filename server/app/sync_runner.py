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
import os
import threading
from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
from time import monotonic

from monori.server.app.connectors import base as connectors
from monori.server.app.connectors.base import (
    ConnectorError,
    SmsRequiredError,
    SyncResult,
)
from monori.server.app.connectors.periods import PullPlan
from monori.server.app.connectors.playwright import PlaywrightConnector
from monori.server.app.connectors.preview import (
    preview_key,
)
from monori.server.app.remote_runner import RemoteRunner
from monori.server.app.sync_protocol import (
    RECEIPT_PLAN,
    AnswerKey,
    BatchAck,
    NoPendingLoginError,
    PeriodAttempt,
    Scope,
    StaleAckError,
    StreamClose,
)
from monori.server.app.sync_request import SyncRequest, start_connector

__all__ = [
    "RECEIPT_PLAN",
    "LocalRunner",
    "NoPendingLoginError",
    "RemoteRunner",
    "SyncRequest",
    "browser_preview",
    "get_runner",
]


@dataclass(slots=True)
class _LocalRun:
    connector: connectors.Connector
    parked: bool = False
    deadline: float | None = None

    def close(self) -> None:
        """Do not mask the run outcome with browser cleanup failures."""
        with contextlib.suppress(Exception):
            self.connector.close()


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

    def _complete(self, cid: int, run: _LocalRun, *, streaming: bool, parked: bool) -> None:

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
            self._complete(cid, run, streaming=streaming, parked=parked)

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


@lru_cache(maxsize=1)
def get_runner() -> LocalRunner | RemoteRunner:
    """Handle get runner."""
    url = (os.environ.get("MONORI_SYNC_URL") or "").strip()
    return RemoteRunner(url) if url else LocalRunner()
