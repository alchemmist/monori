# Copyright (c) 2026
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, date, datetime, timedelta
from typing import override
from zoneinfo import ZoneInfo

import pytest
from pydantic import TypeAdapter

from monori.server.app.connectors.base import SyncRow
from monori.server.app.connectors.periods import (
    PeriodConnector,
    Preset,
    PullPlan,
    SyncBatch,
    SyncCapabilities,
    SyncPeriod,
    UnsupportedPeriodError,
)

NOW = datetime(2024, 2, 29, 21, 30, tzinfo=UTC)
ZONE = ZoneInfo("Europe/Moscow")
RANGE = SyncCapabilities(timezone=ZONE, selection="range", history="unknown", resume="window")
FEED = SyncCapabilities(
    timezone=ZONE, selection="newest_first", history="verified_end", resume="replay"
)


@pytest.mark.parametrize(
    ("choice", "start", "end"),
    [
        ("last_7_days", "2024-02-24", "2024-03-01"),
        ("last_30_days", "2024-02-01", "2024-03-01"),
        ("this_month", "2024-03-01", "2024-03-01"),
        ("last_month", "2024-02-01", "2024-02-29"),
        ("last_3_months", "2024-01-01", "2024-03-01"),
        ("this_year", "2024-01-01", "2024-03-01"),
    ],
)
def test_local_presets(choice: Preset, start: str, end: str) -> None:
    plan = PullPlan.resolve(choice, NOW, RANGE)
    assert plan.period == SyncPeriod(start=date.fromisoformat(start), end=date.fromisoformat(end))


def test_resume_after_midnight_uses_original_snapshot() -> None:
    before = NOW - timedelta(hours=1)
    assert PullPlan.resolve("this_year", before, RANGE).period.start == date(2024, 1, 1)
    plan = PullPlan.resolve("this_month", before, RANGE)
    resumed = TypeAdapter(PullPlan).validate_json(TypeAdapter(PullPlan).dump_json(plan))
    assert resumed == plan
    assert resumed.period.end == date(2024, 2, 29)
    assert PullPlan.resolve("this_month", NOW, RANGE).period.end == date(2024, 3, 1)
    with pytest.raises(FrozenInstanceError):
        plan.period = resumed.period


@pytest.mark.parametrize(("day", "hours"), [(date(2024, 3, 10), 23), (date(2024, 11, 3), 25)])
def test_midnights_span_dst(day: date, hours: int) -> None:
    start, end = SyncPeriod(start=day, end=day).utc_bounds(ZoneInfo("America/New_York"))
    assert start is not None
    assert end - start == timedelta(hours=hours)
    assert start.tzinfo is end.tzinfo is UTC


@pytest.mark.parametrize("days", [1, 2, 3, 7, 30])
@pytest.mark.parametrize("start", [date(2023, 12, 29), date(2024, 2, 24)])
def test_windows_cover_every_day_once(days: int, start: date) -> None:
    caps = SyncCapabilities(
        timezone=ZONE, selection="range", history="limited", resume="window", max_window_days=days
    )
    expected = [start + timedelta(days=i) for i in range(7)]
    plan = PullPlan.resolve(SyncPeriod(start=start, end=expected[-1]), NOW, caps)
    actual = []
    for window in plan.windows():
        assert window.start is not None
        length = (window.end - window.start).days + 1
        assert 1 <= length <= days
        actual.extend(window.start + timedelta(days=i) for i in range(length))
    assert actual == expected


@pytest.mark.parametrize(
    "payload",
    [
        '{"start":"2023-02-29","end":"2024-01-01"}',
        '{"start":"2024-03-01","end":"2024-02-29"}',
        '{"start":"2024-03-01","end":"2024-03-02"}',
        '{"start":null,"end":"2024-01-01"}',
    ],
)
def test_invalid_custom_before_pull(payload: str) -> None:
    with pytest.raises(ValueError, match=r"validation error|Custom periods"):
        PullPlan.resolve(TypeAdapter(SyncPeriod).validate_json(payload), NOW, RANGE)


