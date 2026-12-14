# Copyright (c) 2026
"""Verified calendar observations. A union is for planning, never a freshness claim."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from monori.server.app.connectors.periods import DAY, SyncPeriod
from monori.server.app.db_records import row_str
from monori.server.app.db_types import DatabaseConnection


def _start(period: SyncPeriod) -> date:
    if period.start is None:
        msg = "Coverage requires a finite interval"
        raise ValueError(msg)
    return period.start


def merge(periods: Iterable[SyncPeriod]) -> list[SyncPeriod]:
    """Union overlapping and adjacent inclusive ranges without filling holes."""
    merged: list[SyncPeriod] = []
    for period in sorted(periods, key=_start):
        if merged and _start(period) - merged[-1].end <= DAY:
            last = merged[-1]
            merged[-1] = SyncPeriod(start=last.start, end=max(last.end, period.end))
        else:
            merged.append(period)
    return merged


def covered(c: DatabaseConnection, uid: int, cid: int, account_id: int) -> list[SyncPeriod]:
    """Read only this owner's source, not destinations of routed transactions."""
    rows = c.execute(
        "SELECT start_day,end_day FROM sync_coverage WHERE user_id=?"
        " AND connection_id=? AND account_id=?",
        (uid, cid, account_id),
    )
    return merge(
        SyncPeriod(
            start=date.fromisoformat(row_str(r, "start_day")),
            end=date.fromisoformat(row_str(r, "end_day")),
        )
        for r in rows
    )


def gaps(horizon: SyncPeriod, periods: Iterable[SyncPeriod]) -> list[SyncPeriod]:
    """Subtract observations from a user-selected horizon, never from explicit re-fetches."""
    cursor = _start(horizon)
    missing = []
    for span in merge(periods):
        start = _start(span)
        if start > horizon.end:
            break
        if start > cursor:
            missing.append(SyncPeriod(start=cursor, end=start - DAY))
        if span.end >= horizon.end:
            return missing
        cursor = max(cursor, span.end + DAY)
    missing.append(SyncPeriod(start=cursor, end=horizon.end))
    return missing


def refresh(
    horizon: SyncPeriod, periods: Iterable[SyncPeriod], *, overlap_days: int
) -> SyncPeriod | None:
    """Refresh from the continuous prefix of an explicitly maintained horizon through today."""
    start = _start(horizon)
    if overlap_days < 1:
        msg = "Refresh must revisit at least the last verified day"
        raise ValueError(msg)
    for span in merge(periods):
        if span.contains(start):
            end = min(span.end, horizon.end)
            rewind = min((end - start).days, overlap_days - 1)
            return SyncPeriod(start=end - rewind * DAY, end=horizon.end)
    return None


@dataclass(frozen=True, slots=True)
class SourceHistory:
    """Keep the chosen refresh horizon separate from isolated historical reads."""

    baseline: date | None
    intervals: list[SyncPeriod]


def history(
    c: DatabaseConnection, uid: int, cid: int, account_id: int, zone: ZoneInfo
) -> SourceHistory:
    """Anchor at the first verified read through its snapshot day on this binding."""
    rows = c.execute(
        """
        SELECT v.start_day, v.end_day, v.snapshot_at
        FROM sync_coverage v
        JOIN sync_sources s ON s.user_id=v.user_id AND s.connection_id=v.connection_id
            AND s.account_id=v.account_id
        JOIN sync_receipt_batches b ON b.batch_id=v.batch_id
        JOIN sync_receipts r ON r.attempt_id=b.attempt_id AND r.generation=s.generation
        WHERE v.user_id=? AND v.connection_id=? AND v.account_id=?
        ORDER BY v.batch_id
        """,
        (uid, cid, account_id),
    )
    baseline = None
    intervals = []
    for row in rows:
        start = date.fromisoformat(row_str(row, "start_day"))
        end = date.fromisoformat(row_str(row, "end_day"))
        snapshot = datetime.fromisoformat(row_str(row, "snapshot_at"))
        if baseline is None and end == snapshot.astimezone(zone).date():
            baseline = start
        intervals.append(SyncPeriod(start=start, end=end))
    return SourceHistory(baseline, intervals)
