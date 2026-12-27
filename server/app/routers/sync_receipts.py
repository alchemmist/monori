# Copyright (c) 2026
"""Record idempotent multi-window deliveries and recover committed progress."""

from fastapi import HTTPException
from pydantic import TypeAdapter
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.server.app import db as dbmod
from monori.server.app import sync_lease
from monori.server.app.connectors.base import (
    ConnectorError,
    SyncResult,
)
from monori.server.app.db_records import (
    row_int,
    row_optional_str,
    row_str,
)
from monori.server.app.routers import manual_sync, sync_progress
from monori.server.app.routers import sync_runtime as runtime
from monori.server.app.routers.connection_context import SyncContext
from monori.server.app.routers.connection_delivery import (
    _finish_account,
)
from monori.server.app.routers.connections_models import (
    AccountSyncSummary,
)
from monori.server.app.sync_protocol import (
    PeriodResult,
    Scope,
)


def _recover_request(context: SyncContext, run: runtime.ManualRun) -> None:
    """Recover only a contiguous committed prefix, never an old challenge or session."""
    for delivery in run.deliveries:
        receipt = _read_receipt(context, run, delivery)
        if receipt is None:
            break
        _record_receipt(run, receipt)


@pydantic_dataclass
class _Receipt:
    """Public counters and batch identifiers only, never raw operations or sessions."""

    outcome: manual_sync.SourceResult
    summaries: list[AccountSyncSummary]
    missed: dict[str, int]


_RECEIPT = TypeAdapter(_Receipt)


def _progress(run: runtime.ManualRun, receipt: _Receipt | None = None) -> sync_progress.Counters:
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


def _read_receipt(context: SyncContext, run: runtime.ManualRun, delivery: Scope) -> _Receipt | None:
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
    context: SyncContext, run: runtime.ManualRun, delivery: Scope, result: SyncResult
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


def apply_manual(
    context: SyncContext, run: runtime.ManualRun, delivery: Scope, result: SyncResult
) -> None:
    """Commit all destinations and the source observation together, after browser I/O."""
    c = context.connection
    dbmod.begin_write(c)
    try:
        runtime.check_current(context, run)
        receipt = _stage_delivery(context, run, delivery, result)
        sync_lease.renew(c, context.row.id, run.token)
        sync_progress.checkpoint(c, run.token, _progress(run, receipt))
        if delivery == run.deliveries[-1]:
            c.execute(
                "UPDATE bank_connections SET status='connected', last_error=NULL,"
                " pending_account_id=NULL, updated_at=? WHERE id=?",
                (runtime.now(), context.row.id),
            )
        c.commit()
    except Exception:
        c.rollback()
        raise
    _record_receipt(run, receipt)
    context.session = result.session or context.session


def _record_receipt(run: runtime.ManualRun, receipt: _Receipt) -> None:
    if receipt.outcome in run.periods:
        return
    run.periods.append(receipt.outcome)
    run.results.extend(receipt.summaries)
    for tail, count in receipt.missed.items():
        run.unmapped[tail] = run.unmapped.get(tail, 0) + count
