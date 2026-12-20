# Copyright (c) 2026
"""Per-user snapshot invalidation for a single API worker."""

import asyncio
import contextlib
from dataclasses import dataclass, field
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, Request, Response

from monori.server.app.auth import AuthenticatedUser, current_user


@dataclass
class Revision:
    """Keep only the latest change and recent same-tab cursors for echo suppression."""

    cursor: str = field(default_factory=lambda: uuid4().hex)
    previous: tuple[str, ...] = ()
    source: str = ""
    changed: asyncio.Event = field(default_factory=asyncio.Event)


_revisions: dict[int, Revision] = {}


def revision(user_id: int) -> Revision:
    """Read the cursor before starting the snapshot query."""
    return _revisions.setdefault(user_id, Revision())


def publish(user_id: int, source: str = "") -> None:
    """Wake every waiting tab after a successful write."""
    old = revision(user_id)
    previous = old.previous[-31:] if source and source == old.source else ()
    _revisions[user_id] = Revision(previous=(*previous, old.cursor), source=source[:64])
    old.changed.set()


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
    current = revision(user.id)
    if current.cursor == since:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(current.changed.wait(), timeout=20)
        current = revision(user.id)
    source = request.headers.get("x-monori-tab")
    own = bool(source and since in current.previous and current.source == source)
    return {"cursor": current.cursor, "refresh": current.cursor != since and not own}
