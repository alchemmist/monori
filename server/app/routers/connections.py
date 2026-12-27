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

import hashlib
import json
import logging
import os
import secrets
import threading
from collections import Counter
from collections.abc import Iterator
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic
from typing import Annotated, NoReturn
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import ConfigDict, Field, TypeAdapter
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.common import JsonObject
from monori.server.app import crypto, live, preview_storage, sync_lease, sync_schedule
from monori.server.app import db as dbmod
from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.card_routing import card_digits, card_routes
from monori.server.app.connectors import base as connectors
from monori.server.app.connectors.base import (
    ConnectorChallenge,
    ConnectorError,
    ConnectorInfo,
    PublicConnectorError,
    SmsRequiredError,
    SyncResult,
    SyncRow,
)
from monori.server.app.connectors.periods import PullPlan, SyncCapabilities
from monori.server.app.connectors.preview import PREVIEW_HEADERS, preview_cipher, preview_key
from monori.server.app.db_records import (
    RowTypeError,
    db_int,
    row_enum,
    row_int,
    row_optional_int,
    row_optional_str,
    row_str,
)
from monori.server.app.db_types import DatabaseRow
from monori.server.app.deps import conn
from monori.server.app.domain_types import ConnectionStatus, TransactionSource
from monori.server.app.fns import (
    FNS_CONFIRMATION_REQUIRED,
    FNS_PROCESSING_FAILED,
    FNS_SIGN_IN_EXPIRED,
    FNS_SYNC_FAILED,
    FNS_TIMEOUT,
)
from monori.server.app.importer import tx_hash
from monori.server.app.ingest import (
    DeliveryScope,
    PeriodDelta,
    commit_rows,
    drop_already_present,
    fill_missing_details,
    historical_day_counts,
    period_deltas,
    reserve_exact_rows,
)
from monori.server.app.routers import fns_receipts, manual_sync, sync_progress
from monori.server.app.sync_protocol import (
    AnswerKey,
    BatchAck,
    PeriodChallengeError,
    PeriodResult,
    Scope,
    StreamClose,
)
from monori.server.app.sync_runner import NoPendingLoginError, SyncRequest, get_runner
from monori.server.app.transfer_service import detect

router = APIRouter(prefix="/api/connections", tags=["connections"])

log = logging.getLogger(__name__)

RUN_HEADER = "X-Sync-Run-Id"
SMS_SENT = "A confirmation code was sent to your phone."
CODE_REJECTED = "The bank rejected the code — check it and try again."
SYNC_FAILED = "The bank sync could not be completed. Check the connection and try again."


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class ConnectionBody:
    """Represent ConnectionBody."""

    bank: str
    kind: str
    credentials: JsonObject
    pay_login_id: int | None = Field(default=None, alias="payLoginId")


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class SmsBody:
    """Represent SmsBody."""

    code: str
    challenge_id: UUID | None = Field(default=None, alias="challengeId")


@dataclass(slots=True)
class ConnectionRow:
    """Represent ConnectionRow."""

    id: int
    bank: str
    kind: str
    credentials_encrypted: bytes | memoryview | None
    session_encrypted: bytes | memoryview | None
    last_sync: str | None
    pending_account_id: int | None
    status: ConnectionStatus
    last_error: str | None
    created_at: str
    updated_at: str


@dataclass(slots=True)
class LinkedAccount:
    """Represent LinkedAccount."""

    id: int
    name: str
    bank_ref: str | None


@dataclass(slots=True)
class SyncContext:
    """Represent shared state for a connection sync."""

    connection: dbmod.DatabaseConnection
    row: ConnectionRow
    credentials: JsonObject
    session: JsonObject | None
    user_id: int
    scheduled: bool = False


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class AccountSyncSummary:
    """Represent AccountSyncSummary."""

    inserted: int
    skipped: int
    account_id: int = Field(serialization_alias="accountId")
    batch_id: int | None = Field(serialization_alias="batchId")
    date_from: str | None = Field(serialization_alias="dateFrom")
    date_to: str | None = Field(serialization_alias="dateTo")


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class UnmappedTail:
    """Represent UnmappedTail."""

    tail: str
    rows: int


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class SyncResponse:
    """Represent SyncResponse."""

    status: ConnectionStatus
    inserted: int
    skipped: int
    accounts: list[AccountSyncSummary]
    date_from: str | None = Field(serialization_alias="dateFrom")
    date_to: str | None = Field(serialization_alias="dateTo")
    unmapped_tails: list[UnmappedTail] = Field(serialization_alias="unmappedTails")
    receipts: fns_receipts.Report | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class SyncStatusResponse:
    """Represent SyncStatusResponse."""

    status: ConnectionStatus
    message: str | None = None
    challenge: ConnectorChallenge | None = None


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class ConnectionResponse:
    """Represent ConnectionResponse."""

    id: int
    bank: str
    kind: str
    status: ConnectionStatus
    last_sync: str | None = Field(serialization_alias="lastSync", validation_alias="lastSync")
    last_error: str | None = Field(serialization_alias="lastError", validation_alias="lastError")
    has_credentials: bool = Field(
        serialization_alias="hasCredentials", validation_alias="hasCredentials"
    )
    created_at: str = Field(serialization_alias="createdAt", validation_alias="createdAt")
    updated_at: str = Field(serialization_alias="updatedAt", validation_alias="updatedAt")


