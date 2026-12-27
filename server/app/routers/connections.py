# Copyright (c) 2026
"""
Bank connections: one bank login per connection, owned by the user, with any.

number of accounts linked to it (``accounts.connection_id`` + a bank-specific.
``accounts.bank_ref`` locator). A sync logs in once and pulls every linked
account in turn, reusing the cached session between pulls.

Manual and scheduled incremental pulls share the same fenced execution path. A sync
that hits an OTP step returns ``status: awaiting_sms`` and stays parked in the
sync runner (in-process or in the standalone sync service, see
:mod:`app.sync_runner`) until the user posts the code to ``/sms``; the code
completes the parked account's pull and the remaining accounts follow on the
now-cached session.
"""

import logging
import secrets
import threading
from contextlib import ExitStack, closing
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from monori.common import JsonObject
from monori.server.app import crypto, preview_storage, sync_lease, sync_schedule
from monori.server.app import db as dbmod
from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.card_routing import card_routes
from monori.server.app.connectors import base as connectors
from monori.server.app.connectors.base import (
    ConnectorError,
    ConnectorInfo,
    SmsRequiredError,
)
from monori.server.app.connectors.preview import PREVIEW_HEADERS, preview_cipher, preview_key
from monori.server.app.db_records import (
    db_int,
    row_optional_str,
)
from monori.server.app.deps import conn
from monori.server.app.domain_types import ConnectionStatus
from monori.server.app.routers import manual_sync, sync_progress
from monori.server.app.routers import sync_execution as execution
from monori.server.app.routers import sync_runtime as runtime
from monori.server.app.routers.connection_context import ConnectionRow, LinkedAccount, SyncContext
from monori.server.app.routers.connection_delivery import (
    _aggregate,
    _fail,
    _finish_account,
    _mark_connected,
    _sync_accounts,
)
from monori.server.app.routers.connection_fns import _creds, _fns_plan, _fns_source, _sync_fns
from monori.server.app.routers.connections_models import (
    ConnectionBody,
    ConnectionResponse,
    CredentialsPatch,
    ManualQuestion,
    ManualResponse,
    SmsBody,
    SyncResponse,
    SyncStatusResponse,
)
from monori.server.app.routers.sync_claims import (
    _claim_manual,
    _fingerprint,
    _require_schedule,
    _selected_accounts,
)
from monori.server.app.routers.sync_execution import _execute_manual, _manual_sync, _require_manual
from monori.server.app.sync_runner import NoPendingLoginError

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/connections", tags=["connections"])


CODE_REJECTED = "The bank rejected the code — check it and try again."


