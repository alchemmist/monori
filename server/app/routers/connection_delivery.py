# Copyright (c) 2026
"""Route discovered accounts and commit their batches, checkpoints and errors."""

import logging
from collections.abc import Callable
from typing import NoReturn

import httpx
from fastapi import HTTPException

from monori.common import JsonObject
from monori.server.app import crypto
from monori.server.app import db as dbmod
from monori.server.app.card_routing import CardRoutes, card_digits, card_routes
from monori.server.app.connectors.base import (
    ConnectorError,
    PublicConnectorError,
    SmsRequiredError,
    SyncResult,
    SyncRow,
)
from monori.server.app.domain_types import ConnectionStatus, TransactionSource
from monori.server.app.fns import (
    FNS_SYNC_FAILED,
    FNS_TIMEOUT,
)
from monori.server.app.ingest import (
    PeriodDelta,
    commit_rows,
    period_deltas,
)
from monori.server.app.legacy_delivery import DeliverySource, reconcile
from monori.server.app.routers import sync_runtime as runtime
from monori.server.app.routers.connection_context import (
    ConnectionRow,
    LinkedAccount,
    SyncContext,
    decrypt_connection,
)
from monori.server.app.routers.connections_models import (
    AccountSyncSummary,
    SmsBody,
    SyncResponse,
    SyncStatusResponse,
    UnmappedTail,
)
from monori.server.app.sync_protocol import (
    PeriodResult,
)
from monori.server.app.sync_request import SyncRequest
from monori.server.app.sync_runner import NoPendingLoginError
from monori.server.app.transfer_service import detect

SMS_SENT = "A confirmation code was sent to your phone."
CODE_REJECTED = "The bank rejected the code — check it and try again."
log = logging.getLogger("monori.server.app.routers.connections")
SYNC_FAILED = "The bank sync could not be completed. Check the connection and try again."


def _mark_error(c: dbmod.DatabaseConnection, cid: int, message: str) -> None:
    c.execute(
        "UPDATE bank_connections SET status='error', last_error=?, pending_account_id=NULL,"
        " updated_at=? WHERE id=?",
        (message, runtime.now(), cid),
    )
    c.commit()


def _fail(c: dbmod.DatabaseConnection, row: ConnectionRow, error: Exception) -> NoReturn:
    """
    Record a failed sync without leaking raw connector details.

    Explicitly sanitized errors remain actionable through the API.
    """
    cid = row.id
    message = str(error) if isinstance(error, PublicConnectorError) else SYNC_FAILED
    if row.bank == "fns":
        if not isinstance(error, PublicConnectorError):
            message = (
                FNS_TIMEOUT
                if isinstance(error.__cause__, httpx.TimeoutException)
                else FNS_SYNC_FAILED
            )
        log.warning("bank=fns stage=worker connection=%s error=%s", cid, type(error).__name__)
    else:
        log.warning(
            "bank connection %s sync failed: %s",
            cid,
            error
            if isinstance(error, PublicConnectorError | SmsRequiredError)
            else type(error).__name__,
        )
    runtime.stage_checkpoint(c, row, error)
    _mark_error(c, cid, message)
    raise HTTPException(502, message) from error


def _route_rows(
    c: dbmod.DatabaseConnection,
    uid: int,
    default_account_id: int,
    rows: list[SyncRow],
    *,
    scoped: bool = False,
) -> tuple[dict[int, list[SyncRow]], dict[str, int]]:
    """Route only to a unique active owner; report ambiguity even for a single card."""
    routes = card_routes(c, uid)
    _require_active(default_account_id, routes)
    routed: dict[int, list[SyncRow]] = {}
    unmapped: dict[str, int] = {}
    seen_tails = set()
    ambiguous = False
    for row in rows:
        digits = "" if scoped else card_digits(row.card)
        tail = digits[-4:]
        owners = routes.owners(digits)
        target = next(iter(owners)) if len(owners) == 1 else default_account_id
        if row.currency and not routes.compatible(target, row.currency):
            msg = (
                "Transaction currency does not match the account. Check account and card bindings."
            )
            raise PublicConnectorError(msg)
        if tail:
            seen_tails.add(tail)
            if len(owners) != 1:
                ambiguous |= len(owners) > 1
                unmapped[tail] = unmapped.get(tail, 0) + 1
        routed.setdefault(target, []).append(row)
    return routed, unmapped if ambiguous or len(seen_tails) > 1 else {}