def _optional_blob(value: DatabaseRow, key: str) -> bytes | memoryview | None:
    raw = value[key]
    if raw is None:
        return None
    if isinstance(raw, (bytes, memoryview)):
        return raw
    message = f"SQL column {key!r} must be a blob, got {type(raw).__name__}"
    raise RowTypeError(message)


def _load(c: dbmod.DatabaseConnection, cid: int, uid: int) -> ConnectionRow:
    row = c.execute(
        "SELECT * FROM bank_connections WHERE id=? AND user_id=?",
        (cid, uid),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "unknown connection")
    return ConnectionRow(
        id=row_int(row, "id"),
        bank=row_str(row, "bank"),
        kind=row_str(row, "kind"),
        credentials_encrypted=_optional_blob(row, "credentials_encrypted"),
        session_encrypted=_optional_blob(row, "session_encrypted"),
        last_sync=row_optional_str(row, "last_sync"),
        pending_account_id=row_optional_int(row, "pending_account_id"),
        status=row_enum(row, "status", ConnectionStatus),
        last_error=row_optional_str(row, "last_error"),
        created_at=row_str(row, "created_at"),
        updated_at=row_str(row, "updated_at"),
    )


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


def _linked_accounts(c: dbmod.DatabaseConnection, cid: int, uid: int) -> list[LinkedAccount]:
    return [
        LinkedAccount(row_int(r, "id"), row_str(r, "name"), row_optional_str(r, "bank_ref"))
        for r in c.execute(
            "SELECT id, name, bank_ref FROM accounts"
            " WHERE connection_id=? AND user_id=? AND archived=0 ORDER BY sort, id",
            (cid, uid),
        )
    ]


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


def _selected_accounts(
    row: ConnectionRow, accounts: list[LinkedAccount], body: manual_sync.ManualBody | None
) -> list[LinkedAccount]:
    """
    Resolve a local account only within this owner's authenticated T-Bank connection.
    """
    if body is None or body.account_id is None:
        return accounts
    if row.bank != "tbank":
        raise HTTPException(422, "account selection unavailable")
    for account in accounts:
        if account.id == body.account_id:
            return [account]
    raise HTTPException(404, "linked account not found")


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


def _mark_error(c: dbmod.DatabaseConnection, cid: int, message: str) -> None:
    c.execute(
        "UPDATE bank_connections SET status='error', last_error=?, pending_account_id=NULL,"
        " updated_at=? WHERE id=?",
        (message, _now(), cid),
    )
    c.commit()


def _stage_checkpoint(c: dbmod.DatabaseConnection, row: ConnectionRow, error: Exception) -> None:
    if isinstance(error, ConnectorError | SmsRequiredError) and error.checkpoint:
        updated = c.execute(
            "UPDATE bank_connections SET session_encrypted=?, updated_at=?"
            " WHERE id=? AND credentials_encrypted=?",
            (crypto.encrypt(error.checkpoint), _now(), row.id, row.credentials_encrypted),
        )
        if updated.rowcount != 1:
            raise HTTPException(409, "credentials changed; restart sync")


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
    _stage_checkpoint(c, row, error)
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
    if default_account_id not in routes.currencies:
        msg = "The synced account is no longer active. Check the connection and retry."
        raise PublicConnectorError(msg)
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