def _serialize_connection(row: ConnectionRow) -> ConnectionResponse:
    return ConnectionResponse(
        id=row.id,
        bank=row.bank,
        kind=row.kind,
        status=row.status,
        last_sync=row.last_sync,
        last_error=row.last_error,
        has_credentials=row.credentials_encrypted is not None,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _require_crypto() -> None:
    if not crypto.available():
        raise HTTPException(400, "MONORI_ENCRYPTION_KEY is not set; bank connections are disabled")


def _validate_credentials(bank: str, kind: str, credentials: JsonObject) -> None:
    try:
        cls = connectors.get_connector_class(bank, kind)
    except ConnectorError as e:
        raise HTTPException(400, str(e)) from e
    if bank == "fns" and credentials.get("consent") != "yes":
        raise HTTPException(400, "FNS requires consent to personal data processing")
    missing = [
        p.name
        for p in getattr(cls, "connection_params", [])
        if p.required and not str(credentials.get(p.name) or "").strip()
    ]
    if missing:
        raise HTTPException(400, f"missing credentials: {missing}")


def _require_account_refs(row: ConnectionRow, accounts: list[LinkedAccount]) -> None:
    """
    Handle A connector that declares required account params cannot sync an account.

    without its bank_ref — the pull would silently fall back to the default.
    feed and land another account's operations here.
    """
    try:
        cls = connectors.get_connector_class(row.bank, row.kind)
    except ConnectorError:
        return
    if not any(p.required for p in getattr(cls, "account_params", [])):
        return
    unset = [a.name for a in accounts if not (a.bank_ref or "").strip()]
    if unset:
        raise HTTPException(400, f"these accounts need a bank account id before syncing: {unset}")


@router.get("/available")
def available(_user: Annotated[AuthenticatedUser, Depends(current_user)]) -> list[ConnectorInfo]:
    """Handle available."""
    offered = connectors.available_connectors()
    for info in offered:
        manual_sync.advertise(info)
        info.browser_preview = info.bank != "fns" and preview_cipher() is not None
        if connectors.get_connector_class(info.bank, info.kind).scheduled_session:
            info.schedule_sync = sync_schedule.enabled()
    return offered


@router.post("")
def create_connection(
    body: ConnectionBody,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> ConnectionResponse:
    """Handle create connection."""
    _require_crypto()
    uid = user.id
    c = conn()
    try:
        creds_dict = dict(body.credentials)
        session = None
        if body.pay_login_id is not None:
            source = runtime.load(c, body.pay_login_id, uid)
            if (
                body.bank != "split"
                or source.bank != "yandex_pay"
                or source.kind != body.kind
                or body.credentials
            ):
                raise HTTPException(400, "invalid Yandex Pay login for Split")
            creds_dict = _creds(source)
            session = source.session_encrypted
        _validate_credentials(body.bank, body.kind, creds_dict)
        if body.bank == "fns":
            dbmod.begin_write(c)
            if c.execute(
                "SELECT id FROM bank_connections WHERE user_id=? AND bank='fns'", (uid,)
            ).fetchone():
                raise HTTPException(409, "FNS is already connected. Reopen FNS receipts.")
        else:
            creds_dict["code"] = f"{secrets.randbelow(10000):04d}"
        creds = crypto.encrypt(creds_dict)
        cur = c.execute(
            "INSERT INTO bank_connections (user_id, bank, kind, credentials_encrypted,"
            " session_encrypted, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (uid, body.bank, body.kind, creds, session, runtime.now(), runtime.now()),
        )
        c.commit()
        connection_id = db_int(cur.lastrowid, "connection id")
        return _serialize_connection(runtime.load(c, connection_id, uid))
    finally:
        c.close()


@router.patch("/{cid}")
def update_credentials(
    cid: int,
    body: CredentialsPatch,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> ConnectionResponse:
    """Handle update credentials."""
    _require_crypto()
    uid = user.id
    c = conn()
    try:
        row = runtime.load(c, cid, uid)
        _validate_credentials(row.bank, row.kind, body.credentials)
        runtime.forget(uid, cid)
        runtime.get_runner().cancel(cid)
        c.execute("DELETE FROM sync_leases WHERE connection_id=?", (cid,))
        creds_dict = dict(body.credentials)
        if row.bank == "fns":
            c.execute("DELETE FROM sync_schedules WHERE connection_id=?", (cid,))
        else:
            creds_dict["code"] = f"{secrets.randbelow(10000):04d}"
        c.execute(
            "UPDATE bank_connections SET credentials_encrypted=?, session_encrypted=NULL,"
            " status='disconnected', updated_at=? WHERE id=?",
            (crypto.encrypt(creds_dict), runtime.now(), cid),
        )
        c.commit()
        return _serialize_connection(runtime.load(c, cid, uid))
    finally:
        c.close()


@router.delete("/{cid}")
def delete_connection(
    cid: int,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> dict[str, int]:
    """Handle delete connection."""
    uid = user.id
    c = conn()
    try:
        runtime.load(c, cid, uid)
        runtime.forget(uid, cid)
        runtime.get_runner().cancel(cid)
        c.execute("UPDATE accounts SET connection_id=NULL WHERE connection_id=?", (cid,))
        c.execute("DELETE FROM bank_connections WHERE id=?", (cid,))
        c.commit()
        return {"deleted": cid}
    finally:
        c.close()


@router.post("/{cid}/cancel")
def cancel_sync(
    cid: int,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    run_id: UUID | None = None,
) -> dict[str, int]:
    """Fence further writes before signalling the browser; keep committed imports."""
    uid = user.id
    c = conn()
    try:
        with runtime.manual_lock:
            dbmod.begin_write(c)
            row = runtime.load(c, cid, uid)
            token = sync_lease.owner(c, cid)
            if (
                run_id is not None
                and not (
                    token is None
                    and (row.pending_account_id is not None or row.bank == "fns")
                    and runtime.legacy_runs.get((uid, cid)) == run_id
                )
                and not c.execute(
                    "SELECT 1 FROM sync_runs WHERE user_id=? AND connection_id=? AND run_id=?"
                    " AND lease_token=? AND stage IN ('running','awaiting_user')",
                    (uid, cid, str(run_id), token),
                ).fetchone()
            ):
                raise HTTPException(409, "sync run is no longer active")
            if token is not None:
                sync_progress.stage(c, token, "cancelled")
            cancellation = sync_lease.cancellation_guard(c, cid, token)
            if cancellation is None:
                return {"cancelled": cid}
            c.execute(
                "UPDATE bank_connections SET status='disconnected', pending_account_id=NULL,"
                " updated_at=? WHERE id=? AND status='awaiting_sms'",
                (runtime.now(), cid),
            )
            c.commit()
            runtime.forget(uid, cid)
        try:
            runtime.get_runner().cancel(cid)
        finally:
            sync_lease.release(c, cid, cancellation)
            c.commit()
        return {"cancelled": cid}
    finally:
        c.close()


def _preview_owner(uid: int, cid: int) -> UUID:
    with runtime.manual_lock, closing(conn()) as c:
        run = runtime.manual_runs.get((uid, cid))
        row = c.execute(
            """
            SELECT r.run_id FROM bank_connections b
            LEFT JOIN sync_leases l ON l.connection_id=b.id AND l.token=? AND l.expires_at>?
            LEFT JOIN sync_runs r ON r.connection_id=b.id AND r.user_id=b.user_id
                AND r.lease_token=l.token AND r.stage IN ('running','awaiting_user')
            WHERE b.id=? AND b.user_id=?
            """,
            (run.token if run else None, sync_lease.database_time(c), cid, uid),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "unknown connection")
        run_id = row_optional_str(row, "run_id")
        if run_id:
            return UUID(run_id)
        legacy = runtime.legacy_runs.get((uid, cid))
        if legacy:
            return legacy
    raise HTTPException(409, "No active browser")


@router.post("/{cid}/sync/preview-image", include_in_schema=False)
def browser_image(
    cid: int, request: Request, user: Annotated[AuthenticatedUser, Depends(current_user)]
) -> Response:
    """
    Recheck live ownership on both sides of the worker call.
    """
    if not preview_key():
        raise HTTPException(404)
    started = runtime.monotonic()
    with runtime.manual_lock:
        owner = _preview_owner(user.id, cid)
        supplied = request.headers.get(runtime.RUN_HEADER)
        if supplied != str(owner):
            identity = (user.id, cid)
            run = runtime.manual_runs.get(identity)
            key = run.intent.key if run else runtime.legacy_previews.get(identity)
            if not key or supplied != f"request:{key}":
                raise HTTPException(409, "Browser run changed")
    dispatched = runtime.monotonic()
    image = runtime.get_runner().preview(cid)
    captured = runtime.monotonic()
    if not image or _preview_owner(user.id, cid) != owner:
        raise HTTPException(409, "Browser preview unavailable")
    try:
        preview_storage.store_preview(owner, image)
    except preview_storage.PreviewStorageError:
        raise HTTPException(503, "Browser preview storage unavailable") from None
    if _preview_owner(user.id, cid) != owner:
        raise HTTPException(409, "Browser run changed")
    logging.getLogger("uvicorn.error.monori").info(
        "bank_preview stage=served owner_ms=%d worker_ms=%d finish_ms=%d",
        (dispatched - started) * 1000,
        (captured - dispatched) * 1000,
        (runtime.monotonic() - captured) * 1000,
    )
    return Response(image, media_type="image/png", headers=PREVIEW_HEADERS)


@router.get("/{cid}/sync/progress")
def sync_status(
    cid: int, user: Annotated[AuthenticatedUser, Depends(current_user)]
) -> sync_progress.Progress | None:
    """Return the most recently started manual run owned by the caller."""
    c = conn()
    try:
        runtime.load(c, cid, user.id)
        return sync_progress.latest(c, user.id, cid)
    finally:
        c.close()


@router.post("/{cid}/sync/{run_id}/resume", responses={202: {"model": sync_progress.Progress}})
def resume_sync(
    cid: int,
    run_id: UUID,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    response: Response,
    *,
    background: bool = False,
) -> ManualResponse | ManualQuestion | sync_progress.Progress:
    """Resume the frozen request from the first source without a receipt."""
    _require_manual(background=background, legacy=False)
    _require_crypto()
    c = conn()
    try:
        row = runtime.load(c, cid, user.id)
        body = sync_progress.intent(c, user.id, cid, run_id)
        accounts = runtime.linked_accounts(c, cid, user.id)
        _require_account_refs(row, _selected_accounts(row, accounts, body))
        return _manual_sync(
            SyncContext(c, row, _creds(row), crypto.decrypt(row.session_encrypted), user.id),
            accounts,
            body,
            response,
            background=background,
        )
    finally:
        c.close()


@router.post("/{cid}/sync/preview")
def preview_sync(
    cid: int,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    body: Annotated[manual_sync.ManualBody | None, Depends(manual_sync.selection)],
) -> list[manual_sync.Preview]:
    """Preview a fresh manual request without allocating a generation or opening the bank."""
    if body is not None and isinstance(body.period, manual_sync.AllAvailable):
        raise HTTPException(422, "archive dates require an authenticated pull")
    if body is None or body.key is not None:
        raise HTTPException(422, "preview requires an unkeyed period")
    c = conn()
    try:
        row = runtime.load(c, cid, user.id)
        accounts = runtime.linked_accounts(c, cid, user.id)
        if not accounts:
            raise HTTPException(400, "no accounts are linked to this connection")
        selected = _selected_accounts(row, accounts, body)
        _require_account_refs(row, selected)
        caps = manual_sync.capabilities(body, row.bank, row.kind, len(accounts))
        ids = [account.id for account in selected]
        sources = manual_sync.Sources(user.id, cid, ids, "")
        plans = manual_sync.resolve(c, sources, body, caps).plans(ids)
        return [
            manual_sync.Preview(account, plans[account].period if account in plans else None)
            for account in ids
        ]
    finally:
        c.close()


async def _sync_start(request: Request) -> manual_sync.ManualBody | UUID | None:
    """
    Keep the optional bodyless preview alias separate from manual idempotency.
    """
    body = await manual_sync.selection(request)
    alias = request.headers.get("X-Sync-Preview-Key")
    if body is not None or not alias:
        return body
    try:
        return UUID(alias)
    except ValueError:
        raise HTTPException(422, "invalid preview key") from None


@router.post("/{cid}/sync", responses={202: {"model": sync_progress.Progress}})
def sync_connection(
    cid: int,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    start: Annotated[manual_sync.ManualBody | UUID | None, Depends(_sync_start)],
    response: Response,
    *,
    background: bool = False,
) -> ManualResponse | ManualQuestion | SyncResponse | SyncStatusResponse | sync_progress.Progress:
    """Handle sync connection."""
    body = start if isinstance(start, manual_sync.ManualBody) else None
    _require_manual(background=background, legacy=body is None)
    _require_crypto()
    uid = user.id
    with closing(conn()) as c, ExitStack() as dispatch:
        row = runtime.load(c, cid, uid)
        if row.bank == "fns":
            with runtime.manual_lock:
                plan = _fns_plan(c, uid, row, body, background=background) if body else None
                dispatch.enter_context(
                    runtime.legacy_dispatch(c, (uid, cid), response, answer=False)
                )
            return _sync_fns(c, uid, row, manual=plan)
        accounts = runtime.linked_accounts(c, cid, uid)
        if not accounts:
            raise HTTPException(400, "no accounts are linked to this connection")
        _require_account_refs(row, _selected_accounts(row, accounts, body))
        creds = crypto.decrypt(row.credentials_encrypted)
        if not creds:
            raise HTTPException(400, "connection has no credentials")
        if not creds.get("code"):
            creds["code"] = f"{secrets.randbelow(10000):04d}"
            updated = c.execute(
                "UPDATE bank_connections SET credentials_encrypted=? WHERE id=?"
                " AND user_id=? AND credentials_encrypted=?",
                (crypto.encrypt(creds), cid, uid, row.credentials_encrypted),
            )
            if updated.rowcount != 1:
                raise HTTPException(409, "credentials changed; restart sync")
            row = runtime.load(c, cid, uid)
            c.commit()
        session = crypto.decrypt(row.session_encrypted)
        if body is not None:
            return _manual_sync(
                SyncContext(c, row, creds, session, uid),
                accounts,
                body,
                response,
                background=background,
            )
        dispatch.enter_context(
            runtime.legacy_dispatch(
                c,
                (uid, cid),
                response,
                answer=False,
                preview=start if isinstance(start, UUID) else None,
            )
        )
        try:
            results, unmapped = _sync_accounts(
                SyncContext(c, row, creds, session, uid),
                accounts,
            )
            _mark_connected(c, cid)
            return _aggregate(results, unmapped)
        except SmsRequiredError as error:
            runtime.stage_checkpoint(c, row, error)
            c.commit()
            return SyncStatusResponse(
                status=ConnectionStatus.AWAITING_SMS,
                message=execution.SMS_SENT,
                challenge=error.challenge,
            )
        except ConnectorError as e:
            _fail(c, row, e)


@router.post("/{cid}/sms", responses={202: {"model": sync_progress.Progress}})
def submit_sms(
    cid: int,
    body: SmsBody,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    response: Response,
    *,
    background: bool = False,
) -> ManualResponse | ManualQuestion | SyncResponse | SyncStatusResponse | sync_progress.Progress:
    """Handle submit sms."""
    _require_manual(background=background, legacy=body.challenge_id is None)
    _require_crypto()
    uid = user.id
    with closing(conn()) as c, ExitStack() as dispatch:
        row = runtime.load(c, cid, uid)
        if row.bank == "fns":
            dispatch.enter_context(runtime.legacy_dispatch(c, (uid, cid), response, answer=True))
            return _sync_fns(c, uid, row, manual=body)
        accounts = runtime.linked_accounts(c, cid, uid)
        if body.challenge_id is not None:
            return _manual_sync(
                SyncContext(c, row, _creds(row), crypto.decrypt(row.session_encrypted), uid),
                accounts,
                body,
                response,
                background=background,
            )
        dispatch.enter_context(runtime.legacy_dispatch(c, (uid, cid), response, answer=True))
        pending_id = (
            row.pending_account_id
            if row.pending_account_id is not None
            else (accounts[0].id if accounts else None)
        )
        if pending_id is None:
            raise HTTPException(400, "no accounts are linked to this connection")
        try:
            result = runtime.get_runner().resume(cid, body.code)
            context = SyncContext(c, row, {}, None, uid)
            results, unmapped = _finish_account(context, pending_id, result)
        except NoPendingLoginError as e:
            raise HTTPException(409, "no login awaiting a code") from e
        except SmsRequiredError as error:
            runtime.stage_checkpoint(c, row, error)
            c.commit()
            return SyncStatusResponse(
                status=ConnectionStatus.AWAITING_SMS,
                message=CODE_REJECTED,
                challenge=error.challenge,
            )
        except ConnectorError as e:
            c.rollback()
            _fail(c, row, e)
        c.commit()
        session = result.session or crypto.decrypt(row.session_encrypted)
        ids = [a.id for a in accounts]
        after = ids.index(pending_id) + 1 if pending_id in ids else len(ids)
        remaining = accounts[after:]
        try:
            more, missed = _sync_accounts(
                SyncContext(c, row, _creds(row), session, uid),
                remaining,
            )
        except SmsRequiredError as error:
            runtime.stage_checkpoint(c, row, error)
            c.commit()
            return SyncStatusResponse(
                status=ConnectionStatus.AWAITING_SMS,
                message=execution.SMS_SENT,
                challenge=error.challenge,
            )
        except ConnectorError as e:
            _fail(c, row, e)
        results.extend(more)
        for t, n in missed.items():
            unmapped[t] = unmapped.get(t, 0) + n
        _mark_connected(c, cid)
        return _aggregate(results, unmapped)


@router.get("/{cid}/sync/schedule")
def get_schedule(
    cid: int, user: Annotated[AuthenticatedUser, Depends(current_user)]
) -> sync_schedule.Schedule | None:
    """Return only the caller's schedule."""
    with closing(conn()) as c:
        runtime.load(c, cid, user.id)
        return sync_schedule.read(c, user.id, cid)


@router.delete("/{cid}/sync/schedule", status_code=204)
def delete_schedule(
    cid: int, user: Annotated[AuthenticatedUser, Depends(current_user)]
) -> Response:
    """Revoke future runs, including rearming by a late completion."""
    with closing(conn()) as c:
        dbmod.begin_write(c)
        runtime.load(c, cid, user.id)
        c.execute("DELETE FROM sync_schedules WHERE user_id=? AND connection_id=?", (user.id, cid))
        c.commit()
    return Response(status_code=204)


@router.put("/{cid}/sync/schedule")
def set_schedule(
    cid: int,
    interval: sync_schedule.Interval,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> sync_schedule.Schedule | None:
    """Bind opt-in to a verified baseline, current session and exact account routing."""
    uid = user.id
    with closing(conn()) as c:
        dbmod.begin_write(c)
        row = runtime.load(c, cid, uid)
        if row.bank == "fns":
            _require_schedule(row)
            if (
                sync_lease.owner(c, cid)
                or row.status != ConnectionStatus.CONNECTED
                or not row.session_encrypted
            ):
                raise HTTPException(409, "complete a manual sync first")
            sync_schedule.save(c, _fns_source(uid, row), "Europe/Moscow", interval.hours)
            c.commit()
            return sync_schedule.read(c, uid, cid)
        accounts = runtime.linked_accounts(c, cid, uid)
        intent = manual_sync.ManualBody(period=manual_sync.Incremental(kind="incremental"))
        caps = manual_sync.capabilities(intent, row.bank, row.kind, len(accounts))
        _require_schedule(row)
        _require_account_refs(row, accounts)
        if sync_lease.owner(c, cid) or row.status != ConnectionStatus.CONNECTED or not accounts:
            raise HTTPException(409, "complete a manual sync first")
        context = SyncContext(c, row, {}, crypto.decrypt(row.session_encrypted), uid)
        if not context.session:
            raise HTTPException(409, "confirmation required")
        ids = [a.id for a in accounts]
        manual_sync.resolve(c, manual_sync.Sources(uid, cid, ids, ""), intent, caps)
        bindings = _fingerprint(ids, runtime.generations(context), card_routes(c, uid).bindings)
        sync_schedule.save(
            c, manual_sync.Sources(uid, cid, ids, bindings), caps.timezone.key, interval.hours
        )
        result = sync_schedule.read(c, uid, cid)
        c.commit()
        return result


def schedule_tick() -> None:
    """Dispatch at most one due incremental request, without login credentials."""
    if not sync_schedule.enabled() or not runtime.slots.acquire(blocking=False):
        return
    try:
        with closing(conn()) as c:
            due = sync_schedule.due(c)
            if due is not None:
                _scheduled_pull(c, *due)
    finally:
        runtime.slots.release()


def _scheduled_pull(c: dbmod.DatabaseConnection, uid: int, cid: int, key: UUID) -> None:
    intent = manual_sync.ManualBody(period=manual_sync.Incremental(kind="incremental"))
    intent.key = key
    claimed = False
    outcome = "failed"
    try:
        row = runtime.load(c, cid, uid)
        if row.bank == "fns":
            _sync_fns(c, uid, row, slot=key)
            return
        accounts = runtime.linked_accounts(c, cid, uid)
        _require_account_refs(row, accounts)
        context = SyncContext(c, row, {}, None, uid, scheduled=True)
        run = _claim_manual(context, accounts, intent)
        if isinstance(run, ManualQuestion):
            return
        claimed = True
        result = _execute_manual(context, accounts, intent, run)
        if isinstance(result, ManualQuestion):
            outcome = "confirmation_required"
        elif any(item.outcome == "partial" for item in result.periods):
            outcome = "partial"
        else:
            outcome = "completed"
    except (sync_schedule.BusyError, sync_schedule.DeferredError):
        return
    except (HTTPException, ConnectorError):
        if not claimed:
            c.rollback()
            if sync_lease.owner(c, cid) is not None:
                return
            outcome = "confirmation_required"
    c.rollback()
    dbmod.begin_write(c)
    sync_schedule.finish(c, key, outcome, claimed=claimed)
    c.commit()


def schedule_loop(stop: threading.Event) -> None:
    """Run outside the event loop. Never log adapter exceptions or replay a failed slot."""
    while not stop.wait(60):
        try:
            schedule_tick()
        except Exception:
            log.exception(
                "Scheduled sync interrupted", exc_info=RuntimeError("Worker error redacted")
            )
