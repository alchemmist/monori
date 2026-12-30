# Copyright (c) 2026
"""Public period selection and the final pre-import boundary."""

import os
from dataclasses import field
from datetime import UTC, date, datetime
from itertools import islice
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import HTTPException, Request
from pydantic import ConfigDict, Field, TypeAdapter, ValidationError, field_validator
from pydantic.dataclasses import dataclass

from monori.server.app import sync_coverage
from monori.server.app.connectors import base
from monori.server.app.connectors.periods import PullPlan, SyncCapabilities, SyncPeriod
from monori.server.app.db_records import row_str
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.sync_protocol import PeriodResult, Scope, StreamStep


@dataclass(config=ConfigDict(extra="forbid", strict=True))
class Custom:
    """Both bounds are mandatory, calendar-only dates."""

    kind: Literal["custom"]
    start: date
    end: date


@dataclass(config=ConfigDict(extra="forbid", strict=True))
class Preset:
    """Calendar presets never imply an open archive request."""

    kind: Literal["preset"]
    value: Literal[
        "last_7_days", "last_30_days", "this_month", "last_month", "last_3_months", "this_year"
    ]


@dataclass(config=ConfigDict(extra="forbid", strict=True))
class Incremental:
    """Revisit the tail of verified current history."""

    kind: Literal["incremental"]


@dataclass(config=ConfigDict(extra="forbid", strict=True))
class NextGap:
    """Request the earliest missing window per account within a finite horizon."""

    kind: Literal["next_gap"]
    start: date
    end: date


@dataclass(config=ConfigDict(extra="forbid", strict=True))
class AllAvailable:
    """The lower bound must come from the authenticated source, never the caller."""

    kind: Literal["all_available"]


type Selection = Annotated[
    Custom | Preset | Incremental | NextGap | AllAvailable, Field(discriminator="kind")
]


@dataclass(config=ConfigDict(extra="forbid", strict=True))
class ManualBody:
    """Accept intent, never a caller-provided snapshot or coverage claim."""

    period: Selection
    account_id: int | None = Field(default=None, validation_alias="accountId", gt=0)
    key: UUID | None = field(default=None, init=False)

    @field_validator("account_id")
    @classmethod
    def _no_null_scope(cls, value: int | None) -> int:
        if value is None:
            msg = "omit accountId for a connection-wide request"
            raise ValueError(msg)
        return value


_BODY = TypeAdapter(ManualBody)
_UUID_VERSION = 4


async def selection(request: Request) -> ManualBody | None:
    """Only an absent body selects legacy behavior; never echo invalid input."""
    raw = await request.body()
    if not raw:
        return None
    try:
        body = _BODY.validate_json(raw)
    except ValidationError:
        raise HTTPException(422, "invalid sync period") from None

    keys = request.headers.getlist("Idempotency-Key")
    if keys:
        try:
            key = UUID(keys[0])
        except ValueError:
            raise HTTPException(422, "invalid idempotency key") from None
        if len(keys) != 1 or key.version != _UUID_VERSION or str(key) != keys[0].lower():
            raise HTTPException(422, "invalid idempotency key")
        body.key = key
    return body


