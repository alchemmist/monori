# Copyright (c) 2026
"""
Pin the login clock to whole-second UTC for both write sites.

A login stamps ``users.last_login`` and appends an ``activity_events`` row from
one shared timestamp. The rest of the suite freezes the clock only while it
exercises ``create_user``'s ``created_at``, so the login path is left reading the
real wall clock: a login that stamps a naive ``datetime.now(None)`` instead of
aware ``datetime.now(UTC)`` formats to an identical string and slips through. This
test forces the timezone argument on the single call ``record_login`` makes, so
both audit writes are pinned from the login entry point.
"""

from datetime import UTC, datetime, tzinfo
from pathlib import Path

import pytest

from monori.server.app.db import DatabaseConnection, connect
from monori.server.app.routers import auth_router

FROZEN = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
STAMP = "2026-03-04T05:06:07"


class SpyClock:
    """Return a fixed whole-second stamp and remember the timezone it was asked for."""

    def __init__(self) -> None:
        self.calls: list[tzinfo | None] = []

    def now(self, timezone: tzinfo | None = None) -> datetime:
        self.calls.append(timezone)
        return FROZEN


def _new_user(connection: DatabaseConnection, email: str) -> int:
    cursor = connection.execute(
        "INSERT INTO users (email, email_canonical, password_hash, created_at, is_admin)"
        " VALUES (?, ?, 'h', '2026-01-01T00:00:00', 0)",
        (email, email),
    )
    assert cursor.lastrowid is not None
    connection.commit()
    return cursor.lastrowid


def test_record_login_stamps_the_clock_in_utc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ask the clock for UTC exactly once and reuse that stamp for both audit writes."""
    monkeypatch.delenv("MONORI_ADMIN_EMAILS", raising=False)
    clock = SpyClock()
    monkeypatch.setattr(auth_router, "datetime", clock)
    connection = connect(tmp_path / "login.db")
    try:
        uid = _new_user(connection, "clock@example.com")
        auth_router.record_login(connection, uid, "clock@example.com")
        connection.commit()
        stored = connection.execute("SELECT last_login FROM users WHERE id=?", (uid,)).fetchone()[0]
        events = connection.execute(
            "SELECT kind, created_at FROM activity_events WHERE user_id=?", (uid,)
        ).fetchall()
    finally:
        connection.close()

    assert clock.calls == [UTC]
    assert stored == STAMP
    assert [tuple(event) for event in events] == [("login", STAMP)]
