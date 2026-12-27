# Copyright (c) 2026
"""Drive the fenced manual sync loop and background delivery lifecycle."""

import logging
import os
import threading
from contextlib import closing

from fastapi import HTTPException, Response

from monori.common import JsonObject
from monori.server.app import db as dbmod
from monori.server.app import live, sync_lease, sync_schedule
from monori.server.app.connectors import base as connectors
from monori.server.app.connectors.base import (
    ConnectorError,
    SyncResult,
)
from monori.server.app.deps import conn
from monori.server.app.domain_types import ConnectionStatus
from monori.server.app.routers import manual_sync, sync_progress
from monori.server.app.routers import sync_receipts as receipts
from monori.server.app.routers import sync_runtime as runtime
from monori.server.app.routers.connection_context import ConnectionRow, LinkedAccount, SyncContext
from monori.server.app.routers.connection_delivery import (
    _aggregate,
    _fail,
)
from monori.server.app.routers.connection_fns import _creds
from monori.server.app.routers.connections_models import (
    ManualQuestion,
    ManualResponse,
    SmsBody,
)
from monori.server.app.routers.sync_claims import (
    _claim_manual,
)
from monori.server.app.sync_protocol import (
    PeriodChallengeError,
    Scope,
    StreamClose,
)
from monori.server.app.sync_request import SyncRequest
from monori.server.app.sync_runner import NoPendingLoginError

log = logging.getLogger("monori.server.app.routers.connections")
SMS_SENT = "A confirmation code was sent to your phone."


def _manual_pull(
    context: SyncContext,
    account: LinkedAccount,
    run: runtime.ManualRun,
    choice: manual_sync.ManualBody | SmsBody,
    scope: Scope,
) -> SyncResult:
    row = context.row
    run.require_enabled()
    run.live_stream = scope.stream_id
    if isinstance(choice, SmsBody) and run.key is not None:
        key = run.key
        run.key = None
        return runtime.get_runner().resume(row.id, choice.code, key)
    if run.ack is not None:
        ack = run.ack
        run.ack = None
        return runtime.get_runner().next_batch(row.id, ack, scope)
    return runtime.get_runner().start(
        SyncRequest(
            row.id,
            row.bank,
            row.kind,
            context.credentials,
            context.session,
            None,
            account.bank_ref,
            scope,
        )
    )


def _park_question(
    context: SyncContext,
    run: runtime.ManualRun,
    account: LinkedAccount,
    error: PeriodChallengeError,
) -> ManualQuestion:
    c, cid = context.connection, context.row.id
    with runtime.manual_lock:
        dbmod.begin_write(c)
        try:
            runtime.check_current(context, run)
            c.execute(
                "UPDATE bank_connections SET status='awaiting_sms',"
                " pending_account_id=?, updated_at=? WHERE id=?",
                (account.id, runtime.now(), cid),
            )
            runtime.stage_checkpoint(c, context.row, error)
            sync_lease.renew(c, cid, run.token)
            sync_progress.stage(c, run.token, "awaiting_user")
            run_id = _accepted(context, run).run_id
            c.commit()
        except HTTPException:
            c.rollback()
            runtime.get_runner().discard_question(cid, error.key)
            raise
        run.key = error.key
        run.deadline = runtime.monotonic() + sync_lease.TTL
        run.question = ManualQuestion(
            status=ConnectionStatus.AWAITING_SMS,
            message=SMS_SENT,
            challenge=error.challenge,
            challenge_id=error.key.challenge_id,
            cancel_run_id=run_id,
        )
        return run.question


def _commit_window(
    context: SyncContext, run: runtime.ManualRun, delivery: Scope, result: SyncResult
) -> None:
    """Never release an ACK before ledger, coverage, receipt and progress commit."""
    with runtime.manual_lock:
        receipts.apply_manual(context, run, delivery, result)
    if delivery.stream_id is None:
        return
    if delivery.following:
        run.ack = delivery.ack()
    else:
        close = StreamClose(stream_id=delivery.stream_id, final_attempt=delivery.attempt_id)
        runtime.get_runner().close_stream(context.row.id, close)
        run.live_stream = None


def _background(
    row: ConnectionRow,
    session: JsonObject | None,
    accounts: list[LinkedAccount],
    run: runtime.ManualRun,
    choice: manual_sync.ManualBody | SmsBody,
) -> None:
    """Never transfer the request's database connection to another thread."""
    try:
        with closing(conn()) as c:
            context = SyncContext(c, row, _creds(row), session, run.deliveries[0].user_id)
            _execute_manual(context, accounts, choice, run)
    except HTTPException:
        return
    except Exception:
        log.exception("Background sync interrupted", exc_info=RuntimeError("Worker error redacted"))
    finally:
        runtime.slots.release()
        live.publish(run.deliveries[0].user_id)


