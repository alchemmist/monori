# Copyright (c) 2026
"""Per-user snapshot invalidation for a single API worker."""

import asyncio
import contextlib
import threading
from dataclasses import dataclass, field
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, HTTPException, Request, Response

from monori.server.app.auth import AuthenticatedUser, current_user


@dataclass
class Revision:
    """Keep only the latest change and recent same-tab cursors for echo suppression."""

    cursor: str = field(default_factory=lambda: uuid4().hex)
    previous: tuple[str, ...] = ()
    source: str = ""


_lock = threading.RLock()
_MAX_POLLS = 16
_waiters: dict[int, dict[asyncio.Event, asyncio.AbstractEventLoop]] = {}
_revisions: dict[int, Revision] = {}


def revision(user_id: int) -> Revision:
    """Read the cursor before starting the snapshot query."""
    with _lock:
        if user_id not in _revisions:
            _revisions[user_id] = Revision()
        return _revisions[user_id]


def publish(user_id: int, source: str = "") -> None:
    """Wake every waiting tab after a successful write."""
    with _lock:
        old = revision(user_id)
        previous = old.previous[-31:] if source and source == old.source else ()
        _revisions[user_id] = Revision(previous=(*previous, old.cursor), source=source[:64])
        for event, loop in _waiters.get(user_id, {}).items():
            loop.call_soon_threadsafe(event.set)


async def identify(
    request: Request, user: Annotated[AuthenticatedUser, Depends(current_user)]
) -> None:
    """Scope financial writes to the authenticated principal."""
    request.state.financial_user = user.id


async def changes(
    request: Request,
    response: Response,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    since: str,
) -> dict[str, str | bool]:
    """Wait without holding a database connection or a worker thread."""
    response.headers["Cache-Control"] = "no-store"
    with _lock:
        current = revision(user.id)
        if current.cursor != since:
            return _result(request, current, since)
        waiting = _waiters.setdefault(user.id, {})
        if len(waiting) >= _MAX_POLLS:
            raise HTTPException(429, "Too many active change polls")
        event = asyncio.Event()
        waiting[event] = asyncio.get_running_loop()
    try:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(event.wait(), timeout=20)
    finally:
        with _lock:
            del waiting[event]
    return _result(request, revision(user.id), since)


def _result(request: Request, current: Revision, since: str) -> dict[str, str | bool]:
    source = request.headers.get("x-monori-tab")
    own = current.source != "" and current.source == source and since in current.previous
    return {"cursor": current.cursor, "refresh": current.cursor != since and not own}
