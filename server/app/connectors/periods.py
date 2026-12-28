# Copyright (c) 2026
"""Calendar planning and single-window connector contract, independent of transport."""

from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal, Protocol, Self
from zoneinfo import ZoneInfo

from pydantic import ConfigDict, Field, model_validator
from pydantic.dataclasses import dataclass

from monori.server.app.connectors.base import SyncRow

DAY = timedelta(days=1)
type Preset = Literal[
    "last_7_days",
    "last_30_days",
    "this_month",
    "last_month",
    "last_3_months",
    "this_year",
    "all_available",
]


@dataclass(frozen=True, config=ConfigDict(strict=True, extra="forbid"))
class SyncPeriod:
    """Inclusive bank-local dates; only all-available requests have no start."""

    start: date | None
    end: date

    @model_validator(mode="after")
    def ordered(self) -> Self:
        """Reject reversed ranges before dispatch."""
        if self.start is not None and self.start > self.end:
            msg = "Reversed sync period"
            raise ValueError(msg)
        return self

    def contains(self, day: date) -> bool:
        """Include both boundary days."""
        return (self.start is None or day >= self.start) and day <= self.end

    def utc_bounds(self, zone: ZoneInfo) -> tuple[datetime | None, datetime]:
        """Convert local midnights independently to half-open UTC bounds."""

        def midnight(day: date) -> datetime:
            return datetime.combine(day, time.min, zone).astimezone(UTC)

        return midnight(self.start) if self.start else None, midnight(self.end + DAY)


@dataclass(frozen=True, config=ConfigDict(strict=True, extra="forbid"))
class SyncCapabilities:
    """Declare source behavior, not evidence for any individual pull."""

    timezone: ZoneInfo
    selection: Literal["range", "newest_first", "cursor"]
    history: Literal["verified_end", "limited", "unknown"]
    resume: Literal["window", "cursor", "replay"]
    max_window_days: int | None = Field(default=None, gt=0)
    stream_days: int | None = Field(default=None, gt=0, exclude_if=lambda value: value is None)
    archive_boundary: bool = Field(default=False, exclude_if=lambda value: not value)

    def _validate_planning(self) -> None:

        if self.archive_boundary and (
            self.history != "verified_end" or self.max_window_days or self.stream_days
        ):
            msg = "Archive boundaries require a single verified history pull"
            raise ValueError(msg)
        if self.selection != "range" and (self.max_window_days or self.resume == "window"):
            msg = "Window planning requires range selection"
            raise ValueError(msg)

    @model_validator(mode="after")
    def compatible(self) -> Self:
        """
        Do not split a feed that cannot seek to a date.
        """
        self._validate_planning()
        if self.stream_days and (self.selection != "newest_first" or self.resume != "replay"):
            msg = "Streaming requires a replayable newest-first source"
            raise ValueError(msg)
        if self.resume == "cursor" and self.selection != "cursor":
            msg = "Cursor resume requires cursor selection"
            raise ValueError(msg)
        return self


class UnsupportedPeriodError(Exception):
    """The source cannot honor the requested scope; do not silently narrow it."""


def _resolve(choice: Preset | SyncPeriod, today: date) -> SyncPeriod:
    if isinstance(choice, SyncPeriod):
        if choice.start is None or choice.end > today:
            msg = "Custom periods require two non-future dates"
            raise ValueError(msg)
        return choice
    month = today.replace(day=1)
    previous = (month - DAY).replace(day=1)
    if choice == "last_month":
        return SyncPeriod(start=previous, end=month - DAY)
    starts: dict[str, date | None] = {
        "last_7_days": today - 6 * DAY,
        "last_30_days": today - 29 * DAY,
        "this_month": month,
        "last_3_months": (previous - DAY).replace(day=1),
        "this_year": today.replace(month=1, day=1),
        "all_available": None,
    }
    if choice not in starts:
        msg = "Unknown sync preset"
        raise ValueError(msg)
    return SyncPeriod(start=starts[choice], end=today)


