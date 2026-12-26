# Copyright (c) 2026
"""Exercise the worker protocol without changing the test runner's SQLite heap limit."""

import io
import json
import runpy
import sqlite3
import sys
from typing import TYPE_CHECKING

import pytest

from monori.server.app import sql_filter_worker
from monori.server.app.sql_filter_worker import _cell

if TYPE_CHECKING:
    from monori.server.app.sql_filter_worker import Cell


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        (
            "SELECT id FROM transactions WHERE abs(amount)=20 UNION ALL SELECT 1",
            [1],
        ),
        ("SELECT id, id FROM transactions", "Return exactly one id column from transactions."),
        ("SELECT 99 as id", "Expected transaction IDs from this ledger."),
        ("SELECT 1.0 as id", "Expected transaction IDs from this ledger."),
        ("DELETE FROM transactions", "not authorized"),
    ],
)
def test_worker_protocol(
    query: str, expected: str | list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    connect = sqlite3.connect

    def isolated(path: str) -> sqlite3.Connection:
        assert path == ":memory:"
        db = connect(path)
        db.set_authorizer(
            lambda action, name, *_: (
                sqlite3.SQLITE_IGNORE
                if action == sqlite3.SQLITE_PRAGMA and name == "hard_heap_limit"
                else sqlite3.SQLITE_OK
            )
        )
        return db

    monkeypatch.setattr(sqlite3, "connect", isolated)
    rows: list[list[int | str | None]] = [
        [1, "2026-03-01", -20, "Coffee", "Bank", None, "", "", "USD", "", 0, 0, 0]
    ]
    if isinstance(expected, str):
        with pytest.raises((sqlite3.Error, ValueError)) as exc:
            sql_filter_worker.select_transactions(query, rows, 100, 0)
        assert str(exc.value) == expected
    else:
        assert sql_filter_worker.select_transactions(query, rows, 100, 0) == expected
    output = io.StringIO()
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps([query, rows, 100, 0])))
    monkeypatch.setattr(sys, "stdout", output)
    runpy.run_path(sql_filter_worker.__file__, run_name="__main__")
    assert json.loads(output.getvalue()) == expected


def test_read_policy() -> None:
    for name in ("readfile", "LOAD_EXTENSION", "WriteFile", None, ""):
        assert (
            sql_filter_worker.authorize(sqlite3.SQLITE_FUNCTION, None, name, None, None)
            == sqlite3.SQLITE_DENY
        )
    assert (
        sql_filter_worker.authorize(sqlite3.SQLITE_FUNCTION, None, "abs", None, None)
        == sqlite3.SQLITE_OK
    )
    assert (
        sql_filter_worker.authorize(sqlite3.SQLITE_RECURSIVE, None, None, None, None)
        == sqlite3.SQLITE_OK
    )
    assert (
        sql_filter_worker.authorize(sqlite3.SQLITE_READ, "sqlite_schema", None, None, None)
        == sqlite3.SQLITE_DENY
    )
    assert (
        sql_filter_worker.authorize(sqlite3.SQLITE_UPDATE, "transactions", None, None, None)
        == sqlite3.SQLITE_DENY
    )


def test_limits_before_first_query(monkeypatch: pytest.MonkeyPatch) -> None:
    db = sqlite3.connect(":memory:")
    seen: list[int] = []

    def trace(statement: str) -> None:
        if statement == "SELECT id FROM transactions":
            seen.extend(
                db.getlimit(key)
                for key in (
                    sqlite3.SQLITE_LIMIT_LENGTH,
                    sqlite3.SQLITE_LIMIT_COLUMN,
                    sqlite3.SQLITE_LIMIT_ATTACHED,
                )
            )

    db.set_trace_callback(trace)
    db.set_authorizer(
        lambda action, name, *_: (
            sqlite3.SQLITE_IGNORE
            if action == sqlite3.SQLITE_PRAGMA and name == "hard_heap_limit"
            else sqlite3.SQLITE_OK
        )
    )
    monkeypatch.setattr(sqlite3, "connect", lambda _: db)
    assert sql_filter_worker.select_transactions("SELECT id FROM transactions", [], 100, 0) == []
    assert seen == [1000000, 64, 0]


def test_cell_masks_blobs_infinities_and_overlong_text() -> None:
    assert _cell(b"12345") == "[5 bytes]"
    assert _cell(float("inf")) == "inf"
    assert _cell("a" * 256) == "a" * 256
    long_text = "a" * 300
    truncated = _cell(long_text)
    assert truncated == "a" * 255 + "…"


def test_worker_protocol_columnar_page_for_queries_without_an_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connect = sqlite3.connect

    def isolated(path: str) -> sqlite3.Connection:
        db = connect(path)
        db.set_authorizer(
            lambda action, name, *_: (
                sqlite3.SQLITE_IGNORE
                if action == sqlite3.SQLITE_PRAGMA and name == "hard_heap_limit"
                else sqlite3.SQLITE_OK
            )
        )
        return db

    monkeypatch.setattr(sqlite3, "connect", isolated)
    rows: list[list[int | str | None]] = [
        [1, "2026-03-01", -20, "Coffee", "Bank", None, "", "", "USD", "", 0, 0, 0],
        [2, "2026-03-02", -30, "Tea", "Bank", None, "", "", "USD", "", 0, 0, 0],
    ]
    expected: dict[str, list[str] | list[list[Cell]] | bool] = {
        "columns": ["amount"],
        "rows": [[-20]],
        "truncated": True,
    }
    assert (
        sql_filter_worker.select_transactions("SELECT amount FROM transactions", rows, 1, 0)
        == expected
    )
    page = sql_filter_worker.select_transactions("SELECT amount FROM transactions", rows, 10, 1)
    assert page == {"columns": ["amount"], "rows": [[-30]], "truncated": False}

    query = "SELECT amount FROM transactions ORDER BY id"
    expected_rows = [[value] for value in range(1, 201)]
    for count, truncated in [(201, False), (202, True)]:
        transactions: list[list[int | str | None]] = [
            [i, "2026-03-01", i, "Tea", "Bank", None, "", "", "USD", "", 0, 0, 0]
            for i in range(count)
        ]
        assert sql_filter_worker.select_transactions(query, transactions, 500, 1) == {
            "columns": ["amount"],
            "rows": expected_rows,
            "truncated": truncated,
        }