def _commit_batches(
    context: SyncContext,
    account_id: int,
    routed: dict[int, list[SyncRow]],
    deltas: dict[int, PeriodDelta] | None,
    redelivered: int,
) -> list[AccountSyncSummary]:
    c, row = context.connection, context.row
    summaries: list[AccountSyncSummary] = []
    for target_id, rows in sorted(routed.items(), key=lambda kv: kv[0] != account_id):
        cur = c.execute(
            "INSERT INTO import_batches (account_id, connection_id, source, created_at)"
            " VALUES (?, ?, ?, ?)",
            (
                target_id,
                row.id,
                "manual_period" if deltas is not None else "sync",
                runtime.now(),
            ),
        )
        batch_id = cur.lastrowid
        inserted, skipped = commit_rows(
            c,
            target_id,
            deltas[target_id] if deltas is not None else PeriodDelta(rows, 0),
            source=TransactionSource.SYNC,
            batch_id=batch_id,
        )
        if target_id == account_id:
            skipped += redelivered
        c.execute(
            "UPDATE import_batches SET inserted=?, skipped=? WHERE id=?",
            (inserted, skipped, batch_id),
        )
        dates = sorted(r.date for r in rows)
        summaries.append(
            AccountSyncSummary(
                account_id=target_id,
                inserted=inserted,
                skipped=skipped,
                batch_id=batch_id,
                date_from=dates[0] if dates else None,
                date_to=dates[-1] if dates else None,
            ),
        )
    return summaries


def _finish_account(
    context: SyncContext, account_id: int, result: SyncResult, *, scoped: bool = False
) -> tuple[list[AccountSyncSummary], dict[str, int]]:
    """
    Stage the source batch and session. A scoped bank statement never follows card routes.
    """
    c, row, uid = context.connection, context.row, context.user_id

    if result.receipts is not None:
        raise HTTPException(502, "Unexpected receipt data for a bank account")
    dbmod.begin_write(c)
    rows, redelivered = result.rows, 0
    manual = isinstance(result, PeriodResult)
    routed, unmapped = _route_rows(c, uid, account_id, rows, scoped=scoped)
    if not manual:
        routed, unmapped, redelivered = reconcile(
            c, DeliverySource(uid, row.id, row.bank, account_id), routed, unmapped, scoped=scoped
        )
    routed.setdefault(account_id, [])
    deltas = period_deltas(c, routed, uid=uid, cid=row.id, source_id=account_id) if manual else None
    summaries = _commit_batches(context, account_id, routed, deltas, redelivered)
    session = getattr(result, "session", None)
    if session:
        c.execute(
            "UPDATE bank_connections SET session_encrypted=?, updated_at=? WHERE id=?",
            (crypto.encrypt(session), runtime.now(), row.id),
        )

    detect(c, uid)
    return summaries, unmapped


def _mark_connected(c: dbmod.DatabaseConnection, cid: int, *, advance: bool = True) -> None:
    c.execute(
        "UPDATE bank_connections SET status='connected', last_sync=COALESCE(?, last_sync),"
        " last_error=NULL, pending_account_id=NULL, updated_at=? WHERE id=?",
        (runtime.now() if advance else None, runtime.now(), cid),
    )
    c.commit()


def _aggregate(
    results: list[AccountSyncSummary],
    unmapped: dict[str, int] | None = None,
) -> SyncResponse:
    start, end = _date_limits(results)
    return SyncResponse(
        status=ConnectionStatus.CONNECTED,
        inserted=sum(r.inserted for r in results),
        skipped=sum(r.skipped for r in results),
        accounts=results,
        date_from=start,
        date_to=end,
        unmapped_tails=[UnmappedTail(tail=t, rows=n) for t, n in sorted((unmapped or {}).items())],
    )


