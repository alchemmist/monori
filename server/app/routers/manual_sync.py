# Copyright (c) 2026
"""Public finite-period selection and the final pre-import boundary."""

import os
from dataclasses import field
from datetime import UTC, date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import HTTPException, Request
from pydantic import ConfigDict, Field, TypeAdapter, ValidationError
from pydantic.dataclasses import dataclass

from monori.server.app.connectors import base
from monori.server.app.connectors.periods import PullPlan, SyncCapabilities, SyncPeriod
from monori.server.app.db_records import row_str
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.sync_protocol import PeriodResult


@dataclass(config=ConfigDict(extra="forbid", strict=True))
class Custom:
    """Both bounds are mandatory, calendar-only dates."""

    kind: Literal["custom"]
    start: date
    end: date


@dataclass(config=ConfigDict(extra="forbid", strict=True))
class Preset:
    """Only finite presets are available before coverage and resume support."""

    kind: Literal["preset"]
    value: Literal[
        "last_7_days", "last_30_days", "this_month", "last_month", "last_3_months", "this_year"
    ]


@dataclass(config=ConfigDict(extra="forbid", strict=True))
class ManualBody:
    """Accept intent, never a caller-provided snapshot or coverage claim."""

    period: Annotated[Custom | Preset, Field(discriminator="kind")]
    key: UUID | None = field(default=None, init=False)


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

    period: Custom | Preset
    plan: PullPlan
    bindings: str
    attempts: list[UUID]


_REQUEST = TypeAdapter(RequestPlan)


def remember(
    c: DatabaseConnection, uid: int, cid: int, key: UUID, request: RequestPlan
) -> RequestPlan:
    """Resolve a key under the writer lock. Never overwrite an earlier request."""
    identity = (uid, cid, str(key))
    saved = c.execute(
        "SELECT request_plan FROM sync_requests WHERE user_id=? AND connection_id=?"
        " AND request_key=?",
        identity,
    ).fetchone()
    if saved is not None:
        original = _REQUEST.validate_json(row_str(saved, "request_plan"))
        if (
            original.period != request.period
            or original.bindings != request.bindings
            or original.plan.capabilities != request.plan.capabilities
        ):
            raise HTTPException(409, "sync request no longer matches the original scope")
        return original
    c.execute(
        "INSERT INTO sync_requests (user_id,connection_id,request_key,request_plan)"
        " VALUES (?,?,?,?)",
        (*identity, _REQUEST.dump_json(request).decode()),
    )
    return request


def advertise(info: base.ConnectorInfo) -> None:
    """Offer only finite single-window pilots, with dates from the bank calendar."""
    if os.getenv("MONORI_MANUAL_PERIODS") != "1":
        return
    cls = base.get_connector_class(info.bank, info.kind)
    caps = getattr(cls, "capabilities", None)
    if not isinstance(caps, SyncCapabilities) or caps.max_window_days is not None:
        return
    now = datetime.now(UTC)
    dates = {
        "timezone": caps.timezone.key,
        "today": now.astimezone(caps.timezone).date().isoformat(),
    }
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
    info.manual_periods = dates


def require_enabled() -> None:
    """Gate both new requests and continuations on the API server."""
    if os.getenv("MONORI_MANUAL_PERIODS") != "1":
        raise HTTPException(409, "manual periods are disabled")


def resolve(body: ManualBody, bank: str, kind: str, account_count: int) -> PullPlan:
    """Resolve once, before issuing any account pull."""
    require_enabled()
    try:
        cls = base.get_connector_class(bank, kind)
    except base.ConnectorError:
        raise HTTPException(409, "connector unavailable") from None
    caps = getattr(cls, "capabilities", None)
    if not isinstance(caps, SyncCapabilities):
        raise HTTPException(409, "connector does not support manual periods")
    if cls.single_source and account_count != 1:
        raise HTTPException(409, "this connector requires one linked account")
    period = body.period
    try:
        choice = (
            period.value
            if isinstance(period, Preset)
            else SyncPeriod(start=period.start, end=period.end)
        )
        plan = PullPlan.resolve(choice, datetime.now(UTC), caps)
    except ValueError:
        raise HTTPException(422, "invalid sync period") from None
    if next(plan.windows()) != plan.period:
        raise HTTPException(422, "period exceeds the source window limit")
    return plan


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
    try:
        selected = [
            row for row in result.rows if plan.period.contains(date.fromisoformat(row.date[:10]))
        ]
    except ValueError:
        msg = "Invalid operation date"
        raise base.ConnectorError(msg) from None
    outcome = result.batch.status
    if len(selected) != len(result.rows) or tuple(selected) != result.batch.rows:
        result.rows = selected
        outcome = "partial"
    return SourceResult(requested=plan.period, outcome=outcome, account_id=account_id)
