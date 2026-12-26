# Copyright (c) 2026
"""
Exercise database consumers with PostgreSQL's case-sensitive row names.
"""

import sqlite3

from monori.server.app.pg_runtime import Record


def postgres_row(
    cursor: sqlite3.Cursor, values: tuple[int | float | str | bytes | None, ...]
) -> Record:
    """
    Use the production PostgreSQL row representation with an SQLite test ledger.
    """
    names = tuple(column[0].lower() for column in cursor.description)
    row_type = type("CurrencyRow", (Record,), {"_fields": names, "__slots__": ()})
    return row_type(values)
