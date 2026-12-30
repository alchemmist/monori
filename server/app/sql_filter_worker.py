# Copyright (c) 2026
"""One disposable SQLite process. Input contains only the caller's projected rows."""

import json
import math
import sqlite3
import sys
from contextlib import closing


def authorize(
    action: int, table: str | None, name: str | None, _db: str | None, _source: str | None
) -> int:
    """Deny everything except SELECT, transaction reads and pure SQLite functions."""
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ and table == "transactions":
        return sqlite3.SQLITE_OK
    if (
        action == sqlite3.SQLITE_FUNCTION
        and name
        and name.lower() not in {"load_extension", "readfile", "writefile"}
    ):
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


_TEXT_LIMIT = 256

type Cell = int | float | str | None


def _cell(value: Cell | bytes) -> Cell:
    if isinstance(value, bytes):
        return f"[{len(value)} bytes]"
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, str) and len(value) > _TEXT_LIMIT:
        return value[: _TEXT_LIMIT - 1] + "…"
    return value


def _preview(
    cursor: sqlite3.Cursor, columns: list[str], limit: int, offset: int
) -> dict[str, list[str] | list[list[Cell]] | bool]:

    page: list[list[Cell]] = []
    for i, record in enumerate(cursor):
        if i < offset:
            continue
        if len(page) == min(limit, 200):
            return {"columns": columns, "rows": page, "truncated": True}
        page.append([_cell(value) for value in record])
    return {"columns": columns, "rows": page, "truncated": False}


def select_transactions(
    sql: str, rows: list[list[int | str | None]], limit: int, offset: int
) -> list[int] | dict[str, list[str] | list[list[Cell]] | bool]:
    """Restrict SQLite memory globally only in this short-lived child process."""
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            PRAGMA hard_heap_limit=67108864;
            PRAGMA temp_store=MEMORY;
            CREATE TABLE transactions(id INTEGER PRIMARY KEY, date TEXT, amount INTEGER,
                description TEXT, account TEXT, category TEXT, bank_category TEXT,
                comment TEXT, currency TEXT, card TEXT, is_transfer INTEGER,
                is_hidden INTEGER, is_split INTEGER);
        """)
        db.executemany("INSERT INTO transactions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        db.execute("PRAGMA query_only=ON")
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1000000)
        db.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, 64)
        db.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
        db.set_authorizer(authorize)
        cursor = db.execute(sql)
        columns = [col[0] for col in cursor.description or ()]
        names = [name.lower() for name in columns]
        if columns and "id" not in names:
            return _preview(cursor, columns, limit, offset)
        return _ledger_ids(cursor, names, rows)


def _ledger_ids(
    cursor: sqlite3.Cursor, names: list[str], rows: list[list[int | str | None]]
) -> list[int]:
    if names.count("id") != 1:
        message = "Return exactly one id column from transactions."
        raise ValueError(message)
    index = names.index("id")
    allowed = {row[0] for row in rows}
    matches: dict[int, None] = {}
    for row in cursor:
        key = row[index]
        if type(key) is not int or key not in allowed:
            message = "Expected transaction IDs from this ledger."
            raise ValueError(message)
        matches[key] = None
    return list(matches)


if __name__ == "__main__":
    try:
        json.dump(select_transactions(*json.load(sys.stdin)), sys.stdout)
    except (sqlite3.Error, ValueError, UnicodeError) as error:
        json.dump(str(error)[:300], sys.stdout)
