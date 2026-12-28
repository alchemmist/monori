# Copyright (c) 2026
"""Manage bank credentials, connection settings and cancellation."""

import os
import secrets
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request

from monori.common import JsonObject
from monori.server.app import crypto, sync_lease, sync_schedule
from monori.server.app import db as dbmod
from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.connectors import base as connectors
from monori.server.app.connectors.base import (
    ConnectorError,
    ConnectorInfo,
)
from monori.server.app.connectors.preview import preview_cipher
from monori.server.app.db_records import (
    db_int,
)
from monori.server.app.deps import conn
from monori.server.app.routers import manual_sync, sync_progress
from monori.server.app.routers import sync_runtime as runtime
from monori.server.app.routers.connection_context import ConnectionRow
from monori.server.app.routers.connection_fns import _creds
from monori.server.app.routers.connections_models import (
    ConnectionBody,
    ConnectionResponse,
    CredentialsPatch,
)


def require_connection_owner(request: Request) -> None:
    """Protect manual sync, resume, credential changes and nested schedule routes."""
    if request.method != "GET" and not sync_schedule.owns_connections():
        raise HTTPException(403, "Manage bank connections and run sync in Production")


router = APIRouter(
    prefix="/api/connections",
    tags=["connections"],
    dependencies=[Depends(require_connection_owner)],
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


@router.get("/available")
def available(_user: Annotated[AuthenticatedUser, Depends(current_user)]) -> list[ConnectorInfo]:
    """Handle available."""
    if not sync_schedule.owns_connections():
        return []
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
    if user.email == os.environ.get("MONORI_REVIEWER_EMAIL"):
        raise HTTPException(403, "External connections are disabled for the preview reviewer")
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
