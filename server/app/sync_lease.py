# Copyright (c) 2026
"""Short manual sync ownership transactions; never lock the DB during browser I/O."""

import sqlite3
from uuid import uuid4

from fastapi import HTTPException

from monori.server.app.db_records import row_int, row_str
from monori.server.app.db_types import DatabaseConnection

TTL = 600


def _now(c: DatabaseConnection) -> int:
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
        "SELECT token FROM sync_leases WHERE connection_id=? AND expires_at>?", (cid, _now(c))
    ).fetchone()
    return row_str(row, "token") if row is not None else None


def claim(c: DatabaseConnection, cid: int) -> str:
    """Replace expired ownership under the caller's writer lock."""
    now = _now(c)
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


def renew(c: DatabaseConnection, cid: int, token: str) -> None:
    """Never revive expired ownership, even if nobody else has claimed it."""
    now = _now(c)
    result = c.execute(
        "UPDATE sync_leases SET expires_at=? WHERE connection_id=? AND token=? AND expires_at>?",
        (now + TTL, cid, token, now),
    )
    if result.rowcount != 1:
        raise HTTPException(409, "manual sync lease lost")


def release(c: DatabaseConnection, cid: int, token: str) -> None:
    """Release only this token, never its successor."""
    c.execute("DELETE FROM sync_leases WHERE connection_id=? AND token=?", (cid, token))
