# Copyright (c) 2026
"""One persisted slot per connection. Never replay a login after an uncertain exit."""

import os
import secrets
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import ConfigDict, Field
from pydantic.dataclasses import dataclass

from monori.server.app import sync_lease
from monori.server.app.db_records import row_int, row_str
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.routers.manual_sync import Sources


@dataclass(config=ConfigDict(extra="forbid"))
class Interval:
    """Elapsed hours, not wall-clock recurrence across DST transitions."""

    hours: Literal[6, 12, 24]


@dataclass(kw_only=True)
class Schedule:
    """Public status; never expose keys, bindings, sessions or error text."""

    hours: int
    timezone: str
    enabled: bool
    outcome: str
    next_at: datetime | None = Field(serialization_alias="nextAt")


def owns_connections() -> bool:
    """Only the production side of a shared ledger may mutate bank connections."""
    return os.getenv("MONORI_CONNECTIONS_READ_ONLY", "0") == "0"


def enabled() -> bool:
    """Operator approval is separate from connection-owner consent."""
    return owns_connections() and all(
        os.getenv(name) == "1"
        for name in (
            "MONORI_SYNC_SCHEDULES",
            "MONORI_MANUAL_PERIODS",
            "MONORI_VERIFIED_REFRESH",
            "MONORI_SYNC_BACKGROUND",
        )
    )


def read(c: DatabaseConnection, uid: int, cid: int) -> Schedule | None:
    """Keep inspection and revocation available even after operator shutdown."""
    row = c.execute(
        "SELECT * FROM sync_schedules WHERE user_id=? AND connection_id=?", (uid, cid)
    ).fetchone()
    if row is None:
        return None
    active = bool(row_int(row, "enabled")) and enabled()
    outcome = row_str(row, "outcome")
    if outcome == "interrupted":
        live = c.execute(
            "SELECT stage FROM sync_runs WHERE user_id=? AND connection_id=? AND request_key=?"
            " AND lease_token=?",
            (uid, cid, row_str(row, "slot_key"), sync_lease.owner(c, cid)),
        ).fetchone()
        if live is not None and row_str(live, "stage") == "running":
            outcome = "running"
    return Schedule(
        hours=row_int(row, "hours"),
        timezone=row_str(row, "timezone"),
        enabled=active,
        outcome=outcome,
        next_at=datetime.fromtimestamp(row_int(row, "next_at"), UTC) if active else None,
    )


def save(c: DatabaseConnection, sources: Sources, zone: str, hours: int) -> None:
    """Explicit consent replaces the slot and delays the first read by a full interval."""
    c.execute("DELETE FROM sync_schedules WHERE connection_id=?", (sources.cid,))
    c.execute(
        "INSERT INTO sync_schedules "
        "(connection_id,user_id,bindings,timezone,hours,next_at,slot_key,outcome,enabled) VALUES "
        "(?,?,?,?,?,?,?,'scheduled',1)",
        (
            sources.cid,
            sources.uid,
            sources.bindings,
            zone,
            hours,
            sync_lease.database_time(c) + 3600 * hours,
            str(uuid4()),
        ),
    )


def due(c: DatabaseConnection) -> tuple[int, int, UUID] | None:
    """Do not queue behind a manual owner or displace its parked question."""
    now = sync_lease.database_time(c)
    row = c.execute(
        """
        SELECT user_id, connection_id, slot_key FROM sync_schedules s
        WHERE enabled=1 AND next_at<=? AND NOT EXISTS (
            SELECT 1 FROM sync_leases l WHERE l.connection_id=s.connection_id AND l.expires_at>?
        )
        ORDER BY next_at, connection_id LIMIT 1
        """,
        (now, now),
    ).fetchone()
    if row is None:
        return None
    return row_int(row, "user_id"), row_int(row, "connection_id"), UUID(row_str(row, "slot_key"))


def reserve(c: DatabaseConnection, sources: Sources, key: UUID, zone: str) -> None:
    """Consume consent inside the same writer transaction as the journal and lease."""
    now = sync_lease.database_time(c)
    busy = c.execute(
        "SELECT 1 FROM sync_runs r JOIN sync_leases l ON l.token=r.lease_token WHERE "
        "l.expires_at>? AND r.stage IN ('running','awaiting_user') LIMIT 1",
        (now,),
    ).fetchone()
    if busy is not None:
        raise BusyError
    changed = c.execute(
        "UPDATE sync_schedules SET enabled=0,outcome='interrupted' WHERE connection_id=? "
        "AND user_id=? AND slot_key=? AND bindings=? AND timezone=? AND next_at<=? AND enabled=1",
        (sources.cid, sources.uid, str(key), sources.bindings, zone, now),
    )
    if changed.rowcount != 1:
        raise HTTPException(409, "schedule changed")


class BusyError(Exception):
    """Another sync owns the single global slot."""


class DeferredError(Exception):
    """The journal and the retry were committed; skip normal terminal cleanup."""


def defer(c: DatabaseConnection, key: UUID, minimum: int) -> bool:
    """Rearm the same slot under the claim lock, never an edited or revoked schedule."""
    row = c.execute(
        "SELECT retry_count FROM sync_schedules WHERE slot_key=? AND enabled=0"
        " AND outcome='interrupted' AND retry_count<3",
        (str(key),),
    ).fetchone()
    if row is None:
        return False
    delay = 300 * 2 ** row_int(row, "retry_count")
    next_at = sync_lease.database_time(c) + max(delay, minimum) + secrets.randbelow(delay // 4 + 1)
    c.execute(
        "UPDATE sync_schedules SET enabled=1,outcome='retry_wait',next_at=?,"
        "retry_count=retry_count+1 WHERE slot_key=?",
        (next_at, str(key)),
    )
    return True


def finish(c: DatabaseConnection, key: UUID, outcome: str, *, claimed: bool) -> None:
    """Only complete success can arm another slot. A stale completion is a no-op."""
    if outcome == "completed":
        c.execute(
            "UPDATE sync_schedules SET enabled=1,retry_count=0,outcome=?,slot_key=?,"
            "next_at=?+hours*3600"
            " WHERE slot_key=? AND enabled=0",
            (outcome, str(uuid4()), sync_lease.database_time(c), str(key)),
        )
    else:
        c.execute(
            "UPDATE sync_schedules SET enabled=0,outcome=? WHERE slot_key=? AND enabled=?"
            " AND (enabled=0 OR next_at<=?)",
            (outcome, str(key), int(not claimed), sync_lease.database_time(c)),
        )
