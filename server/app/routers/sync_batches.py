# Copyright (c) 2026
"""Route bank rows, persist per-account batches and combine result ranges."""

from datetime import UTC, datetime

from monori.server.app import db as dbmod
from monori.server.app.card_routing import CardRoutes, card_digits, card_routes
from monori.server.app.connectors.base import (
    PublicConnectorError,
    SyncRow,
)
from monori.server.app.domain_types import ConnectionStatus, TransactionSource
from monori.server.app.ingest import (
    PeriodDelta,
    commit_rows,
)
from monori.server.app.routers.connection_context import SyncContext
from monori.server.app.routers.connections_models import (
    AccountSyncSummary,
    SyncResponse,
    UnmappedTail,
)


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")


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
                _now(),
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


def _require_active(default_account_id: int, routes: CardRoutes) -> None:

    if default_account_id not in routes.currencies:
        msg = "The synced account is no longer active. Check the connection and retry."
        raise PublicConnectorError(msg)


def _date_limits(results: list[AccountSyncSummary]) -> tuple[str | None, str | None]:

    dates_from = [r.date_from for r in results if r.date_from is not None]
    dates_to = [r.date_to for r in results if r.date_to is not None]

    return min(dates_from, default=None), max(dates_to, default=None)