def _account_since(
    c: dbmod.DatabaseConnection,
    cid: int,
    account_id: int,
    last_sync: str | None,
) -> str | None:
    """
    Handle An account newly linked to an already-synced connection still needs a.

    full pull: the connection's last_sync cursor only applies to accounts that.
    have synced through it before.
    """
    if last_sync is None:
        return None
    prior = c.execute(
        "SELECT 1 FROM import_batches WHERE connection_id=? AND account_id=?"
        " AND source='sync' LIMIT 1",
        (cid, account_id),
    ).fetchone()
    return last_sync if prior else None


def _sync_accounts(
    context: SyncContext,
    accounts: list[LinkedAccount],
) -> tuple[list[AccountSyncSummary], dict[str, int]]:
    """
    Pull each account in order. Returns (per-account summaries, unmapped card.

    tails); raises SmsRequiredError after persisting which account the parked login.
    belongs to.
    """
    c = context.connection
    row = context.row
    cid = row.id
    results: list[AccountSyncSummary] = []
    unmapped: dict[str, int] = {}
    for acct in accounts:
        try:
            result = runtime.get_runner().start(
                SyncRequest(
                    cid,
                    row.bank,
                    row.kind,
                    context.credentials,
                    context.session,
                    _account_since(c, cid, acct.id, row.last_sync),
                    acct.bank_ref,
                ),
            )
        except SmsRequiredError:
            c.execute(
                "UPDATE bank_connections SET status='awaiting_sms', pending_account_id=?,"
                " updated_at=? WHERE id=?",
                (acct.id, runtime.now(), cid),
            )
            c.commit()
            raise
        summaries, missed = _finish_account(context, acct.id, result)
        c.commit()
        results.extend(summaries)
        for t, n in missed.items():
            unmapped[t] = unmapped.get(t, 0) + n
        context.session = result.session or context.session
    return results, unmapped


def _require_active(default_account_id: int, routes: CardRoutes) -> None:

    if default_account_id not in routes.currencies:
        msg = "The synced account is no longer active. Check the connection and retry."
        raise PublicConnectorError(msg)


def _date_limits(results: list[AccountSyncSummary]) -> tuple[str | None, str | None]:

    dates_from = [r.date_from for r in results if r.date_from is not None]
    dates_to = [r.date_to for r in results if r.date_to is not None]

    return min(dates_from, default=None), max(dates_to, default=None)


def _pending_id(row: ConnectionRow, accounts: list[LinkedAccount]) -> int:

    pending_id = (
        row.pending_account_id
        if row.pending_account_id is not None
        else (accounts[0].id if accounts else None)
    )
    if pending_id is None:
        raise HTTPException(400, "no accounts are linked to this connection")

    return pending_id


def _resume_legacy(
    c: dbmod.DatabaseConnection,
    owner: tuple[int, ConnectionRow],
    body: SmsBody,
    creds: Callable[[ConnectionRow], JsonObject],
    accounts: list[LinkedAccount],
) -> SyncResponse | SyncStatusResponse:
    uid, row = owner
    cid = row.id
    pending_id = _pending_id(row, accounts)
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
    session = result.session or decrypt_connection(row.session_encrypted)
    ids = [a.id for a in accounts]
    after = ids.index(pending_id) + 1 if pending_id in ids else len(ids)
    remaining = accounts[after:]
    try:
        more, missed = _sync_accounts(
            SyncContext(c, row, creds(row), session, uid),
            remaining,
        )
    except SmsRequiredError as error:
        runtime.stage_checkpoint(c, row, error)
        c.commit()
        return SyncStatusResponse(
            status=ConnectionStatus.AWAITING_SMS,
            message=SMS_SENT,
            challenge=error.challenge,
        )
    except ConnectorError as e:
        _fail(c, row, e)
    results.extend(more)
    for t, n in missed.items():
        unmapped[t] = unmapped.get(t, 0) + n
    _mark_connected(c, cid)
    return _aggregate(results, unmapped)
