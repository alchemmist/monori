# Copyright (c) 2026
"""Own the FNS receipt sync lifecycle and scheduled slot outcome."""

import hashlib
import logging
from typing import NoReturn
from uuid import UUID

from fastapi import HTTPException

from monori.common import JsonObject
from monori.server.app import crypto, sync_lease, sync_schedule
from monori.server.app import db as dbmod
from monori.server.app.connectors.base import (
    ConnectorError,
    PublicConnectorError,
    SmsRequiredError,
    SyncResult,
)
from monori.server.app.connectors.periods import PullPlan
from monori.server.app.domain_types import ConnectionStatus
from monori.server.app.fns import (
    FNS_CONFIRMATION_REQUIRED,
    FNS_PROCESSING_FAILED,
    FNS_SIGN_IN_EXPIRED,
)
from monori.server.app.routers import fns_receipts, manual_sync
from monori.server.app.routers import sync_runtime as runtime
from monori.server.app.routers.connection_context import (
    ConnectionRow,
    SyncContext,
    decrypt_connection,
)
from monori.server.app.routers.connection_delivery import (
    _fail,
    _mark_connected,
    _mark_error,
)
from monori.server.app.routers.connections_models import (
    SmsBody,
    SyncResponse,
    SyncStatusResponse,
)
from monori.server.app.sync_request import SyncRequest
from monori.server.app.sync_runner import NoPendingLoginError

log = logging.getLogger("monori.server.app.routers.connections")


def _creds(row: ConnectionRow) -> JsonObject:
    creds = decrypt_connection(row.credentials_encrypted)
    if not creds:
        raise HTTPException(400, "connection has no credentials")
    return creds


def _fns_source(uid: int, row: ConnectionRow) -> manual_sync.Sources:
    """Bind scheduled consent to the same encrypted login, not to a ledger account."""
    binding = hashlib.sha256(row.credentials_encrypted or b"").hexdigest()
    return manual_sync.Sources(uid, row.id, [], binding)


def _fns_plan(
    c: dbmod.DatabaseConnection,
    uid: int,
    row: ConnectionRow,
    body: manual_sync.ManualBody,
    *,
    background: bool,
) -> PullPlan:
    if (
        background
        or body.account_id is not None
        or not isinstance(body.period, (manual_sync.Custom, manual_sync.Preset))
    ):
        raise HTTPException(422, "FNS requires a foreground date range without an account")
    caps = manual_sync.capabilities(body, row.bank, row.kind, 0)
    dbmod.begin_write(c)
    return manual_sync.resolve(c, _fns_source(uid, row), body, caps).plan


def _claim_fns(c: dbmod.DatabaseConnection, uid: int, row: ConnectionRow, slot: UUID | None) -> str:
    dbmod.begin_write(c)
    if runtime.load(c, row.id, uid) != row:
        raise HTTPException(409, "connection changed; restart sync")
    if slot is not None:
        if not row.session_encrypted or row.status != ConnectionStatus.CONNECTED:
            raise HTTPException(409, "confirmation required")
        sync_schedule.reserve(c, _fns_source(uid, row), slot, "Europe/Moscow")
    token = sync_lease.claim(c, row.id)
    c.commit()
    return token


def _pull_fns(context: SyncContext, manual: SmsBody | PullPlan | None) -> tuple[SyncResult, bool]:
    """Return the worker result and whether to advance the incremental cursor."""
    row = context.row
    if isinstance(manual, SmsBody):
        result = runtime.get_runner().resume(row.id, manual.code)
        return result, not result.manual_receipts
    request = SyncRequest(
        row.id,
        row.bank,
        row.kind,
        {} if context.scheduled else context.credentials,
        context.session,
        None if manual else row.last_sync,
        receipt_plan=manual,
    )
    return runtime.get_runner().start(request), manual is None