@dataclass(frozen=True, config=ConfigDict(strict=True, extra="forbid"))
class PullPlan:
    """Freeze one source's calendar and limits before authentication."""

    period: SyncPeriod
    snapshot_at: datetime
    capabilities: SyncCapabilities

    @classmethod
    def resolve(
        cls, choice: Preset | SyncPeriod, snapshot: datetime, capabilities: SyncCapabilities
    ) -> Self:
        """Resolve an explicit choice without reading the machine clock."""
        if snapshot.utcoffset() is None:
            msg = "Snapshot must be timezone aware"
            raise ValueError(msg)
        today = snapshot.astimezone(capabilities.timezone).date()
        return cls(
            period=_resolve(choice, today),
            snapshot_at=snapshot.astimezone(UTC),
            capabilities=capabilities,
        )

    @model_validator(mode="after")
    def valid_snapshot(self) -> Self:
        """Validate even plans restored without resolving a preset."""
        if (
            self.snapshot_at.utcoffset() != timedelta(0)
            or self.period.end > self.snapshot_at.astimezone(self.capabilities.timezone).date()
        ):
            msg = "Invalid UTC snapshot or future end"
            raise ValueError(msg)
        if self.period.start is None and (
            self.capabilities.history != "verified_end"
            or self.capabilities.max_window_days is not None
            or self.capabilities.stream_days is not None
        ):
            msg = "Unsupported open history"
            raise UnsupportedPeriodError(msg)
        return self

    def stream_windows(self) -> Iterator[SyncPeriod]:
        """Partition a finite replayable feed newest first without cutting a calendar day."""
        start = self.period.start
        limit = self.capabilities.stream_days
        if start is None or limit is None:
            msg = "Streaming requires a finite calendar period"
            raise UnsupportedPeriodError(msg)
        end = self.period.end
        while True:
            lower = end - min(limit - 1, (end - start).days) * DAY
            yield SyncPeriod(start=lower, end=end)
            if lower == start:
                return
            end = lower - DAY

    def windows(self) -> Iterator[SyncPeriod]:
        """Yield disjoint chronological windows without materializing history."""
        limit = self.capabilities.max_window_days
        start = self.period.start
        if limit is None or start is None:
            yield self.period
            return
        while start <= self.period.end:
            end = start + min(limit - 1, (self.period.end - start).days) * DAY
            yield SyncPeriod(start=start, end=end)
            if end == self.period.end:
                return
            start = end + DAY


@dataclass(frozen=True, config=ConfigDict(strict=True, extra="forbid"))
class SyncBatch:
    """One bounded result; evidence applies to the whole requested window."""

    window: SyncPeriod
    rows: tuple[SyncRow, ...] = Field(repr=False)
    evidence: (
        Literal["export", "empty", "crossed_start", "history_end", "retention_limit"] | None
    ) = None
    sequence: int = Field(default=1, ge=1)
    next_cursor: bytes | None = Field(default=None, repr=False, exclude=True)
    archive_start: date | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        """Reject contradictory evidence and out-of-window rows."""
        if self.next_cursor is not None and self.evidence is not None:
            msg = "Continuation cannot certify a whole window"
            raise ValueError(msg)
        if self.evidence == "empty" and self.rows:
            msg = "Empty evidence contradicts rows"
            raise ValueError(msg)
        bounds = self.window
        if self.archive_start is not None:
            if self.window.start is not None or self.evidence != "history_end":
                msg = "Archive start requires terminal evidence on an open pull"
                raise ValueError(msg)
            bounds = SyncPeriod(start=self.archive_start, end=self.window.end)
        if any(not bounds.contains(date.fromisoformat(row.date[:10])) for row in self.rows):
            msg = "Row outside requested window"
            raise ValueError(msg)
        return self

    @property
    def status(self) -> Literal["complete", "empty", "partial"]:
        """Never infer completion from row count alone."""
        if self.evidence in (None, "retention_limit"):
            return "partial"
        if self.window.start is None and self.evidence != "history_end":
            return "partial"
        return "complete" if self.rows else "empty"

    @property
    def verified(self) -> SyncPeriod | None:
        """Only a fully evidenced finite window can advance interval coverage."""
        if self.archive_start is not None:
            return SyncPeriod(start=self.archive_start, end=self.window.end)
        if self.window.start is None or self.status == "partial":
            return None
        return self.window


class PeriodConnector(Protocol):
    """Parallel entry point; legacy sync(since) does not certify coverage."""

    def pull(self, plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        """Read one window in the adapter's own execution context."""
        ...