@dataclass(config=ConfigDict(extra="forbid"))
class RequestPlan:
    """Bind the original calendar and per-source attempts to one HTTP intent."""

    period: Selection
    plan: PullPlan
    bindings: str
    attempts: list[UUID]
    windows: list[SyncPeriod | None] | None = None
    parts: list[SyncPeriod] | None = Field(default=None, exclude_if=lambda value: value is None)
    account_id: int | None = Field(default=None, exclude_if=lambda value: value is None)

    def deliveries(self, sources: "Sources") -> list[Scope]:
        """Expand persisted attempts without re-splitting dates after a restart."""
        plans = self.plans(sources.ids)
        if self.parts is None:
            return [
                Scope(
                    user_id=sources.uid, account_id=account, attempt_id=attempt, plan=plans[account]
                )
                for account, attempt in zip(sources.ids, self.attempts, strict=True)
                if account in plans
            ]
        streaming = self.plan.capabilities.stream_days is not None
        require_windows(streaming=streaming)
        if streaming:
            return self._stream_scopes(sources)
        windows = [
            PullPlan.resolve(part, self.plan.snapshot_at, self.plan.capabilities)
            for part in self.parts
        ]
        selected = ((account, window) for account in plans for window in windows)
        return [
            Scope(user_id=sources.uid, account_id=account, attempt_id=attempt, plan=window)
            for (account, window), attempt in zip(selected, self.attempts, strict=True)
        ]

    def _stream_scopes(self, sources: "Sources") -> list[Scope]:
        """Keep receipt IDs stable but mint a fresh generation for each reopened feed."""
        attempts = iter(self.attempts)
        deliveries = []
        for account in sources.ids:
            generation = uuid4()
            steps = [
                StreamStep(attempt_id=next(attempts), period=part) for part in self.parts or ()
            ]
            for index, step in enumerate(steps):
                plan = PullPlan.resolve(step.period, self.plan.snapshot_at, self.plan.capabilities)
                deliveries.append(
                    Scope(
                        user_id=sources.uid,
                        account_id=account,
                        attempt_id=step.attempt_id,
                        plan=plan,
                        stream_id=generation,
                        following=tuple(steps[index + 1 :]),
                    )
                )
        return deliveries

    def plans(self, ids: list[int]) -> dict[int, PullPlan]:
        """Expand a frozen request, including revision 0027 shared-window records."""
        if self.windows is None:
            return dict.fromkeys(ids, self.plan)
        return {
            account: PullPlan.resolve(window, self.plan.snapshot_at, self.plan.capabilities)
            for account, window in zip(ids, self.windows, strict=True)
            if window is not None
        }


_REQUEST = TypeAdapter(RequestPlan)


@dataclass
class Sources:
    """The owner and ordered accounts checked under the writer lock."""

    uid: int
    cid: int
    ids: list[int]
    bindings: str


def resolve(
    c: DatabaseConnection, sources: Sources, body: ManualBody, caps: SyncCapabilities
) -> RequestPlan:
    """Replay before planning: a successful read can itself change the next window."""
    if body.key is None:
        return _plan(c, sources, body.period, caps)
    identity = (sources.uid, sources.cid, str(body.key))
    saved = c.execute(
        "SELECT request_plan FROM sync_requests WHERE user_id=? AND connection_id=?"
        " AND request_key=?",
        identity,
    ).fetchone()
    if saved is not None:
        original = _REQUEST.validate_json(row_str(saved, "request_plan"))
        if (
            original.account_id != body.account_id
            or original.period != body.period
            or original.bindings != sources.bindings
            or original.plan.capabilities != caps
        ):
            raise HTTPException(409, "sync request no longer matches the original scope")
        return original
    request = _plan(c, sources, body.period, caps)
    request.account_id = body.account_id
    c.execute(
        "INSERT INTO sync_requests (user_id,connection_id,request_key,request_plan)"
        " VALUES (?,?,?,?)",
        (*identity, _REQUEST.dump_json(request).decode()),
    )
    return request


def advertise(info: base.ConnectorInfo) -> None:
    """Offer bank-local periods for FNS and single-batch pilots."""
    if info.bank != "fns" and os.getenv("MONORI_MANUAL_PERIODS") != "1":
        return
    cls = base.get_connector_class(info.bank, info.kind)
    caps = getattr(cls, "capabilities", None)
    if (
        not isinstance(caps, SyncCapabilities)
        or caps.max_window_days is not None
        or caps.stream_days is not None
    ):
        return
    now = datetime.now(UTC)
    dates = {
        "timezone": caps.timezone.key,
        "today": now.astimezone(caps.timezone).date().isoformat(),
    }
    _preset_dates(now, caps, dates)
    info.manual_periods = dates
    if info.bank == "fns":
        return
    info.archive_sync = caps.archive_boundary and os.getenv("MONORI_SYNC_ARCHIVE") == "1"
    info.background_sync = os.getenv("MONORI_SYNC_BACKGROUND") == "1"
    info.verified_refresh = os.getenv("MONORI_VERIFIED_REFRESH") == "1"


