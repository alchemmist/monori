# Copyright (c) 2026
"""Read scoped transaction windows from an existing ledger connection."""

import sqlite3

from monori.server.app import load_trace
from monori.server.app.auth import AuthenticatedUser
from monori.server.app.db_records import db_int
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.deps import LEGACY_TRANSACTION_SELECT, serialize_transactions
from monori.server.app.routers.transactions_models import (
    TransactionListFilters,
    TransactionListResponse,
)

TRANSACTION_ROWS = LEGACY_TRANSACTION_SELECT + " FROM transactions t"
NEWEST_FIRST = " ORDER BY date DESC, id DESC"
_FILTERED_TRANSACTIONS = """
    FROM transactions t
    WHERE account_id IN (SELECT id FROM accounts WHERE user_id=:uid)
      AND hidden = :hidden
      AND (:from IS NULL OR date(date) >= date(:from))
      AND (:to IS NULL OR date(date) <= date(:to))
      AND (:uncat = 0 OR (category_id IS NULL AND NOT EXISTS (
            SELECT 1 FROM splits s WHERE s.transaction_id=t.id
          )))
      AND (:uncat = 1 OR :cat IS NULL OR category_id = :cat OR EXISTS (
            SELECT 1 FROM splits s
            WHERE s.transaction_id=t.id AND s.category_id=:cat
          ))
      AND (:acct IS NULL OR account_id = :acct)
      AND (:q IS NULL OR LOWER(description) LIKE :q)
"""
_COUNT_QUERY = "SELECT COUNT(*)" + _FILTERED_TRANSACTIONS
_PAGE_WINDOW = _FILTERED_TRANSACTIONS + NEWEST_FIRST + " LIMIT :limit OFFSET :offset"
_PAGE_QUERY = LEGACY_TRANSACTION_SELECT + _PAGE_WINDOW
_SQLITE_OFFSET_QUERY = (
    TRANSACTION_ROWS + " WHERE id IN (SELECT id" + _PAGE_WINDOW + ")" + NEWEST_FIRST
)


def read_page(
    c: DatabaseConnection, user: AuthenticatedUser, filters: TransactionListFilters
) -> TransactionListResponse:
    """Count and hydrate one filtered page in newest-first order."""
    params = {
        "uid": user.id,
        "from": filters.from_,
        "to": filters.to,
        "uncat": 1 if filters.uncategorized else 0,
        "hidden": 1 if filters.hidden else 0,
        "cat": filters.category_id,
        "acct": filters.account_id,
        "q": f"%{filters.q.lower()}%" if filters.q else None,
        "limit": filters.limit,
        "offset": filters.offset,
    }
    with load_trace.stage("db.transactions.count"):
        count_row = c.execute(_COUNT_QUERY, params).fetchone()
    if count_row is None:
        msg = "transaction count query returned no row"
        raise RuntimeError(msg)
    total = db_int(count_row[0], "transaction count")
    if isinstance(c, sqlite3.Connection) and filters.offset >= filters.limit:
        query = _SQLITE_OFFSET_QUERY
    else:
        query = _PAGE_QUERY
    with load_trace.stage("db.transactions.page"):
        rows = c.execute(query, params)
        cursor = c.cursor()
        with load_trace.stage("transactions.hydrate"):
            return TransactionListResponse(total=total, rows=serialize_transactions(cursor, rows))
