from monori.server.app import db as dbmod
from monori.server.app.routers.connection_context import ConnectionRow

# Copyright (c) 2026
"""Manage scheduled pulls and validate source fingerprints."""

from contextlib import closing
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response

from monori.server.app import crypto, sync_lease, sync_schedule
from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.card_routing import card_routes
from monori.server.app.deps import conn
from monori.server.app.domain_types import ConnectionStatus
from monori.server.app.routers import manual_sync
from monori.server.app.routers import sync_runtime as runtime
from monori.server.app.routers.connection_context import SyncContext
from monori.server.app.routers.connection_fns import _fns_source
from monori.server.app.routers.sync_claims import (
    _fingerprint,
    _require_account_refs,
    _require_schedule,
)

router = APIRouter()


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
            return _save_fns_schedule(c, uid, row, interval)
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


def _save_fns_schedule(
    c: dbmod.DatabaseConnection, uid: int, row: ConnectionRow, interval: sync_schedule.Interval
) -> sync_schedule.Schedule | None:
    cid = row.id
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