def _accepted(context: SyncContext, run: runtime.ManualRun) -> sync_progress.Progress:
    c, cid = context.connection, context.row.id
    progress = sync_progress.latest(c, context.user_id, cid)
    if progress is None or sync_lease.owner(c, cid) != run.token:
        raise HTTPException(409, "sync interrupted")
    return progress


def _require_manual(*, background: bool, legacy: bool) -> None:
    if background and legacy:
        raise HTTPException(422, "background sync requires a manual period")
    if background and os.getenv("MONORI_SYNC_BACKGROUND") != "1":
        raise HTTPException(409, "background sync is disabled")


def _manual_sync(
    context: SyncContext,
    accounts: list[LinkedAccount],
    choice: manual_sync.ManualBody | SmsBody,
    response: Response,
    *,
    background: bool,
) -> ManualResponse | ManualQuestion | sync_progress.Progress:
    if background and not runtime.slots.acquire(blocking=False):
        raise HTTPException(503, "background sync capacity exhausted")
    dispatched = False
    try:
        run = _claim_manual(context, accounts, choice)
        if isinstance(run, ManualQuestion):
            response.headers[runtime.RUN_HEADER] = str(run.cancel_run_id)
            return run
        if not background or len(run.periods) == len(run.deliveries):
            result = _execute_manual(context, accounts, choice, run)
            if isinstance(result, ManualQuestion):
                response.headers[runtime.RUN_HEADER] = str(result.cancel_run_id)
            return result
        c, uid, cid = context.connection, context.user_id, context.row.id
        try:
            progress = _accepted(context, run)
            threading.Thread(
                target=_background,
                args=(context.row, context.session, accounts, run, choice),
                daemon=True,
            ).start()
        except Exception:
            with runtime.manual_lock:
                if runtime.manual_runs.get((uid, cid)) is run:
                    runtime.forget(uid, cid)
                sync_lease.release(c, cid, run.token)
                c.commit()
            raise
        dispatched = True
        response.status_code = 202
        return progress
    finally:
        if background and not dispatched:
            runtime.slots.release()


def _execute_manual(
    context: SyncContext,
    accounts: list[LinkedAccount],
    choice: manual_sync.ManualBody | SmsBody,
    run: runtime.ManualRun,
) -> ManualResponse | ManualQuestion:
    c, row, uid = context.connection, context.row, context.user_id
    cid = row.id
    parked = False
    try:
        linked = {account.id: account for account in accounts}
        for delivery in run.deliveries[len(run.periods) :]:
            account = linked[delivery.account_id]
            with runtime.manual_lock:
                runtime.check_current(context, run)
            try:
                with sync_lease.heartbeat(cid, run.token):
                    result = _manual_pull(context, account, run, choice, delivery)
            except PeriodChallengeError as error:
                question = _park_question(context, run, account, error)
                parked = True
                return question
            _commit_window(context, run, delivery, result)
        with runtime.manual_lock:
            runtime.check_current(context, run)
            summary = _aggregate(run.results, run.unmapped)
            return ManualResponse(
                status=summary.status,
                inserted=summary.inserted,
                skipped=summary.skipped,
                accounts=summary.accounts,
                date_from=summary.date_from,
                date_to=summary.date_to,
                unmapped_tails=summary.unmapped_tails,
                periods=run.periods,
            )
    except NoPendingLoginError:
        if run.live_stream is not None:
            raise HTTPException(409, "stream interrupted; resume sync") from None
        raise HTTPException(409, "no matching challenge") from None
    except ConnectorError as error:
        with runtime.manual_lock:
            dbmod.begin_write(c)
            runtime.check_current(context, run)
            sync_progress.stage(c, run.token, "failed")
            if (
                context.scheduled
                and isinstance(error, connectors.TemporaryReadError)
                and error.checkpoint is None
                and run.live_stream is None
                and run.intent.key is not None
                and all(item.outcome != "partial" for item in run.periods)
                and sync_schedule.defer(c, run.intent.key, error.retry_after)
            ):
                c.commit()
                raise sync_schedule.DeferredError from None
            _fail(c, row, error)
    finally:
        with runtime.manual_lock:
            abandoned = None if parked else run.live_stream
            if not parked:
                if runtime.manual_runs.get((uid, cid)) is run:
                    runtime.forget(uid, cid)
                c.rollback()
                sync_lease.release(c, cid, run.token)
                c.commit()
        if abandoned is not None:
            runtime.get_runner().close_stream(cid, StreamClose(stream_id=abandoned))
