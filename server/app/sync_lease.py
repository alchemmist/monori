# Copyright (c) 2026
"""Short manual sync ownership transactions; never lock the DB during browser I/O."""

import logging
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import closing, contextmanager
from uuid import uuid4

import psycopg
from fastapi import HTTPException

from monori.server.app import db
from monori.server.app.db_records import row_int, row_str
from monori.server.app.db_types import DatabaseConnection

TTL = 600


def database_time(c: DatabaseConnection) -> int:
    """Use database time, including elapsed time waiting for the writer lock."""
    query = (
        "SELECT unixepoch() AS epoch"
        if isinstance(c, sqlite3.Connection)
        else "SELECT FLOOR(EXTRACT(EPOCH FROM clock_timestamp()))::bigint AS epoch"
    )
    row = c.execute(query).fetchone()
    if row is None:
        msg = "Database clock unavailable"
        raise RuntimeError(msg)
    return row_int(row, "epoch")


def owner(c: DatabaseConnection, cid: int) -> str | None:
    """Return only a live fencing token."""
    row = c.execute(
        "SELECT token FROM sync_leases WHERE connection_id=? AND expires_at>?",
        (cid, database_time(c)),
    ).fetchone()
    return row_str(row, "token") if row is not None else None


def claim(c: DatabaseConnection, cid: int) -> str:
    """Replace expired ownership under the caller's writer lock."""
    now = database_time(c)
    token = str(uuid4())
    result = c.execute(
        "INSERT INTO sync_leases (connection_id,token,expires_at) VALUES (?,?,?)"
        " ON CONFLICT (connection_id) DO UPDATE SET token=excluded.token,"
        " expires_at=excluded.expires_at WHERE sync_leases.expires_at<=?",
        (cid, token, now + TTL, now),
    )
    if result.rowcount != 1:
        raise HTTPException(409, "manual sync already active")
    return token


def cancellation_guard(c: DatabaseConnection, cid: int, token: str | None) -> str | None:
    """Block new pulls while signalling the runner and coalesce concurrent cancels."""
    if token is not None and token.startswith("cancel:"):
        return None
    guard = f"cancel:{uuid4()}"
    c.execute("DELETE FROM sync_leases WHERE connection_id=?", (cid,))
    c.execute(
        "INSERT INTO sync_leases (connection_id,token,expires_at) VALUES (?,?,?)",
        (cid, guard, database_time(c) + TTL),
    )
    return guard


def renew(c: DatabaseConnection, cid: int, token: str) -> None:
    """Never revive expired ownership, even if nobody else has claimed it."""
    now = database_time(c)
    result = c.execute(
        "UPDATE sync_leases SET expires_at=? WHERE connection_id=? AND token=? AND expires_at>?",
        (now + TTL, cid, token, now),
    )
    if result.rowcount != 1:
        raise HTTPException(409, "manual sync lease lost")


def release(c: DatabaseConnection, cid: int, token: str) -> None:
    """Release only this token, never its successor."""
    c.execute("DELETE FROM sync_leases WHERE connection_id=? AND token=?", (cid, token))


HEARTBEAT_SECONDS = TTL // 3


def _pulse(stop: threading.Event, cid: int, token: str) -> None:
    """Stop renewing a stuck invocation after twenty minutes or on ownership loss."""
    for _ in range(6):
        if stop.wait(HEARTBEAT_SECONDS):
            return
        try:
            with closing(db.connect()) as c:
                db.begin_write(c)
                if stop.is_set():
                    return
                renew(c, cid, token)
                c.commit()
        except HTTPException:
            return
        except (sqlite3.Error, psycopg.Error, RuntimeError, OSError):
            logging.getLogger(__name__).warning("Sync lease renewal failed")
            return


@contextmanager
def heartbeat(cid: int, token: str) -> Iterator[None]:
    """Use a separate connection only while the API is waiting on the runner."""
    stop = threading.Event()
    worker = threading.Thread(target=_pulse, args=(stop, cid, token), daemon=True)
    worker.start()
    try:
        yield
    finally:
        stop.set()
        worker.join(timeout=1)