def require_windows(*, streaming: bool = False) -> None:
    """Gate both resumed attempts and subsequent windows."""
    if os.getenv("MONORI_SYNC_STREAMS" if streaming else "MONORI_SYNC_WINDOWS") != "1":
        raise HTTPException(409, "multi-window sync is disabled")


def require_enabled(period: Selection | None = None) -> None:
    """Gate both new requests and continuations on the API server."""
    if os.getenv("MONORI_MANUAL_PERIODS") != "1":
        raise HTTPException(409, "manual periods are disabled")
    if isinstance(period, AllAvailable) and os.getenv("MONORI_SYNC_ARCHIVE") != "1":
        raise HTTPException(422, "archive sync is disabled")
    if isinstance(period, (Incremental, NextGap)) and os.getenv("MONORI_VERIFIED_REFRESH") != "1":
        raise HTTPException(409, "verified refresh is disabled")


def capabilities(body: ManualBody, bank: str, kind: str, account_count: int) -> SyncCapabilities:
    """Validate the requested mode and connector before preparing a run."""
    if bank != "fns" or not isinstance(body.period, (Custom, Preset)):
        require_enabled(body.period)
    try:
        cls = base.get_connector_class(bank, kind)
    except base.ConnectorError:
        raise HTTPException(409, "connector unavailable") from None
    caps = getattr(cls, "capabilities", None)
    if not isinstance(caps, SyncCapabilities):
        raise HTTPException(409, "connector does not support manual periods")
    if isinstance(body.period, AllAvailable) and not caps.archive_boundary:
        raise HTTPException(422, "verified archive boundary unavailable")
    if cls.single_source and account_count != 1:
        raise HTTPException(409, "this connector requires one linked account")
    return caps


def _overlap() -> int:
    try:
        days = int(os.getenv("MONORI_SYNC_OVERLAP_DAYS", "3"))
    except ValueError:
        days = 0
    if days < 1:
        raise HTTPException(409, "invalid refresh overlap configuration")
    return days


_MAX_DELIVERIES = 32


def _plan(
    c: DatabaseConnection, sources: Sources, period: Selection, caps: SyncCapabilities
) -> RequestPlan:
    snapshot = datetime.now(UTC)
    attempts = [uuid4() for _ in sources.ids]
    if isinstance(period, AllAvailable):
        plan = PullPlan.resolve("all_available", snapshot, caps)
        return RequestPlan(period, plan, sources.bindings, attempts)
    if isinstance(period, (Custom, Preset)):
        plan = _resolve_explicit(period, snapshot, caps)
        return _window_plan(plan, period, sources, attempts)
    if caps.stream_days is not None:
        raise HTTPException(409, "streaming requires an explicit finite period")
    windows = _verified_windows(c, sources, period, caps, snapshot)
    first = next((w for w in windows if w is not None), None)
    if first is None:
        raise HTTPException(409, "no unverified days in the requested period")
    return RequestPlan(
        period, PullPlan.resolve(first, snapshot, caps), sources.bindings, attempts, windows
    )


def _verified_windows(
    c: DatabaseConnection,
    sources: Sources,
    period: Incremental | NextGap,
    caps: SyncCapabilities,
    snapshot: datetime,
) -> list[SyncPeriod | None]:
    today = snapshot.astimezone(caps.timezone).date()
    overlap = _refresh_overlap(period, today)
    windows: list[SyncPeriod | None] = []
    missing = []
    for account_id in sources.ids:
        source = sync_coverage.history(c, sources.uid, sources.cid, account_id, caps.timezone)
        if isinstance(period, NextGap):
            horizon = SyncPeriod(start=period.start, end=period.end)
            gaps = sync_coverage.gaps(horizon, source.intervals)
            windows.append(
                next(PullPlan.resolve(gaps[0], snapshot, caps).windows()) if gaps else None
            )
        elif source.baseline is None or source.baseline > today:
            missing.append(account_id)
        else:
            horizon = SyncPeriod(start=source.baseline, end=today)
            window = sync_coverage.refresh(horizon, source.intervals, overlap_days=overlap)
            if window is None:
                missing.append(account_id)
            elif next(PullPlan.resolve(window, snapshot, caps).windows()) != window:
                raise HTTPException(422, "refresh exceeds the source window limit; fill gaps first")
            windows.append(window)
    if missing:
        raise HTTPException(409, {"reason": "missing_baseline", "accountIds": missing})
    return windows