def _legacy_delivery(
    c: dbmod.DatabaseConnection,
    uid: int,
    pending: list[tuple[int, SyncRow]],
    other_product: str | None,
    *,
    mirrored: bool,
) -> tuple[dict[int, list[SyncRow]], int]:
    """Keep the original routing decisions through both occurrence checks."""
    hashes = [tx_hash(target, item.date, item.amount, item.description) for target, item in pending]
    matched, reserved = reserve_exact_rows(c, uid, hashes, exclude_bank=other_product)
    remaining: dict[int, list[SyncRow]] = {}
    for i, (target, item) in enumerate(pending):
        if i not in matched:
            remaining.setdefault(target, []).append(item)
    redelivered = len(matched)
    routed: dict[int, list[SyncRow]] = {}
    for target, items in remaining.items():
        counts = historical_day_counts(
            c,
            uid,
            exclude_bank=other_product,
            scope=DeliveryScope(target, reserved, mirrored),
        )
        kept, dropped = drop_already_present(items, counts)
        if kept:
            routed[target] = kept
        redelivered += dropped
    return routed, redelivered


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
        pending = [(target, item) for target, items in routed.items() for item in items]
        if any(item.bank_operation for item in rows):
            fill_missing_details(c, pending, set(), source=(uid, row.id, account_id))
        other_product = {"split": "yandex_pay", "yandex_pay": "split"}.get(row.bank)
        routed, redelivered = _legacy_delivery(
            c, uid, pending, other_product, mirrored=len(routed) == 1 and not scoped
        )
        tails = Counter(card_digits(item.card)[-4:] for items in routed.values() for item in items)
        tails.pop("", None)
        unmapped = {tail: n for tail, n in tails.items() if tail in unmapped}
    routed.setdefault(account_id, [])
    deltas = period_deltas(c, routed, uid=uid, cid=row.id, source_id=account_id) if manual else {}
    summaries: list[AccountSyncSummary] = []
    for target_id, rows in sorted(routed.items(), key=lambda kv: kv[0] != account_id):
        cur = c.execute(
            "INSERT INTO import_batches (account_id, connection_id, source, created_at)"
            " VALUES (?, ?, ?, ?)",
            (
                target_id,
                row.id,
                "manual_period" if manual else "sync",
                _now(),
            ),
        )
        batch_id = cur.lastrowid
        inserted, skipped = commit_rows(
            c,
            target_id,
            deltas[target_id] if manual else PeriodDelta(rows, 0),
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
    session = getattr(result, "session", None)
    if session:
        c.execute(
            "UPDATE bank_connections SET session_encrypted=?, updated_at=? WHERE id=?",
            (crypto.encrypt(session), _now(), row.id),
        )

    detect(c, uid)
    return summaries, unmapped


def _mark_connected(c: dbmod.DatabaseConnection, cid: int, *, advance: bool = True) -> None:
    c.execute(
        "UPDATE bank_connections SET status='connected', last_sync=COALESCE(?, last_sync),"
        " last_error=NULL, pending_account_id=NULL, updated_at=? WHERE id=?",
        (_now() if advance else None, _now(), cid),
    )
    c.commit()


def _aggregate(
    results: list[AccountSyncSummary],
    unmapped: dict[str, int] | None = None,
) -> SyncResponse:
    dates_from = [r.date_from for r in results if r.date_from is not None]
    dates_to = [r.date_to for r in results if r.date_to is not None]
    return SyncResponse(
        status=ConnectionStatus.CONNECTED,
        inserted=sum(r.inserted for r in results),
        skipped=sum(r.skipped for r in results),
        accounts=results,
        date_from=min(dates_from) if dates_from else None,
        date_to=max(dates_to) if dates_to else None,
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
            result = get_runner().start(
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
                (acct.id, _now(), cid),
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
            source = _load(c, body.pay_login_id, uid)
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
            (uid, body.bank, body.kind, creds, session, _now(), _now()),
        )
        c.commit()
        connection_id = db_int(cur.lastrowid, "connection id")
        return _serialize_connection(_load(c, connection_id, uid))
    finally:
        c.close()


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class CredentialsPatch:
    """Represent CredentialsPatch."""

    credentials: JsonObject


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
        row = _load(c, cid, uid)
        _validate_credentials(row.bank, row.kind, body.credentials)
        _forget(uid, cid)
        get_runner().cancel(cid)
        c.execute("DELETE FROM sync_leases WHERE connection_id=?", (cid,))
        creds_dict = dict(body.credentials)
        if row.bank == "fns":
            c.execute("DELETE FROM sync_schedules WHERE connection_id=?", (cid,))
        else:
            creds_dict["code"] = f"{secrets.randbelow(10000):04d}"
        c.execute(
            "UPDATE bank_connections SET credentials_encrypted=?, session_encrypted=NULL,"
            " status='disconnected', updated_at=? WHERE id=?",
            (crypto.encrypt(creds_dict), _now(), cid),
        )
        c.commit()
        return _serialize_connection(_load(c, cid, uid))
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
        _load(c, cid, uid)
        _forget(uid, cid)
        get_runner().cancel(cid)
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
        with _manual_lock:
            dbmod.begin_write(c)
            row = _load(c, cid, uid)
            token = sync_lease.owner(c, cid)
            if (
                run_id is not None
                and not (
                    token is None
                    and (row.pending_account_id is not None or row.bank == "fns")
                    and _legacy_runs.get((uid, cid)) == run_id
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
                (_now(), cid),
            )
            c.commit()
            _forget(uid, cid)
        try:
            get_runner().cancel(cid)
        finally:
            sync_lease.release(c, cid, cancellation)
            c.commit()
        return {"cancelled": cid}
    finally:
        c.close()


@pydantic_dataclass(kw_only=True)
class ManualResponse(SyncResponse):
    """Include a separate outcome for each requested source."""

    periods: list[manual_sync.SourceResult]


@pydantic_dataclass(kw_only=True, config=ConfigDict(populate_by_name=True))
class ManualQuestion(SyncStatusResponse):
    """Expose only a rotating public challenge identifier."""

    challenge_id: UUID = Field(serialization_alias="challengeId")
    cancel_run_id: UUID = Field(exclude=True)


@dataclass(slots=True)
class _ManualRun:
    """Local continuation of a database-fenced manual attempt."""

    token: str = field(repr=False)
    deliveries: list[Scope]
    multi_window: bool
    bindings: tuple[tuple[int, str | None], ...]
    cards: dict[str, set[int]]
    generations: dict[int, str]
    intent: manual_sync.ManualBody
    results: list[AccountSyncSummary] = field(default_factory=list)
    unmapped: dict[str, int] = field(default_factory=dict)
    periods: list[manual_sync.SourceResult] = field(default_factory=list)
    question: ManualQuestion | None = field(default=None, repr=False)
    key: AnswerKey | None = None
    ack: BatchAck | None = None
    live_stream: UUID | None = None
    deadline: float | None = None

    def require_enabled(self) -> None:
        """Recheck rollout flags before returning a question or dispatching a window."""
        manual_sync.require_enabled(self.intent.period)
        if self.multi_window:
            manual_sync.require_windows(streaming=self.deliveries[0].stream_id is not None)


_manual_runs: dict[tuple[int, int], _ManualRun] = {}
_manual_lock = threading.RLock()
_legacy_active: set[tuple[int, int]] = set()
_legacy_runs: dict[tuple[int, int], UUID] = {}
_legacy_previews: dict[tuple[int, int], UUID] = {}


def _require_legacy_idle(identity: tuple[int, int], *, scheduled: bool = False) -> None:
    """Check under the registry lock; leave a busy schedule due for its next poll."""
    if identity in _legacy_active:
        if scheduled:
            raise sync_schedule.BusyError
        log.warning("bank_sync stage=connection_busy")
        raise HTTPException(
            409,
            "This bank login is already syncing. Wait for it to finish before retrying.",
        )


@contextmanager
def _legacy_dispatch(
    c: dbmod.DatabaseConnection,
    identity: tuple[int, int],
    response: Response,
    *,
    answer: bool,
    preview: UUID | None = None,
) -> Iterator[None]:
    """Reserve one legacy HTTP call without holding the registry lock across bank I/O."""
    uid, cid = identity
    with _manual_lock:
        _require_legacy_idle(identity)
        if sync_lease.owner(c, cid) is not None:
            detail = "challenge identifier required" if answer else "manual sync already active"
            raise HTTPException(409, detail)
        if not answer:
            _forget(uid, cid)
            if preview:
                _legacy_previews[identity] = preview
        response.headers[RUN_HEADER] = str(_legacy_runs.setdefault(identity, uuid4()))
        _legacy_active.add(identity)
    try:
        yield
    finally:
        with _manual_lock:
            _legacy_active.remove(identity)


def _bindings(accounts: list[LinkedAccount]) -> tuple[tuple[int, str | None], ...]:
    return tuple((account.id, account.bank_ref) for account in accounts)


def _forget(uid: int, cid: int) -> None:
    with _manual_lock:
        _manual_runs.pop((uid, cid), None)
        _legacy_runs.pop((uid, cid), None)
        _legacy_previews.pop((uid, cid), None)


def _generations(context: SyncContext) -> dict[int, str]:
    """Read active binding versions, excluding any invalidated since the claim."""
    return {
        row_int(item, "account_id"): row_str(item, "generation")
        for item in context.connection.execute(
            "SELECT account_id,generation FROM sync_sources WHERE user_id=? AND connection_id=?",
            (context.user_id, context.row.id),
        )
    }


def _fingerprint(ids: list[int], generations: dict[int, str], cards: dict[str, set[int]]) -> str:
    scope = (
        [generations[account] for account in ids],
        {tail: sorted(owners) for tail, owners in cards.items()},
    )
    return hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()


def _freeze_sources(
    context: SyncContext,
    accounts: list[LinkedAccount],
    caps: SyncCapabilities,
    choice: manual_sync.ManualBody,
) -> _ManualRun:
    """Allocate generations under the write lock, then release it before browser I/O."""
    c, uid, cid = context.connection, context.user_id, context.row.id
    dbmod.begin_write(c)
    current = _load(c, cid, uid)
    if (
        current.credentials_encrypted != context.row.credentials_encrypted
        or current.bank != context.row.bank
        or current.kind != context.row.kind
        or _bindings(_linked_accounts(c, cid, uid)) != _bindings(accounts)
    ):
        raise HTTPException(409, "connection changed; restart sync")
    token = sync_lease.claim(c, cid)
    context.session = crypto.decrypt(current.session_encrypted)
    generations = _generations(context)
    selected = _selected_accounts(current, accounts, choice)
    for account in selected:
        if account.id not in generations:
            generations[account.id] = str(uuid4())
            c.execute(
                "INSERT INTO sync_sources (account_id,user_id,connection_id,generation)"
                " VALUES (?,?,?,?)",
                (account.id, uid, cid, generations[account.id]),
            )
    cards = card_routes(c, uid).bindings
    ids = [account.id for account in selected]
    fingerprint = _fingerprint(ids, generations, cards)
    sources = manual_sync.Sources(uid, cid, ids, fingerprint)
    if context.scheduled:
        if (
            choice.key is None
            or not context.session
            or current.status != ConnectionStatus.CONNECTED
        ):
            raise HTTPException(409, "confirmation required")
        _require_schedule(current)
        sync_schedule.reserve(c, sources, choice.key, caps.timezone.key)
    elif (
        choice.key is not None
        and c.execute(
            "SELECT 1 FROM sync_schedules WHERE connection_id=? AND slot_key=?"
            " AND outcome='retry_wait'",
            (cid, str(choice.key)),
        ).fetchone()
        is not None
    ):
        raise HTTPException(409, "scheduled retry pending")
    choice.key = choice.key or uuid4()
    saved = manual_sync.resolve(c, sources, choice, caps)
    run = _ManualRun(
        token=token,
        deliveries=saved.deliveries(sources),
        multi_window=saved.parts is not None,
        bindings=_bindings(accounts),
        cards=cards,
        generations=generations,
        intent=choice,
    )
    _recover_request(context, run)
    if len(run.periods) < len(run.deliveries):
        sync_progress.start(c, sources, choice.key, run.token, _progress(run))
    c.commit()
    return run


def _recover_request(context: SyncContext, run: _ManualRun) -> None:
    """Recover only a contiguous committed prefix, never an old challenge or session."""
    for delivery in run.deliveries:
        receipt = _read_receipt(context, run, delivery)
        if receipt is None:
            break
        _record_receipt(run, receipt)


def _claim_manual(
    context: SyncContext, accounts: list[LinkedAccount], choice: manual_sync.ManualBody | SmsBody
) -> _ManualRun | ManualQuestion:
    owner = (context.user_id, context.row.id)
    with _manual_lock:
        c, cid = context.connection, context.row.id
        _require_legacy_idle(owner, scheduled=context.scheduled)
        now = monotonic()
        for identity, old in list(_manual_runs.items()):
            expired = old.deadline is not None and old.deadline <= now
            if expired or (identity == owner and sync_lease.owner(c, cid) != old.token):
                del _manual_runs[identity]
                if old.deadline is not None and old.key is not None:
                    get_runner().discard_question(identity[1], old.key)
        active = _manual_runs.get(owner)
        if isinstance(choice, manual_sync.ManualBody):
            caps = manual_sync.capabilities(
                choice, context.row.bank, context.row.kind, len(accounts)
            )
            if active is not None:
                if (
                    choice.key is not None
                    and active.intent == choice
                    and active.question is not None
                    and active.deadline is not None
                ):
                    active.require_enabled()
                    _check_current(context, active)
                    return active.question
                raise HTTPException(409, "manual sync already active")
            run = _freeze_sources(context, accounts, caps, choice)
            _legacy_runs.pop(owner, None)
            _legacy_previews.pop(owner, None)
            _manual_runs[owner] = run
            return run
        manual_sync.require_enabled()
        current = _manual_runs.get(owner)
        if (
            current is None
            or current.key is None
            or current.deadline is None
            or current.key.challenge_id != choice.challenge_id
        ):
            raise HTTPException(409, "no matching challenge")
        current.require_enabled()
        if (
            current.bindings != _bindings(accounts)
            or current.generations != _generations(context)
            or current.cards != card_routes(context.connection, context.user_id).bindings
            or context.row.pending_account_id != current.deliveries[len(current.periods)].account_id
            or context.row.status != ConnectionStatus.AWAITING_SMS
        ):
            del _manual_runs[owner]
            sync_lease.release(c, cid, current.token)
            c.commit()
            get_runner().discard_question(cid, current.key)
            raise HTTPException(409, "account mapping changed; restart sync")
        dbmod.begin_write(c)
        sync_lease.renew(c, cid, current.token)
        sync_progress.stage(c, current.token, "running")
        c.commit()
        current.question = None
        current.deadline = None
        return current


def _manual_pull(
    context: SyncContext,
    account: LinkedAccount,
    run: _ManualRun,
    choice: manual_sync.ManualBody | SmsBody,
    scope: Scope,
) -> SyncResult:
    row = context.row
    run.require_enabled()
    run.live_stream = scope.stream_id
    if isinstance(choice, SmsBody) and run.key is not None:
        key = run.key
        run.key = None
        return get_runner().resume(row.id, choice.code, key)
    if run.ack is not None:
        ack = run.ack
        run.ack = None
        return get_runner().next_batch(row.id, ack, scope)
    return get_runner().start(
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


@pydantic_dataclass
class _Receipt:
    """Public counters and batch identifiers only, never raw operations or sessions."""

    outcome: manual_sync.SourceResult
    summaries: list[AccountSyncSummary]
    missed: dict[str, int]


_RECEIPT = TypeAdapter(_Receipt)


def _progress(run: _ManualRun, receipt: _Receipt | None = None) -> sync_progress.Counters:
    periods = list(run.periods)
    results = list(run.results)
    if receipt is not None and receipt.outcome not in periods:
        periods.append(receipt.outcome)
        results.extend(receipt.summaries)
    state = "running"
    sources = {item.account_id for item in run.deliveries}
    remaining = {item.account_id for item in run.deliveries[len(periods) :]}
    if len(periods) == len(run.deliveries):
        state = "partial" if any(item.outcome == "partial" for item in periods) else "completed"
    return sync_progress.Counters(
        stage=state,
        windows=sync_progress.WindowProgress(
            total=len(run.deliveries), committed=len(periods), last=periods[-1] if periods else None
        )
        if run.multi_window
        else None,
        source_count=len(sources),
        committed_sources=len(sources - remaining),
        inserted=sum(item.inserted for item in results),
        skipped=sum(item.skipped for item in results),
    )


def _read_receipt(context: SyncContext, run: _ManualRun, delivery: Scope) -> _Receipt | None:
    c, row, uid = context.connection, context.row, context.user_id
    account_id = delivery.account_id
    attempt = str(delivery.attempt_id)
    snapshot = delivery.plan.snapshot_at.isoformat()
    generation = run.generations[account_id]
    saved = c.execute(
        """
        SELECT summary, generation, (
            SELECT COUNT(*) FROM sync_receipt_batches b WHERE b.attempt_id=s.attempt_id
        ) AS batch_count
        FROM sync_receipts s
        WHERE attempt_id=? AND user_id=? AND connection_id=? AND account_id=?
          AND snapshot_at=?
        """,
        (attempt, uid, row.id, account_id, snapshot),
    ).fetchone()
    if saved is not None:
        if row_optional_str(saved, "generation") != generation:
            raise HTTPException(409, "delivery source generation changed")
        receipt = _RECEIPT.validate_json(row_str(saved, "summary"))
        if row_int(saved, "batch_count") != len(receipt.summaries):
            raise HTTPException(409, "a committed sync batch was removed")
        requested = receipt.outcome.requested
        if receipt.outcome.account_id != account_id or requested.end != delivery.plan.period.end:
            raise HTTPException(409, "delivery period changed")
        if delivery.plan.period.start is None:
            observation = c.execute(
                """
                SELECT 1 FROM sync_coverage v
                JOIN sync_receipt_batches b ON b.batch_id=v.batch_id
                WHERE b.attempt_id=? AND v.user_id=? AND v.connection_id=? AND v.account_id=?
                  AND v.start_day=? AND v.end_day=? AND v.evidence='history_end' AND v.snapshot_at=?
                """,
                (
                    attempt,
                    uid,
                    row.id,
                    account_id,
                    str(requested.start),
                    requested.end.isoformat(),
                    snapshot,
                ),
            ).fetchone()
            if observation is None:
                raise HTTPException(409, "archive boundary no longer verified")
        elif requested != delivery.plan.period:
            raise HTTPException(409, "delivery period changed")
        return receipt
    return None


def _stage_delivery(
    context: SyncContext, run: _ManualRun, delivery: Scope, result: SyncResult
) -> _Receipt:
    """Replay or stage one window. The first batch always belongs to the source."""
    saved_receipt = _read_receipt(context, run, delivery)
    if saved_receipt is not None:
        return saved_receipt
    c, row, uid = context.connection, context.row, context.user_id
    account_id = delivery.account_id
    attempt = str(delivery.attempt_id)
    snapshot = delivery.plan.snapshot_at.isoformat()
    generation = run.generations[account_id]
    outcome = manual_sync.checked_result(result, delivery.plan, account_id)
    if delivery.stream_id is not None and outcome.outcome == "partial":
        msg = "Unverified stream delivery"
        raise ConnectorError(msg)
    summaries, missed = _finish_account(
        context, account_id, result, scoped=run.intent.account_id is not None
    )
    receipt = _Receipt(outcome, summaries, missed)
    c.execute(
        "INSERT INTO sync_receipts (attempt_id,user_id,connection_id,account_id,"
        "snapshot_at,summary,generation)"
        " VALUES (?,?,?,?,?,?,?)",
        (
            attempt,
            uid,
            row.id,
            account_id,
            snapshot,
            _RECEIPT.dump_json(receipt).decode(),
            generation,
        ),
    )
    for summary in summaries:
        c.execute(
            "INSERT INTO sync_receipt_batches (batch_id,attempt_id) VALUES (?,?)",
            (summary.batch_id, attempt),
        )
    if isinstance(result, PeriodResult) and outcome.outcome != "partial":
        c.execute(
            "INSERT INTO sync_coverage (batch_id,user_id,connection_id,account_id,"
            "start_day,end_day,snapshot_at,evidence) VALUES (?,?,?,?,?,?,?,?)",
            (
                summaries[0].batch_id,
                uid,
                row.id,
                account_id,
                str(outcome.requested.start),
                outcome.requested.end.isoformat(),
                snapshot,
                result.batch.evidence,
            ),
        )
    return receipt


def _apply_manual(
    context: SyncContext, run: _ManualRun, delivery: Scope, result: SyncResult
) -> None:
    """Commit all destinations and the source observation together, after browser I/O."""
    c = context.connection
    dbmod.begin_write(c)
    try:
        _check_current(context, run)
        receipt = _stage_delivery(context, run, delivery, result)
        sync_lease.renew(c, context.row.id, run.token)
        sync_progress.checkpoint(c, run.token, _progress(run, receipt))
        if delivery == run.deliveries[-1]:
            c.execute(
                "UPDATE bank_connections SET status='connected', last_error=NULL,"
                " pending_account_id=NULL, updated_at=? WHERE id=?",
                (_now(), context.row.id),
            )
        c.commit()
    except Exception:
        c.rollback()
        raise
    _record_receipt(run, receipt)
    context.session = result.session or context.session


def _record_receipt(run: _ManualRun, receipt: _Receipt) -> None:
    if receipt.outcome in run.periods:
        return
    run.periods.append(receipt.outcome)
    run.results.extend(receipt.summaries)
    for tail, count in receipt.missed.items():
        run.unmapped[tail] = run.unmapped.get(tail, 0) + count


def _park_question(
    context: SyncContext, run: _ManualRun, account: LinkedAccount, error: PeriodChallengeError
) -> ManualQuestion:
    c, cid = context.connection, context.row.id
    with _manual_lock:
        dbmod.begin_write(c)
        try:
            _check_current(context, run)
            c.execute(
                "UPDATE bank_connections SET status='awaiting_sms',"
                " pending_account_id=?, updated_at=? WHERE id=?",
                (account.id, _now(), cid),
            )
            _stage_checkpoint(c, context.row, error)
            sync_lease.renew(c, cid, run.token)
            sync_progress.stage(c, run.token, "awaiting_user")
            run_id = _accepted(context, run).run_id
            c.commit()
        except HTTPException:
            c.rollback()
            get_runner().discard_question(cid, error.key)
            raise
        run.key = error.key
        run.deadline = monotonic() + sync_lease.TTL
        run.question = ManualQuestion(
            status=ConnectionStatus.AWAITING_SMS,
            message=SMS_SENT,
            challenge=error.challenge,
            challenge_id=error.key.challenge_id,
            cancel_run_id=run_id,
        )
        return run.question


def _commit_window(
    context: SyncContext, run: _ManualRun, delivery: Scope, result: SyncResult
) -> None:
    """Never release an ACK before ledger, coverage, receipt and progress commit."""
    with _manual_lock:
        _apply_manual(context, run, delivery, result)
    if delivery.stream_id is None:
        return
    if delivery.following:
        run.ack = delivery.ack()
    else:
        close = StreamClose(stream_id=delivery.stream_id, final_attempt=delivery.attempt_id)
        get_runner().close_stream(context.row.id, close)
        run.live_stream = None


_slots = threading.BoundedSemaphore(4)


def _background(
    row: ConnectionRow,
    session: JsonObject | None,
    accounts: list[LinkedAccount],
    run: _ManualRun,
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
        _slots.release()
        live.publish(run.deliveries[0].user_id)


def _accepted(context: SyncContext, run: _ManualRun) -> sync_progress.Progress:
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
    if background and not _slots.acquire(blocking=False):
        raise HTTPException(503, "background sync capacity exhausted")
    dispatched = False
    try:
        run = _claim_manual(context, accounts, choice)
        if isinstance(run, ManualQuestion):
            response.headers[RUN_HEADER] = str(run.cancel_run_id)
            return run
        if not background or len(run.periods) == len(run.deliveries):
            result = _execute_manual(context, accounts, choice, run)
            if isinstance(result, ManualQuestion):
                response.headers[RUN_HEADER] = str(result.cancel_run_id)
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
            with _manual_lock:
                if _manual_runs.get((uid, cid)) is run:
                    _forget(uid, cid)
                sync_lease.release(c, cid, run.token)
                c.commit()
            raise
        dispatched = True
        response.status_code = 202
        return progress
    finally:
        if background and not dispatched:
            _slots.release()


def _execute_manual(
    context: SyncContext,
    accounts: list[LinkedAccount],
    choice: manual_sync.ManualBody | SmsBody,
    run: _ManualRun,
) -> ManualResponse | ManualQuestion:
    c, row, uid = context.connection, context.row, context.user_id
    cid = row.id
    parked = False
    try:
        linked = {account.id: account for account in accounts}
        for delivery in run.deliveries[len(run.periods) :]:
            account = linked[delivery.account_id]
            with _manual_lock:
                _check_current(context, run)
            try:
                with sync_lease.heartbeat(cid, run.token):
                    result = _manual_pull(context, account, run, choice, delivery)
            except PeriodChallengeError as error:
                question = _park_question(context, run, account, error)
                parked = True
                return question
            _commit_window(context, run, delivery, result)
        with _manual_lock:
            _check_current(context, run)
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
        with _manual_lock:
            dbmod.begin_write(c)
            _check_current(context, run)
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
        with _manual_lock:
            abandoned = None if parked else run.live_stream
            if not parked:
                if _manual_runs.get((uid, cid)) is run:
                    _forget(uid, cid)
                c.rollback()
                sync_lease.release(c, cid, run.token)
                c.commit()
        if abandoned is not None:
            get_runner().close_stream(cid, StreamClose(stream_id=abandoned))


def _check_current(context: SyncContext, run: _ManualRun) -> None:
    uid, cid = context.user_id, context.row.id
    if (
        _manual_runs.get((uid, cid)) is not run
        or sync_lease.owner(context.connection, cid) != run.token
        or run.generations != _generations(context)
        or _bindings(_linked_accounts(context.connection, cid, uid)) != run.bindings
        or run.cards != card_routes(context.connection, uid).bindings
    ):
        raise HTTPException(409, "sync cancelled or account mapping changed")


def _preview_owner(uid: int, cid: int) -> UUID:
    with _manual_lock, closing(conn()) as c:
        run = _manual_runs.get((uid, cid))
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
        legacy = _legacy_runs.get((uid, cid))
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
    started = monotonic()
    with _manual_lock:
        owner = _preview_owner(user.id, cid)
        supplied = request.headers.get(RUN_HEADER)
        if supplied != str(owner):
            identity = (user.id, cid)
            run = _manual_runs.get(identity)
            key = run.intent.key if run else _legacy_previews.get(identity)
            if not key or supplied != f"request:{key}":
                raise HTTPException(409, "Browser run changed")
    dispatched = monotonic()
    image = get_runner().preview(cid)
    captured = monotonic()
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
        (monotonic() - captured) * 1000,
    )
    return Response(image, media_type="image/png", headers=PREVIEW_HEADERS)


@router.get("/{cid}/sync/progress")
def sync_status(
    cid: int, user: Annotated[AuthenticatedUser, Depends(current_user)]
) -> sync_progress.Progress | None:
    """Return the most recently started manual run owned by the caller."""
    c = conn()
    try:
        _load(c, cid, user.id)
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
        row = _load(c, cid, user.id)
        body = sync_progress.intent(c, user.id, cid, run_id)
        accounts = _linked_accounts(c, cid, user.id)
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
        row = _load(c, cid, user.id)
        accounts = _linked_accounts(c, cid, user.id)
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
        row = _load(c, cid, uid)
        if row.bank == "fns":
            with _manual_lock:
                plan = _fns_plan(c, uid, row, body, background=background) if body else None
                dispatch.enter_context(_legacy_dispatch(c, (uid, cid), response, answer=False))
            return _sync_fns(c, uid, row, manual=plan)
        accounts = _linked_accounts(c, cid, uid)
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
            row = _load(c, cid, uid)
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
            _legacy_dispatch(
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
            _stage_checkpoint(c, row, error)
            c.commit()
            return SyncStatusResponse(
                status=ConnectionStatus.AWAITING_SMS,
                message=SMS_SENT,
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
        row = _load(c, cid, uid)
        if row.bank == "fns":
            dispatch.enter_context(_legacy_dispatch(c, (uid, cid), response, answer=True))
            return _sync_fns(c, uid, row, manual=body)
        accounts = _linked_accounts(c, cid, uid)
        if body.challenge_id is not None:
            return _manual_sync(
                SyncContext(c, row, _creds(row), crypto.decrypt(row.session_encrypted), uid),
                accounts,
                body,
                response,
                background=background,
            )
        dispatch.enter_context(_legacy_dispatch(c, (uid, cid), response, answer=True))
        pending_id = (
            row.pending_account_id
            if row.pending_account_id is not None
            else (accounts[0].id if accounts else None)
        )
        if pending_id is None:
            raise HTTPException(400, "no accounts are linked to this connection")
        try:
            result = get_runner().resume(cid, body.code)
            context = SyncContext(c, row, {}, None, uid)
            results, unmapped = _finish_account(context, pending_id, result)
        except NoPendingLoginError as e:
            raise HTTPException(409, "no login awaiting a code") from e
        except SmsRequiredError as error:
            _stage_checkpoint(c, row, error)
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
            _stage_checkpoint(c, row, error)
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


def _creds(row: ConnectionRow) -> JsonObject:
    creds = crypto.decrypt(row.credentials_encrypted)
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
    if _load(c, row.id, uid) != row:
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
        result = get_runner().resume(row.id, manual.code)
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
    return get_runner().start(request), manual is None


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
    if isinstance(manual, SmsBody) and (
        manual.challenge_id is not None or row.status != ConnectionStatus.AWAITING_SMS
    ):
        log.warning("bank=fns stage=resume error=no_pending_login")
        raise HTTPException(409, FNS_SIGN_IN_EXPIRED)
    context = SyncContext(
        c, row, _creds(row), crypto.decrypt(row.session_encrypted), uid, scheduled=slot is not None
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
        log.warning("bank=fns stage=resume error=no_pending_login")
        dbmod.begin_write(c)
        sync_lease.renew(c, cid, token)
        _mark_error(c, cid, FNS_SIGN_IN_EXPIRED)
        raise HTTPException(409, FNS_SIGN_IN_EXPIRED) from error
    except SmsRequiredError as challenge:
        dbmod.begin_write(c)
        sync_lease.renew(c, cid, token)
        _stage_checkpoint(c, row, challenge)
        if slot is not None:
            outcome = "confirmation_required"
            _mark_error(c, cid, FNS_CONFIRMATION_REQUIRED)
            get_runner().cancel(cid)
            raise HTTPException(409, "confirmation required") from challenge
        c.execute(
            "UPDATE bank_connections SET status='awaiting_sms',last_error=NULL,updated_at=?"
            " WHERE id=?",
            (_now(), cid),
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
        if isinstance(error, PublicConnectorError) and str(error) == FNS_CONFIRMATION_REQUIRED:
            outcome = "confirmation_required"
        _fail(c, row, error)
    finally:
        c.rollback()
        dbmod.begin_write(c)
        if slot is not None:
            sync_schedule.finish(c, slot, outcome, claimed=True)
        sync_lease.release(c, cid, token)
        c.commit()


def _require_schedule(row: ConnectionRow) -> None:
    if not sync_schedule.enabled():
        raise HTTPException(409, "scheduled sync disabled")
    if not connectors.get_connector_class(row.bank, row.kind).scheduled_session:
        raise HTTPException(409, "connector requires manual sync")


@router.get("/{cid}/sync/schedule")
def get_schedule(
    cid: int, user: Annotated[AuthenticatedUser, Depends(current_user)]
) -> sync_schedule.Schedule | None:
    """Return only the caller's schedule."""
    with closing(conn()) as c:
        _load(c, cid, user.id)
        return sync_schedule.read(c, user.id, cid)


@router.delete("/{cid}/sync/schedule", status_code=204)
def delete_schedule(
    cid: int, user: Annotated[AuthenticatedUser, Depends(current_user)]
) -> Response:
    """Revoke future runs, including rearming by a late completion."""
    with closing(conn()) as c:
        dbmod.begin_write(c)
        _load(c, cid, user.id)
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
        row = _load(c, cid, uid)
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
        accounts = _linked_accounts(c, cid, uid)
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
        bindings = _fingerprint(ids, _generations(context), card_routes(c, uid).bindings)
        sync_schedule.save(
            c, manual_sync.Sources(uid, cid, ids, bindings), caps.timezone.key, interval.hours
        )
        result = sync_schedule.read(c, uid, cid)
        c.commit()
        return result


def schedule_tick() -> None:
    """Dispatch at most one due incremental request, without login credentials."""
    if not sync_schedule.enabled() or not _slots.acquire(blocking=False):
        return
    try:
        with closing(conn()) as c:
            due = sync_schedule.due(c)
            if due is not None:
                _scheduled_pull(c, *due)
    finally:
        _slots.release()


def _scheduled_pull(c: dbmod.DatabaseConnection, uid: int, cid: int, key: UUID) -> None:
    intent = manual_sync.ManualBody(period=manual_sync.Incremental(kind="incremental"))
    intent.key = key
    claimed = False
    outcome = "failed"
    try:
        row = _load(c, cid, uid)
        if row.bank == "fns":
            _sync_fns(c, uid, row, slot=key)
            return
        accounts = _linked_accounts(c, cid, uid)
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
