# Copyright (c) 2026
"""
Inject real database failures at sync commit boundaries in isolated integration tests.

All SQL fragments come from fixed test constants, never HTTP or fixture data.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Literal

import psycopg
import pytest

from monori.server.app.db_types import DatabaseConnection
from monori.server.app.pg_runtime import Connection

type Fault = Literal["coverage", "receipt", "second", "progress", "stale"]

_FAULTS = {
    "coverage": ("INSERT", "sync_coverage", "reject coverage"),
    "receipt": ("INSERT", "sync_receipts", "no receipt"),
    "second": ("INSERT", "sync_receipts", "crash"),
    "progress": ("UPDATE OF committed_sources", "sync_runs", "no progress"),
    "stale": ("UPDATE OF committed_sources", "sync_runs", ""),
}


@contextmanager
def sync_fault(c: DatabaseConnection, fault: Fault) -> Iterator[None]:
    """Reject the write, or simulate a lost journal update by skipping the row."""
    event, table, message = _FAULTS[fault]
    trigger = f"CREATE TRIGGER inject_fault BEFORE {event} ON {table}"
    second = "(SELECT count(*) FROM sync_receipts)=1"
    if isinstance(c, Connection):
        action = f"RAISE EXCEPTION '{message}';" if message else "RETURN NULL;"
        if fault == "second":
            action = f"IF {second} THEN {action} END IF; RETURN NEW;"
        c.execute(
            "CREATE FUNCTION inject_fault() RETURNS trigger LANGUAGE plpgsql AS $$ "
            f"BEGIN {action} END; $$"
        )
        c.execute(trigger + " FOR EACH ROW EXECUTE FUNCTION inject_fault()")
    else:
        when = f" WHEN {second}" if fault == "second" else ""
        action = f"ABORT,'{message}'" if message else "IGNORE"
        c.execute(f"{trigger}{when} BEGIN SELECT RAISE({action}); END")
    c.commit()
    try:
        if message:
            failure = (
                psycopg.errors.RaiseException
                if isinstance(c, Connection)
                else sqlite3.IntegrityError
            )
            with pytest.raises(failure, match=message):
                yield
        else:
            yield
    finally:
        if isinstance(c, Connection):
            c.execute(f"DROP TRIGGER inject_fault ON {table}")
            c.execute("DROP FUNCTION inject_fault()")
        else:
            c.execute("DROP TRIGGER inject_fault")
        c.commit()
