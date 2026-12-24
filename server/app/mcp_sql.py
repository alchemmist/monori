# Copyright (c) 2026
"""MCP-only read-only filter. No caller-supplied SQL reaches the live database."""

import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from threading import BoundedSemaphore
from typing import Annotated

from fastapi import Depends, HTTPException, Query
from pydantic import TypeAdapter

from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.deps import conn

_WORKERS = BoundedSemaphore(2)
_MAX_ROWS = 100000
_MAX_BYTES = 32000000
_PROJECTION = """
    SELECT t.id, t.date, t.amount, t.description, a.name, c.name, t.bank_category,
           t.comment, COALESCE(NULLIF(t.currency,''),a.currency), t.card,
           CASE WHEN t.transfer_id IS NULL THEN 0 ELSE 1 END, t.hidden,
           CASE WHEN EXISTS (SELECT 1 FROM splits s WHERE s.transaction_id=t.id) THEN 1 ELSE 0 END
    FROM transactions t JOIN accounts a ON t.account_id=a.id
    LEFT JOIN categories c ON c.id=t.category_id AND c.group_id IN
        (SELECT id FROM category_groups WHERE user_id=a.user_id)
    WHERE a.user_id=? LIMIT ?
"""


def filter_transactions_sql(
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    sql: Annotated[str, Query(min_length=1, max_length=8192)],
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, int | list[int]]:
    """
    Return distinct IDs and total for one read-only SQLite SELECT including id.

    All owned transactions (including hidden and transfers): transactions(id, date,
    amount, description, account, category, bank_category, comment, currency, card,
    is_transfer, is_hidden, is_split). Signed minor units, flags 0/1. Order by id
    for stable pagination. Example: SELECT id FROM transactions WHERE amount < 0.
    """
    if not _WORKERS.acquire(blocking=False):
        raise HTTPException(429, "SQL filters are busy. Retry shortly.")
    try:
        with closing(conn()) as db:
            rows = db.execute(_PROJECTION, (user.id, _MAX_ROWS + 1)).fetchall()
        if len(rows) > _MAX_ROWS:
            raise HTTPException(413, "Ledger exceeds the 100,000 row SQL filter limit.")
        data = json.dumps([sql, [tuple(row) for row in rows]], ensure_ascii=False).encode()
        if len(data) > _MAX_BYTES:
            raise HTTPException(413, "Ledger exceeds the SQL filter size limit.")
        child = subprocess.run(  # noqa: S603 - fixed executable and script; data only on stdin
            [sys.executable, "-I", "-S", str(Path(__file__).with_name("sql_filter_worker.py"))],
            input=data,
            capture_output=True,
            timeout=5,
            check=True,
            env={},
        )
        result = TypeAdapter(list[int] | str).validate_json(child.stdout)
        if isinstance(result, str):
            raise HTTPException(422, result)
        return {"total": len(result), "ids": result[offset : offset + limit]}
    except subprocess.SubprocessError as error:
        raise HTTPException(422, "SQL filter exceeded execution limits.") from error
    finally:
        _WORKERS.release()
