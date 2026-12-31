# Copyright (c) 2026
"""Serve paged JSON and binary ledgers with revision-aware window caching."""

import hashlib
import sqlite3
from threading import Lock
from typing import Annotated, NamedTuple

import monori_mfk
from fastapi import Depends, Request, Response

from monori.server.app import db as dbmod
from monori.server.app import load_trace
from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.db_records import (
    db_int,
)
from monori.server.app.deps import (
    LEGACY_TRANSACTION_SELECT,
    begin_ledger_read,
    conn,
    serialize_transactions,
)
from monori.server.app.routers.transactions_models import (
    TransactionListFilters,
    TransactionListResponse,
)

LEDGER_MEDIA = "application/vnd.monori.ledger"


_BASES: dict[tuple[int, str], bytes] = {}


class _Window(NamedTuple):
    tag: str
    total: int
    date: str
    last_id: int


_PAGE_TAGS: dict[tuple[int, str, int, int], _Window] = {}
_TAG_LIMIT = 4096
_BASE_LOCK = Lock()
_BASE_BYTES = 16 * 1024 * 1024


def _ledger_response(request: Request, user_id: int, packet: bytes) -> Response:
    tag = f'W/"{hashlib.sha256(packet).hexdigest()}"'
    headers = {
        "Vary": "Accept, X-Monori-Delta",
        "Cache-Control": "private, no-store",
        "ETag": tag,
    }
    previous = request.headers.get("if-none-match", "")
    with _BASE_LOCK:
        base = _BASES.get((user_id, previous))
        if len(packet) <= _BASE_BYTES:
            _BASES[user_id, tag] = packet
            size = sum(map(len, _BASES.values()))
            while size > _BASE_BYTES:
                size -= len(_BASES.pop(next(iter(_BASES))))
    if previous == tag:
        return Response(status_code=304, headers=headers)
    if base and request.headers.get("x-monori-delta") == "1":
        with load_trace.stage("mfk.ledger_delta"):
            delta = monori_mfk.ledger_delta(base, packet)
        if len(delta) < len(packet):
            headers["X-Monori-Target"] = tag
            return Response(delta, media_type="application/vnd.monori.delta", headers=headers)
    return Response(packet, media_type=LEDGER_MEDIA, headers=headers)


def list_transactions(
    request: Request,
    response: Response,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    filters: Annotated[TransactionListFilters, Depends()],
) -> TransactionListResponse | Response:
    """Use the same ownership checks and hydration for both representations."""
    binary = request.headers.get("accept") == LEDGER_MEDIA
    key = None
    previous = None
    c = conn()
    try:
        revision = begin_ledger_read(c, user.id) if binary else None
        if revision is not None and request.query_params.keys() <= {"limit", "offset"}:
            key = (user.id, revision, filters.limit, filters.offset)
            with _BASE_LOCK:
                known = _PAGE_TAGS.get(key)
                previous = _PAGE_TAGS.get(
                    (user.id, revision, filters.limit, filters.offset - filters.limit)
                )
            cached = _not_modified(request, known, revision)
            if cached is not None:
                return cached
        if previous is not None and filters.offset < previous.total:
            page = _next_window(c, user.id, filters.limit, previous)
        else:
            page = _read_page(c, user, filters)
    finally:
        c.close()
    headers = {"Vary": "Accept", "Cache-Control": "private, no-store"}
    if revision is not None:
        with load_trace.stage("mfk.ledger_page"):
            packet = monori_mfk.ledger_page(page.total, page.rows)
        result = _ledger_response(request, user.id, packet)
        result.headers["X-Monori-Ledger"] = revision
        _remember_window(key, page, result.headers["etag"])
        return result
    response.headers.update(headers)
    return page


_TRANSACTION_ROWS = LEGACY_TRANSACTION_SELECT + " FROM transactions t"
_NEWEST_FIRST = " ORDER BY date DESC, id DESC"
_SEEK_FILTER = (
    " WHERE (date,id) < (?,?) AND hidden=0"
    " AND account_id IN (SELECT id FROM accounts WHERE user_id=?)"
)
_SEEK_WINDOW = _SEEK_FILTER + _NEWEST_FIRST + " LIMIT ?"
_SEEK_QUERY = _TRANSACTION_ROWS + _SEEK_WINDOW
_SQLITE_SEEK_QUERY = _TRANSACTION_ROWS + " INDEXED BY idx_tx_date" + _SEEK_WINDOW


def _next_window(
    c: dbmod.DatabaseConnection, user_id: int, limit: int, previous: _Window
) -> TransactionListResponse:
    """Seek below a verified predecessor instead of sorting the entire prefix again."""
    with load_trace.stage("db.transactions.page"):
        query = _SQLITE_SEEK_QUERY if isinstance(c, sqlite3.Connection) else _SEEK_QUERY
        rows = c.execute(query, (previous.date, previous.last_id, user_id, limit))
        with load_trace.stage("transactions.hydrate"):
            return TransactionListResponse(
                total=previous.total, rows=serialize_transactions(c.cursor(), rows)
            )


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
_PAGE_WINDOW = _FILTERED_TRANSACTIONS + _NEWEST_FIRST + " LIMIT :limit OFFSET :offset"
_PAGE_QUERY = LEGACY_TRANSACTION_SELECT + _PAGE_WINDOW
_SQLITE_OFFSET_QUERY = (
    _TRANSACTION_ROWS + " WHERE id IN (SELECT id" + _PAGE_WINDOW + ")" + _NEWEST_FIRST
)


def _read_page(
    c: dbmod.DatabaseConnection, user: AuthenticatedUser, filters: TransactionListFilters
) -> TransactionListResponse:
    uid = user.id
    params = {
        "uid": uid,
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


def _not_modified(request: Request, known: _Window | None, revision: str) -> Response | None:

    if known is not None and request.headers.get("if-none-match") == known.tag:
        return Response(
            status_code=304,
            headers={
                "Vary": "Accept, X-Monori-Delta",
                "Cache-Control": "private, no-store",
                "ETag": known.tag,
                "X-Monori-Ledger": revision,
            },
        )

    return None


def _remember_window(
    key: tuple[int, str, int, int] | None, page: TransactionListResponse, etag: str
) -> None:

    if key is not None and page.rows:
        last = page.rows[-1]
        with _BASE_LOCK:
            _PAGE_TAGS[key] = _Window(etag, page.total, last.date, last.id)
            if len(_PAGE_TAGS) > _TAG_LIMIT:
                del _PAGE_TAGS[next(iter(_PAGE_TAGS))]
