# Copyright (c) 2026
"""Persist source-level progress without storing credentials or challenge answers."""

from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import Field, TypeAdapter
from pydantic.dataclasses import dataclass

from monori.server.app import sync_lease
from monori.server.app.db_records import row_int, row_optional_str, row_str
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.routers.manual_sync import ManualBody, RequestPlan, SourceResult, Sources


@dataclass(kw_only=True)
class WindowProgress:
    """Track committed windows separately from source completion and verified coverage."""

    total: int
    committed: int
    last: SourceResult | None


_WINDOWS = TypeAdapter(WindowProgress)


@dataclass(kw_only=True)
class Counters:
    """Report committed counters, never inferred bank history coverage."""

    stage: str
    source_count: int = Field(serialization_alias="sourceCount")
    committed_sources: int = Field(serialization_alias="committedSources")
    inserted: int
    skipped: int
    windows: WindowProgress | None = Field(default=None, exclude_if=lambda value: value is None)

    def checkpoint(self) -> str | None:
        """Encode only the last committed range and counters."""
        return _WINDOWS.dump_json(self.windows).decode() if self.windows is not None else None


@dataclass(kw_only=True)
class Progress(Counters):
    """Include a stable public identifier independent of the private lease."""

    run_id: UUID = Field(serialization_alias="runId")


def start(
    c: DatabaseConnection, sources: Sources, key: UUID, token: str, progress: Counters
) -> None:
    """Order attempts under the claim lock, preserving the public ID across retries."""
    uid, cid = sources.uid, sources.cid
    c.execute(
        """
        INSERT INTO sync_runs (
            run_id, user_id, connection_id, request_key, lease_token, stage, source_count,
            committed_sources, inserted, skipped, window_progress, ordinal
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, (
            SELECT COALESCE(MAX(ordinal),0)+1 FROM sync_runs WHERE user_id=? AND connection_id=?
        ))
        ON CONFLICT (user_id, connection_id, request_key) DO UPDATE SET
            lease_token=excluded.lease_token, stage=excluded.stage, ordinal=excluded.ordinal,
            committed_sources=excluded.committed_sources, inserted=excluded.inserted,
            skipped=excluded.skipped, window_progress=excluded.window_progress
        """,
        (
            str(uuid4()),
            uid,
            cid,
            str(key),
            token,
            progress.stage,
            progress.source_count,
            progress.committed_sources,
            progress.inserted,
            progress.skipped,
            progress.checkpoint(),
            uid,
            cid,
        ),
    )


def stage(c: DatabaseConnection, token: str, state: str) -> None:
    """Stage a transition in the same transaction as the connection state."""
    c.execute(
        "UPDATE sync_runs SET stage=? WHERE lease_token=? AND stage IN ('running','awaiting_user')",
        (state, token),
    )


def checkpoint(c: DatabaseConnection, token: str, progress: Counters) -> None:
    """Use absolute totals so a lost acknowledgement cannot double the counters."""
    result = c.execute(
        "UPDATE sync_runs SET stage=?,committed_sources=?,inserted=?,skipped=?,"
        " window_progress=? WHERE lease_token=?",
        (
            progress.stage,
            progress.committed_sources,
            progress.inserted,
            progress.skipped,
            progress.checkpoint(),
            token,
        ),
    )
    if result.rowcount != 1:
        raise HTTPException(409, "sync journal no longer matches the attempt")


def latest(c: DatabaseConnection, uid: int, cid: int) -> Progress | None:
    """Derive interruption from the same snapshot as the journal without a watchdog."""
    row = c.execute(
        """
        SELECT r.*, l.token AS live_token, s.outcome AS scheduled
        FROM sync_runs r
        LEFT JOIN sync_schedules s ON s.connection_id=r.connection_id
            AND s.user_id=r.user_id AND s.slot_key=r.request_key
        LEFT JOIN sync_leases l ON l.connection_id=r.connection_id
            AND l.token=r.lease_token AND l.expires_at>?
        WHERE r.user_id=? AND r.connection_id=?
        ORDER BY r.ordinal DESC LIMIT 1
        """,
        (sync_lease.database_time(c), uid, cid),
    ).fetchone()
    if row is None:
        return None
    state = row_str(row, "stage")
    if state == "failed" and row_optional_str(row, "scheduled") == "retry_wait":
        state = "retry_wait"
    if state in {"running", "awaiting_user"} and row["live_token"] is None:
        state = "interrupted"
    windows = row_optional_str(row, "window_progress")
    return Progress(
        windows=_WINDOWS.validate_json(windows) if windows is not None else None,
        run_id=UUID(row_str(row, "run_id")),
        stage=state,
        source_count=row_int(row, "source_count"),
        committed_sources=row_int(row, "committed_sources"),
        inserted=row_int(row, "inserted"),
        skipped=row_int(row, "skipped"),
    )


def intent(c: DatabaseConnection, uid: int, cid: int, run_id: UUID) -> ManualBody:
    """Recover original intent; normal sync revalidates scope and all receipts."""
    row = c.execute(
        """
        SELECT r.request_key, q.request_plan
        FROM sync_runs r JOIN sync_requests q USING (user_id, connection_id, request_key)
        WHERE r.user_id=? AND r.connection_id=? AND r.run_id=?
        """,
        (uid, cid, str(run_id)),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "sync run not found")
    plan = TypeAdapter(RequestPlan).validate_json(row_str(row, "request_plan"))
    body = ManualBody(period=plan.period)
    body.account_id = plan.account_id
    body.key = UUID(row_str(row, "request_key"))
    return body
