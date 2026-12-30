# Copyright (c) 2026
"""
Refresh stored rates from validated Bank of Russia publications.
"""

from datetime import timedelta

import httpx

from .bank_of_russia import fetch_cbr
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


def backfill(
    c: DatabaseConnection,
    days_back: int = 30,
    today: str | None = None,
    client: httpx.Client | None = None,
) -> int:
    """
    Count successful fetches up to the first feed failure, retaining earlier work.
    """
    fetched = 0
    for day in missing_days(c, days_back, today):
        try:
            refresh(c, day, client=client)
        except httpx.HTTPError:
            break
        fetched += 1
    return fetched