def test_reject_unsupported_plans() -> None:
    with pytest.raises(UnsupportedPeriodError, match="Unsupported"):
        PullPlan.resolve("all_available", NOW, RANGE)
    with pytest.raises(ValueError, match="aware"):
        PullPlan.resolve("last_month", NOW.replace(tzinfo=None), RANGE)
    with pytest.raises(ValueError, match="Window"):
        SyncCapabilities(
            timezone=ZONE,
            selection="newest_first",
            history="unknown",
            resume="replay",
            max_window_days=7,
        )
    with pytest.raises(ValueError, match="Cursor"):
        SyncCapabilities(timezone=ZONE, selection="range", history="limited", resume="cursor")
    with pytest.raises(ValueError, match="greater than"):
        SyncCapabilities(
            timezone=ZONE, selection="range", history="limited", resume="window", max_window_days=0
        )


def _row(day: str) -> SyncRow:
    return SyncRow(day + "T12:00:00", -100, "Cafe", "", "", "")


class FixtureConnector(PeriodConnector):
    """Synthetic IDs distinguish page overlap from identical purchases."""

    pages = (
        ((1, "2024-03-01"), (2, "2024-02-29")),
        ((2, "2024-02-29"), (3, "2024-02-29"), (4, "2024-02-28")),
        ((5, "2024-02-27"),),
    )

    def __init__(self) -> None:
        self.pages_read = 0

    @override
    def pull(self, plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        if plan.capabilities.selection == "range":
            selected = {
                key: day
                for page in self.pages
                for key, day in page
                if window.contains(date.fromisoformat(day))
            }
            return SyncBatch(
                window=window, rows=tuple(map(_row, selected.values())), evidence="export"
            )
        rows: dict[int, SyncRow] = {}
        for page in self.pages:
            self.pages_read += 1
            for key, day in page:
                current = date.fromisoformat(day)
                if window.start and current < window.start:
                    return SyncBatch(
                        window=window, rows=tuple(rows.values()), evidence="crossed_start"
                    )
                if window.contains(current):
                    rows[key] = _row(day)
        return SyncBatch(window=window, rows=tuple(rows.values()), evidence="history_end")


@pytest.mark.parametrize("caps", [RANGE, FEED])
def test_single_day_overlap_and_replay(caps: SyncCapabilities) -> None:
    day = date(2024, 2, 29)
    plan = PullPlan.resolve(SyncPeriod(start=day, end=day), NOW, caps)
    connector = FixtureConnector()
    result = connector.pull(plan, plan.period)
    assert result.status == "complete"
    assert result.verified == plan.period
    assert result.rows == (_row("2024-02-29"), _row("2024-02-29"))
    assert connector.pages_read == (2 if caps == FEED else 0)
    assert FixtureConnector().pull(plan, plan.period) == result


def test_history_needs_terminal_evidence() -> None:
    plan = PullPlan.resolve("all_available", NOW, FEED)
    result = FixtureConnector().pull(plan, plan.period)
    assert result.status == "complete"
    assert len(result.rows) == 5
    assert SyncBatch(window=plan.period, rows=(), evidence="export").status == "partial"
    assert SyncBatch(window=plan.period, rows=(), evidence="retention_limit").status == "partial"
    assert SyncBatch(window=plan.period, rows=(), evidence="history_end").status == "empty"


def test_batch_safety() -> None:
    window = PullPlan.resolve("this_month", NOW, RANGE).period
    assert SyncBatch(window=window, rows=()).status == "partial"
    assert SyncBatch(window=window, rows=(), evidence="empty").status == "empty"
    batch = SyncBatch(window=window, rows=(), next_cursor=b"private")
    assert batch.status == "partial"
    assert batch.verified is None
    with pytest.raises(ValueError, match="Continuation"):
        SyncBatch(window=window, rows=(), evidence="export", next_cursor=b"more")
    assert "private" not in repr(batch) + TypeAdapter(SyncBatch).dump_json(batch).decode()
    with pytest.raises(ValueError, match="outside"):
        SyncBatch(window=window, rows=(_row("2024-02-29"),))
    with pytest.raises(ValueError, match="contradicts"):
        SyncBatch(window=window, rows=(_row("2024-03-01"),), evidence="empty")


def test_finite_source_limit_cannot_be_used_as_history_start() -> None:
    caps = SyncCapabilities(
        timezone=ZONE,
        selection="range",
        history="verified_end",
        resume="window",
        max_window_days=30,
    )
    with pytest.raises(UnsupportedPeriodError):
        PullPlan.resolve("all_available", NOW, caps)


def test_cursor_source_does_not_split_or_certify_unfinished_page() -> None:
    caps = SyncCapabilities(
        timezone=ZONE, selection="cursor", history="verified_end", resume="cursor"
    )
    plan = PullPlan.resolve("last_7_days", NOW, caps)
    assert list(plan.windows()) == [plan.period]
    batch = SyncBatch(
        window=plan.period, rows=(_row("2024-02-29"),), next_cursor=b"more", sequence=2
    )
    adapter = TypeAdapter(SyncBatch)
    assert adapter.validate_json(adapter.dump_json(batch)).status == "partial"
    with pytest.raises(ValueError, match="greater than or equal"):
        SyncBatch(window=plan.period, rows=(), sequence=0)


def test_restored_plan_rejects_end_after_snapshot() -> None:
    with pytest.raises(ValueError, match="future end"):
        PullPlan(
            period=SyncPeriod(start=date(2024, 3, 1), end=date(2024, 3, 2)),
            snapshot_at=NOW,
            capabilities=RANGE,
        )


@pytest.mark.parametrize("choice", ["incremental", "unknown"])
def test_unknown_choice_never_defaults_to_open_history(choice: Preset) -> None:
    with pytest.raises(ValueError, match=r"^Unknown sync preset$"):
        PullPlan.resolve(choice, NOW, RANGE)


def test_verified_feed_with_finite_stream_steps_cannot_dispatch_open_history() -> None:
    caps = SyncCapabilities(
        timezone=ZONE,
        selection="newest_first",
        history="verified_end",
        resume="replay",
        stream_days=7,
    )
    with pytest.raises(UnsupportedPeriodError):
        PullPlan.resolve("all_available", NOW, caps)


def test_archive_dates_require_an_open_terminal_batch() -> None:
    window = PullPlan.resolve("all_available", NOW, FEED).period
    boundary = date(2024, 2, 1)
    batch = SyncBatch(
        window=window, rows=(_row("2024-02-29"),), evidence="history_end", archive_start=boundary
    )
    assert batch.verified == SyncPeriod(start=boundary, end=window.end)
    assert replace(batch, archive_start=None).verified is None
    with pytest.raises(ValueError, match="terminal evidence"):
        replace(batch, evidence="retention_limit")
    with pytest.raises(ValueError, match="terminal evidence"):
        replace(batch, window=batch.verified)
    with pytest.raises(ValueError, match="outside"):
        replace(batch, rows=(_row("2024-01-31"),))
    with pytest.raises(ValueError, match="Reversed"):
        replace(batch, archive_start=window.end + timedelta(days=1))


@pytest.mark.parametrize(
    "caps",
    [
        RANGE,
        replace(FEED, history="limited"),
        replace(FEED, stream_days=7),
        replace(RANGE, history="verified_end", max_window_days=31),
    ],
)
def test_archive_capability_rejects_unsupported_source(caps: SyncCapabilities) -> None:
    with pytest.raises(ValueError, match="single verified history pull"):
        replace(caps, archive_boundary=True)


def test_calendar_partitions_preserve_dates_in_both_directions() -> None:
    """Compare forward and newest-first plans with an independent list of calendar days."""
    for size in range(1, 33):
        days = [NOW.date() - timedelta(days=i) for i in reversed(range(size))]
        period = SyncPeriod(start=days[0], end=days[-1])
        for limit in range(1, size + 2):
            plan = PullPlan.resolve(period, NOW, replace(RANGE, max_window_days=limit))
            feed = PullPlan.resolve(period, NOW, replace(FEED, stream_days=limit))
            for windows in (list(plan.windows()), list(reversed(list(feed.stream_windows())))):
                observed = []
                for window in windows:
                    assert window.start is not None
                    length = (window.end - window.start).days + 1
                    assert 1 <= length <= limit
                    observed.extend(window.start + timedelta(days=i) for i in range(length))
                assert observed == days


def test_stream_partition_requires_replayable_feed_with_step() -> None:
    with pytest.raises(ValueError, match="replayable newest-first"):
        replace(RANGE, stream_days=2)
    plan = PullPlan.resolve("last_7_days", NOW, FEED)
    with pytest.raises(
        UnsupportedPeriodError, match=r"^Streaming requires a finite calendar period$"
    ):
        list(plan.stream_windows())
