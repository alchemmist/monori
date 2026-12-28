# Copyright (c) 2026
"""Coordinate sync ownership, run identities and session invalidation."""

import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic
from uuid import UUID, uuid4

from fastapi import HTTPException, Response

from monori.server.app import crypto, sync_lease, sync_schedule
from monori.server.app import db as dbmod
from monori.server.app.card_routing import card_routes
from monori.server.app.connectors.base import (
    ConnectorError,
    SmsRequiredError,
)
from monori.server.app.db_records import (
    RowTypeError,
    row_enum,
    row_int,
    row_optional_int,
    row_optional_str,
    row_str,
)
from monori.server.app.db_types import DatabaseRow
from monori.server.app.domain_types import ConnectionStatus
from monori.server.app.routers import manual_sync
from monori.server.app.routers.connection_context import ConnectionRow, LinkedAccount, SyncContext
from monori.server.app.routers.connections_models import (
    AccountSyncSummary,
    ManualQuestion,
)
from monori.server.app.sync_protocol import (
    AnswerKey,
    BatchAck,
    Scope,
    StreamClose,
)
from monori.server.app.sync_runner import get_runner

log = logging.getLogger("monori.server.app.routers.connections")

__all__ = ["get_runner", "monotonic"]


RUN_HEADER = "X-Sync-Run-Id"


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")


def optional_blob(value: DatabaseRow, key: str) -> bytes | memoryview | None:
    raw = value[key]
    if raw is None:
        return None
    if isinstance(raw, (bytes, memoryview)):
        return raw
    message = f"SQL column {key!r} must be a blob, got {type(raw).__name__}"
    raise RowTypeError(message)


def load(c: dbmod.DatabaseConnection, cid: int, uid: int) -> ConnectionRow:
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
        credentials_encrypted=optional_blob(row, "credentials_encrypted"),
        session_encrypted=optional_blob(row, "session_encrypted"),
        last_sync=row_optional_str(row, "last_sync"),
        pending_account_id=row_optional_int(row, "pending_account_id"),
        status=row_enum(row, "status", ConnectionStatus),
        last_error=row_optional_str(row, "last_error"),
        created_at=row_str(row, "created_at"),
        updated_at=row_str(row, "updated_at"),
    )


def linked_accounts(c: dbmod.DatabaseConnection, cid: int, uid: int) -> list[LinkedAccount]:
    return [
        LinkedAccount(row_int(r, "id"), row_str(r, "name"), row_optional_str(r, "bank_ref"))
        for r in c.execute(
            "SELECT id, name, bank_ref FROM accounts"
            " WHERE connection_id=? AND user_id=? AND archived=0 ORDER BY sort, id",
            (cid, uid),
        )
    ]


def stage_checkpoint(c: dbmod.DatabaseConnection, row: ConnectionRow, error: Exception) -> None:
    if isinstance(error, ConnectorError | SmsRequiredError) and error.checkpoint:
        updated = c.execute(
            "UPDATE bank_connections SET session_encrypted=?, updated_at=?"
            " WHERE id=? AND credentials_encrypted=?",
            (crypto.encrypt(error.checkpoint), now(), row.id, row.credentials_encrypted),
        )
        if updated.rowcount != 1:
            raise HTTPException(409, "credentials changed; restart sync")


@dataclass(slots=True)
class ManualRun:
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


manual_runs: dict[tuple[int, int], ManualRun] = {}


manual_lock = threading.RLock()


legacy_active: set[tuple[int, int]] = set()


legacy_runs: dict[tuple[int, int], UUID] = {}


legacy_previews: dict[tuple[int, int], UUID] = {}


def require_legacy_idle(identity: tuple[int, int], *, scheduled: bool = False) -> None:
    """Check under the registry lock; leave a busy schedule due for its next poll."""
    if identity in legacy_active:
        if scheduled:
            raise sync_schedule.BusyError
        log.warning("bank_sync stage=connection_busy")
        raise HTTPException(
            409,
            "This bank login is already syncing. Wait for it to finish before retrying.",
        )


@contextmanager
def legacy_dispatch(
    c: dbmod.DatabaseConnection,
    identity: tuple[int, int],
    response: Response,
    *,
    answer: bool,
    preview: UUID | None = None,
) -> Iterator[None]:
    """Reserve one legacy HTTP call without holding the registry lock across bank I/O."""
    uid, cid = identity
    with manual_lock:
        require_legacy_idle(identity)
        if sync_lease.owner(c, cid) is not None:
            detail = "challenge identifier required" if answer else "manual sync already active"
            raise HTTPException(409, detail)
        if not answer:
            forget(uid, cid)
            if preview:
                legacy_previews[identity] = preview
        response.headers[RUN_HEADER] = str(legacy_runs.setdefault(identity, uuid4()))
        legacy_active.add(identity)
    try:
        yield
    finally:
        with manual_lock:
            legacy_active.remove(identity)


def bindings(accounts: list[LinkedAccount]) -> tuple[tuple[int, str | None], ...]:
    return tuple((account.id, account.bank_ref) for account in accounts)


def forget(uid: int, cid: int) -> None:
    with manual_lock:
        manual_runs.pop((uid, cid), None)
        legacy_runs.pop((uid, cid), None)
        legacy_previews.pop((uid, cid), None)


def generations(context: SyncContext) -> dict[int, str]:
    """Read active binding versions, excluding any invalidated since the claim."""
    return {
        row_int(item, "account_id"): row_str(item, "generation")
        for item in context.connection.execute(
            "SELECT account_id,generation FROM sync_sources WHERE user_id=? AND connection_id=?",
            (context.user_id, context.row.id),
        )
    }


slots = threading.BoundedSemaphore(4)


def check_current(context: SyncContext, run: ManualRun) -> None:
    uid, cid = context.user_id, context.row.id
    if (
        manual_runs.get((uid, cid)) is not run
        or sync_lease.owner(context.connection, cid) != run.token
        or run.generations != generations(context)
        or bindings(linked_accounts(context.connection, cid, uid)) != run.bindings
        or run.cards != card_routes(context.connection, uid).bindings
    ):
        raise HTTPException(409, "sync cancelled or account mapping changed")


def release_run(context: SyncContext, run: ManualRun, *, parked: bool) -> None:
    """
    Release a completed sync, preserving parked challenges.
    """
    c, uid, cid = context.connection, context.user_id, context.row.id
    with manual_lock:
        abandoned = None if parked else run.live_stream
        if not parked:
            if manual_runs.get((uid, cid)) is run:
                forget(uid, cid)
            c.rollback()
            sync_lease.release(c, cid, run.token)
            c.commit()
    if abandoned is not None:
        get_runner().close_stream(cid, StreamClose(stream_id=abandoned))


def progress_stage(run: ManualRun, periods: list[manual_sync.SourceResult]) -> str:
    """
    Describe the active stage of a manual sync.
    """
    state = "running"
    if len(periods) == len(run.deliveries):
        state = "partial" if any(item.outcome == "partial" for item in periods) else "completed"

    return state
