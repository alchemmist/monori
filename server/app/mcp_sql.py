# Copyright (c) 2026
"""MCP-only read-only filter. No caller-supplied SQL reaches the live database."""

import asyncio
import json
import sys
from contextlib import closing
from pathlib import Path
from threading import BoundedSemaphore
from typing import Annotated, TypedDict

from fastapi import Depends, HTTPException, Query
from pydantic import TypeAdapter

from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.deps import conn

_WORKERS = BoundedSemaphore(2)
_MAX_ROWS = 100000
_MAX_BYTES = 32000000
_TIMEOUT = 5
_SCRIPT = Path(__file__).with_name("sql_filter_worker.py")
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


class Analytics(TypedDict):
    """A bounded page of SQLite results."""

    columns: list[str]
    rows: list[list[int | float | str | None]]
    truncated: bool


def _project(user_id: int, sql: str, limit: int, offset: int) -> bytes:
    with closing(conn()) as db:
        rows = db.execute(_PROJECTION, (user_id, _MAX_ROWS + 1)).fetchall()
    if len(rows) > _MAX_ROWS:
        raise HTTPException(413, "Ledger exceeds the 100,000 row SQL filter limit.")
    data = json.dumps(
        [sql, [tuple(row) for row in rows], limit, offset], ensure_ascii=False
    ).encode()
    if len(data) > _MAX_BYTES:
        raise HTTPException(413, "Ledger exceeds the SQL filter size limit.")
    return data


async def _execute(data: bytes) -> bytes:
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        str(_SCRIPT),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env={},
    )
    try:
        async with asyncio.timeout(_TIMEOUT):
            output, _ = await child.communicate(data)
    finally:
        if child.returncode is None:
            child.kill()
            await child.communicate()
    if child.returncode != 0:
        raise HTTPException(422, "SQL filter exceeded execution limits.")
    return output


async def filter_transactions_sql(
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    sql: Annotated[str, Query(min_length=1, max_length=8192)],
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, int | list[int]] | Analytics:
    """
    Run one read-only SQLite SELECT. Include id for distinct ids and total.

    Omit id for columns, rows and truncated (more rows; advance offset by rows
    returned, max 200 per page). Example: SELECT currency, SUM(amount) AS net
    FROM transactions GROUP BY currency ORDER BY currency.

    All owned transactions (including hidden and transfers): transactions(id, date,
    amount, description, account, category, bank_category, comment, currency, card,
    is_transfer, is_hidden, is_split). Signed minor units, flags 0/1. Order by id
    for stable pagination. Example: SELECT id FROM transactions WHERE amount < 0.
    """
    if not _WORKERS.acquire(blocking=False):
        raise HTTPException(429, "SQL filters are busy. Retry shortly.")
    try:
        data = await asyncio.to_thread(_project, user.id, sql, limit, offset)
        output = await _execute(data)
        result = TypeAdapter(list[int] | str | Analytics).validate_json(output)
        if isinstance(result, str):
            raise HTTPException(422, result)
        if isinstance(result, dict):
            return result
        return {"total": len(result), "ids": result[offset : offset + limit]}
    except (TimeoutError, OSError) as error:
        raise HTTPException(422, "SQL filter exceeded execution limits.") from error
    finally:
        _WORKERS.release()