def _stage_fns_result(context: SyncContext, token: str, result: SyncResult) -> SyncResponse:
    """Keep a rotated session on matching conflicts without committing any receipt changes."""
    if result.rows or result.receipts is None or not result.session:
        log.warning("bank=fns stage=validate_result error=invalid_result")
        raise PublicConnectorError(FNS_PROCESSING_FAILED)
    c, cid, uid = context.connection, context.row.id, context.user_id
    encrypted = crypto.encrypt(result.session)

    def save_session() -> None:
        dbmod.begin_write(c)
        sync_lease.renew(c, cid, token)
        c.execute(
            "UPDATE bank_connections SET session_encrypted=? WHERE id=? AND user_id=?",
            (encrypted, cid, uid),
        )

    try:
        report = fns_receipts.match_receipts(
            c, uid, result.receipts, auto_link=context.credentials.get("auto_link") == "yes"
        )
    except HTTPException as error:
        log.warning("bank=fns stage=match_receipts status=%s", error.status_code)
        c.rollback()
        save_session()
        c.commit()
        raise
    save_session()
    return SyncResponse(
        status=ConnectionStatus.CONNECTED,
        inserted=report.new,
        skipped=len(result.receipts) - report.new,
        accounts=[],
        date_from=None,
        date_to=None,
        unmapped_tails=[],
        receipts=report,
    )


def _sync_fns(
    c: dbmod.DatabaseConnection,
    uid: int,
    row: ConnectionRow,
    *,
    manual: SmsBody | PullPlan | None = None,
    slot: UUID | None = None,
) -> SyncResponse | SyncStatusResponse:
    """Fence one account-independent pull. Never hold a database lock during FNS I/O."""
    cid = row.id
    _validate_fns_login(row, manual)
    context = SyncContext(
        c,
        row,
        _creds(row),
        decrypt_connection(row.session_encrypted),
        uid,
        scheduled=slot is not None,
    )
    token = _claim_fns(c, uid, row, slot)
    outcome = "failed"
    try:
        with sync_lease.heartbeat(cid, token):
            result, advance = _pull_fns(context, manual)
            response = _stage_fns_result(context, token, result)
            if slot is not None:
                sync_schedule.finish(c, slot, "completed", claimed=True)
                slot = None
            _mark_connected(c, cid, advance=advance)
            return response
    except NoPendingLoginError as error:
        _expired_login(c, cid, token, error)
    except SmsRequiredError as challenge:
        dbmod.begin_write(c)
        sync_lease.renew(c, cid, token)
        runtime.stage_checkpoint(c, row, challenge)
        if slot is not None:
            outcome = "confirmation_required"
            _mark_error(c, cid, FNS_CONFIRMATION_REQUIRED)
            runtime.get_runner().cancel(cid)
            raise HTTPException(409, "confirmation required") from challenge
        c.execute(
            "UPDATE bank_connections SET status='awaiting_sms',last_error=NULL,updated_at=?"
            " WHERE id=?",
            (runtime.now(), cid),
        )
        c.commit()
        return SyncStatusResponse(
            status=ConnectionStatus.AWAITING_SMS,
            challenge=challenge.challenge,
            message=challenge.challenge.prompt,
        )
    except ConnectorError as error:
        dbmod.begin_write(c)
        sync_lease.renew(c, cid, token)
        if _confirmation_required(error):
            outcome = "confirmation_required"
        _fail(c, row, error)
    finally:
        c.rollback()
        dbmod.begin_write(c)
        if slot is not None:
            sync_schedule.finish(c, slot, outcome, claimed=True)
        sync_lease.release(c, cid, token)
        c.commit()


def _expired_login(
    c: dbmod.DatabaseConnection, cid: int, token: str, error: NoPendingLoginError
) -> NoReturn:

    log.warning("bank=fns stage=resume error=no_pending_login")
    dbmod.begin_write(c)
    sync_lease.renew(c, cid, token)
    _mark_error(c, cid, FNS_SIGN_IN_EXPIRED)
    raise HTTPException(409, FNS_SIGN_IN_EXPIRED) from error


def _confirmation_required(error: ConnectorError) -> bool:

    return isinstance(error, PublicConnectorError) and str(error) == FNS_CONFIRMATION_REQUIRED


def _validate_fns_login(row: ConnectionRow, manual: SmsBody | PullPlan | None) -> None:
    if isinstance(manual, SmsBody) and (
        manual.challenge_id is not None or row.status != ConnectionStatus.AWAITING_SMS
    ):
        log.warning("bank=fns stage=resume error=no_pending_login")
        raise HTTPException(409, FNS_SIGN_IN_EXPIRED)
