# Copyright (c) 2026
"""Directly exercise the counting guards of the admin router."""

import sqlite3

import pytest

from monori.server.app.routers import admin


def test_count_rejects_queries_that_return_no_row() -> None:
    with sqlite3.connect(":memory:") as c:
        with pytest.raises(RuntimeError, match="did not return an integer"):
            admin._count(c, "SELECT name FROM sqlite_schema WHERE 0")


def test_count_since_rejects_queries_that_return_no_row() -> None:
    with sqlite3.connect(":memory:") as c:
        with pytest.raises(RuntimeError, match="did not return an integer"):
            admin._count_since(c, "SELECT name FROM sqlite_schema WHERE name=?", "none")
