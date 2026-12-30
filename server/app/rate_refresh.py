# Copyright (c) 2026
"""
Refresh stored rates from validated Bank of Russia publications.
"""

from contextlib import nullcontext
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal

import httpx

from .bank_of_russia import CBR_TIMEOUT, fetch_cbr
from .db_records import row_str
from .db_types import DatabaseConnection
from .rates import SOURCE_CBR, StoreStats, _calendar_day, store_rates, today_iso


def refresh(
    c: DatabaseConnection,
    day: str | None = None,
    client: httpx.Client | None = None,
) -> StoreStats:
    """
    Store parsed quotes under their publication date and report upsert outcomes.
    """
    publication_day, rates = fetch_cbr(day, client=client)
    return store_rates(c, publication_day, rates, source=SOURCE_CBR)


def missing_days(c: DatabaseConnection, days_back: int = 30, today: str | None = None) -> list[str]:
    """
    List calendar days without a CBR publication in the inclusive window, newest first.
    """
    end = _calendar_day(today_iso() if today is None else today)
    start = end - timedelta(days=days_back)
    have = {
        row_str(row, "day")
        for row in c.execute(
            "SELECT DISTINCT day FROM exchange_rates WHERE day BETWEEN ? AND ? AND source=?",
            (start.isoformat(), end.isoformat(), SOURCE_CBR),
        )
    }
    days = ((end - timedelta(days=offset)).isoformat() for offset in range(days_back + 1))
    return [day for day in days if day not in have]


type BackfillFailure = Literal["transport", "http_status", "invalid_feed"]


@dataclass(frozen=True)
class BackfillResult:
    """
    Report requests, aggregate quote outcomes and the first feed failure, if any.
    """

    attempted: int
    successful: int
    stats: StoreStats
    failed_day: str | None
    failure: BackfillFailure | None


def _failure(error: httpx.HTTPError) -> BackfillFailure:
    if isinstance(error, httpx.DecodingError):
        return "invalid_feed"
    if isinstance(error, httpx.HTTPStatusError):
        return "http_status"
    return "transport"


def _totals(outcomes: list[StoreStats]) -> StoreStats:
    return StoreStats(
        submitted=sum(item.submitted for item in outcomes),
        written=sum(item.written for item in outcomes),
        protected=sum(item.protected for item in outcomes),
        invalid=sum(item.invalid for item in outcomes),
    )


def backfill(
    c: DatabaseConnection,
    days_back: int = 30,
    today: str | None = None,
    client: httpx.Client | None = None,
) -> BackfillResult:
    """
    Fetch up to the first feed failure, then write without committing or rolling back.
    """
    days = missing_days(c, days_back, today)
    if not days:
        return BackfillResult(0, 0, StoreStats(0, 0, 0, 0), None, None)

    prepared = []
    failed_day = failure = None
    with httpx.Client(timeout=CBR_TIMEOUT) if client is None else nullcontext(client) as feed:
        for day in days:
            try:
                prepared.append(fetch_cbr(day, client=feed))
            except httpx.HTTPError as error:
                failed_day, failure = day, _failure(error)
                break

    outcomes = [store_rates(c, publication, rates) for publication, rates in prepared]
    successful = len(prepared)
    attempted = successful + int(failed_day is not None)
    return BackfillResult(attempted, successful, _totals(outcomes), failed_day, failure)
