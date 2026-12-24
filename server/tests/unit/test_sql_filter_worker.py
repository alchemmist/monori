# Copyright (c) 2026
"""Exercise the worker protocol without changing the test runner's SQLite heap limit."""

import io
import json
import runpy
import sqlite3
import sys

import pytest

from monori.server.app import sql_filter_worker


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        (
            "SELECT id FROM transactions WHERE abs(amount)=20 UNION ALL SELECT 1",
            [1],
        ),
        ("SELECT amount FROM transactions", "Return exactly one id column from transactions."),
        ("SELECT 99 as id", "Expected transaction IDs from this ledger."),
        ("DELETE FROM transactions", "not authorized"),
    ],
)
def test_worker_protocol(
    query: str, expected: str | list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    db = sqlite3.connect(":memory:")
    db.set_authorizer(
        lambda action, name, *_: (
            sqlite3.SQLITE_IGNORE
            if action == sqlite3.SQLITE_PRAGMA and name == "hard_heap_limit"
            else sqlite3.SQLITE_OK
        )
    )
    monkeypatch.setattr(sqlite3, "connect", lambda _: db)
    rows = [[1, "2026-03-01", -20, "Coffee", "Bank", None, "", "", "USD", "", 0, 0, 0]]
    output = io.StringIO()
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps([query, rows])))
    monkeypatch.setattr(sys, "stdout", output)
    runpy.run_path(sql_filter_worker.__file__, run_name="__main__")
    assert json.loads(output.getvalue()) == expected
