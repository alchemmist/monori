# Copyright (c) 2026
"""
Match one bank transaction to one recurring occurrence in either arrival order.
"""

from collections import deque
from datetime import date

from monori.server.app.connectors.base import SyncRow
from monori.server.app.db_records import row_int, row_optional_int, row_str
from monori.server.app.db_types import DatabaseConnection, DatabaseRow
from monori.server.app.importer import ImportRow

_MATCH_WINDOW_DAYS = 3
type PendingOccurrences = dict[tuple[int, str], deque[DatabaseRow]]


def _nearby_days(day: date) -> list[str]:
    """
    Prefer the nearest calendar day, then the earlier day on ties.
    """
    center = day.toordinal()
    start = max(date.min.toordinal(), center - _MATCH_WINDOW_DAYS)
    end = min(date.max.toordinal(), center + _MATCH_WINDOW_DAYS)
    days = sorted(range(start, end + 1), key=lambda n: abs(n - center))
    return [date.fromordinal(n).isoformat() for n in days]


def pending_occurrences(c: DatabaseConnection, account_id: int) -> PendingOccurrences:
    """
    Load reminders and synthetic transactions once per destination batch.
    """
    pending: PendingOccurrences = {}
    for occurrence in c.execute(
        """
        SELECT o.recurring_id, o.due_date, o.transaction_id, COALESCE(t.amount, r.amount) AS amount,
               CASE WHEN o.transaction_id IS NULL THEN r.category_id
                    ELSE t.category_id END AS category_id
        FROM recurring_occurrences o
        JOIN recurring_transactions r ON r.id=o.recurring_id
        LEFT JOIN transactions t ON t.id=o.transaction_id
        WHERE (o.transaction_id IS NULL AND r.account_id=?)
           OR (t.source='recurring' AND t.account_id=?)
        ORDER BY r.id
        """,
        (account_id, account_id),
    ):
        key = (row_int(occurrence, "amount"), row_str(occurrence, "due_date"))
        pending.setdefault(key, deque()).append(occurrence)
    return pending


def take_occurrence(pending: PendingOccurrences, row: ImportRow | SyncRow) -> DatabaseRow | None:
    """
    Consume at most one outstanding occurrence for a new bank row.
    """
    if not pending:
        return None
    try:
        posted = date.fromisoformat(row.date[:10])
    except ValueError:
        return None
    for day in _nearby_days(posted):
        if matches := pending.get((row.amount, day)):
            return matches.popleft()
    return None


def match_bank_transaction(c: DatabaseConnection, row: DatabaseRow, due: date) -> int | None:
    """
    Find an unclaimed payment before creating a synthetic transaction or reminder.
    """
    days = _nearby_days(due)
    payments = c.execute(
        """
        SELECT substr(t.date, 1, 10) AS day, MIN(t.id) AS id
        FROM transactions t
        WHERE t.account_id=? AND t.amount=? AND t.source IN ('import', 'sync')
          AND substr(t.date, 1, 10) BETWEEN ? AND ?
          AND NOT EXISTS (SELECT 1 FROM recurring_occurrences o WHERE o.transaction_id=t.id)
        GROUP BY substr(t.date, 1, 10)
        """,
        (row_int(row, "account_id"), row_int(row, "amount"), min(days), max(days)),
    )
    by_day = {row_str(payment, "day"): row_int(payment, "id") for payment in payments}
    transaction_id = next((by_day[day] for day in days if day in by_day), None)
    category_id = row_optional_int(row, "category_id")
    if transaction_id is not None and category_id is not None:
        c.execute(
            "UPDATE transactions SET category_id=? WHERE id=? AND category_id IS NULL",
            (category_id, transaction_id),
        )
    return transaction_id
