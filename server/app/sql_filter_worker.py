# Copyright (c) 2026
"""One disposable SQLite process. Input contains only the caller's projected rows."""

import json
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


def select_ids(sql: str, rows: list[list[int | str | None]]) -> list[int]:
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
        names = [col[0].lower() for col in cursor.description or ()]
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
        json.dump(select_ids(*json.load(sys.stdin)), sys.stdout)
    except (sqlite3.Error, ValueError, UnicodeError) as error:
        json.dump(str(error)[:300], sys.stdout)