@dataclass
class Preview:
    """A null window means this source needs no gap fill."""

    account_id: int = Field(serialization_alias="accountId")
    requested: SyncPeriod | None = None


@dataclass(config=ConfigDict(populate_by_name=True))
class SourceResult:
    """Report source completeness separately from routed transaction dates."""

    requested: SyncPeriod
    outcome: Literal["complete", "empty", "partial"]
    account_id: int = Field(serialization_alias="accountId")


def checked_result(result: base.SyncResult, plan: PullPlan, account_id: int) -> SourceResult:
    """Recheck the mutable import view, including after a remote challenge."""
    if not isinstance(result, PeriodResult) or result.batch.window != plan.period:
        msg = "Unexpected period result"
        raise base.ConnectorError(msg)
    bounds = _confirmed_bounds(plan, result)
    try:
        selected = [
            row for row in result.rows if bounds.contains(date.fromisoformat(row.date[:10]))
        ]
    except ValueError:
        msg = "Invalid operation date"
        raise base.ConnectorError(msg) from None
    outcome = result.batch.status
    if len(selected) != len(result.rows) or tuple(selected) != result.batch.rows:
        if plan.period.start is None:
            msg = "Inconsistent archive rows"
            raise base.ConnectorError(msg)
        result.rows = selected
        outcome = "partial"
    return SourceResult(requested=bounds, outcome=outcome, account_id=account_id)


def _preset_dates(now: datetime, caps: SyncCapabilities, dates: dict[str, str]) -> None:

    for value in (
        "last_7_days",
        "last_30_days",
        "this_month",
        "last_month",
        "last_3_months",
        "this_year",
    ):
        period = PullPlan.resolve(value, now, caps).period
        if period.start is not None:
            dates[value] = period.start.isoformat()
        if value == "last_month":
            dates["last_month_end"] = period.end.isoformat()


def _resolve_explicit(
    period: Custom | Preset, snapshot: datetime, caps: SyncCapabilities
) -> PullPlan:

    try:
        choice = (
            period.value
            if isinstance(period, Preset)
            else SyncPeriod(start=period.start, end=period.end)
        )
        return PullPlan.resolve(choice, snapshot, caps)
    except ValueError:
        raise HTTPException(422, "invalid sync period") from None


def _window_plan(
    plan: PullPlan, period: Custom | Preset, sources: Sources, attempts: list[UUID]
) -> RequestPlan:
    caps = plan.capabilities
    if caps.stream_days is not None:
        require_windows(streaming=True)
        parts = list(islice(plan.stream_windows(), _MAX_DELIVERIES + 1))
    elif next(plan.windows()) == plan.period:
        return RequestPlan(period, plan, sources.bindings, attempts)
    else:
        if os.getenv("MONORI_SYNC_WINDOWS") != "1" or caps.resume != "window":
            raise HTTPException(422, "period exceeds the source window limit")
        parts = list(islice(plan.windows(), _MAX_DELIVERIES + 1))
    count = len(parts) * len(sources.ids)
    if count > _MAX_DELIVERIES:
        raise HTTPException(422, "too many sync windows")
    return RequestPlan(period, plan, sources.bindings, [uuid4() for _ in range(count)], parts=parts)


def _refresh_overlap(period: NextGap | Incremental, today: date) -> int:

    if isinstance(period, NextGap) and (period.start > period.end or period.end > today):
        raise HTTPException(422, "invalid gap horizon")
    return _overlap() if isinstance(period, Incremental) else 0


def _confirmed_bounds(plan: PullPlan, result: PeriodResult) -> SyncPeriod:

    bounds = plan.period
    if bounds.start is None:
        verified = result.batch.verified
        if not plan.capabilities.archive_boundary or verified is None:
            msg = "The bank did not confirm the archive boundary. Choose a shorter period."
            raise base.PublicConnectorError(msg)
        bounds = verified

    return bounds
