# Copyright (c) 2026
"""Publish once to the current membership and keep each recipient's state private."""

from time import time_ns
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import ConfigDict, Field
from pydantic.dataclasses import dataclass

from monori.server.app import push
from monori.server.app.admin import admin_user
from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.db_records import row_int, row_str
from monori.server.app.deps import conn

router = APIRouter(prefix="/api", tags=["announcements"])
User = Annotated[AuthenticatedUser, Depends(current_user)]
CONFIG = ConfigDict(extra="forbid", str_strip_whitespace=True)


@dataclass(config=CONFIG)
class Announcement:
    """Plain text with a client-generated idempotency key."""

    id: UUID
    title: str = Field(min_length=1, max_length=100, pattern=r"^[^\x00\r\n]+$")
    message: str = Field(min_length=1, max_length=2000, pattern=r"^[^\x00]+$")


@dataclass
class Delivery:
    """Inbox entry, timestamp in milliseconds."""

    id: str
    title: str
    message: str
    time: int
    read: bool


@router.post("/admin/announcements")
def publish(
    request: Request, body: Announcement, admin: Annotated[AuthenticatedUser, Depends(admin_user)]
) -> dict[str, int]:
    """Snapshot recipients once. Retries must match the sender and trimmed payload."""
    key = str(body.id)
    c = conn()
    try:
        created = c.execute(
            "INSERT INTO announcements(id,title,message,sent_at,sender) VALUES(?,?,?,?,?)"
            " ON CONFLICT(id) DO NOTHING",
            (key, body.title, body.message, time_ns() // 1_000_000, admin.id),
        ).rowcount
        if created:
            count = c.execute(
                "INSERT INTO announcement_inbox(user_id,announcement_id) SELECT id,? FROM users",
                (key,),
            ).rowcount
            c.execute("UPDATE announcements SET recipients=? WHERE id=?", (count, key))
            push.stage(c, request, "announcement", key)
        else:
            row = c.execute(
                "SELECT recipients FROM announcements WHERE id=? AND sender=?"
                " AND title=? AND message=?",
                (key, admin.id, body.title, body.message),
            ).fetchone()
            if row is None:
                raise HTTPException(409, "Announcement ID already used")
            count = row_int(row, "recipients")
        c.commit()
        return {"recipients": count}
    finally:
        c.close()


@router.get("/announcements")
def inbox(user: User) -> list[Delivery]:
    """Return only deliveries for the signed-in user."""
    c = conn()
    try:
        rows = c.execute(
            "SELECT a.id,a.title,a.message,a.sent_at,i.is_read FROM announcement_inbox i"
            " JOIN announcements a ON a.id=i.announcement_id WHERE i.user_id=?"
            " ORDER BY a.sent_at DESC,a.id",
            (user.id,),
        ).fetchall()
        return [
            Delivery(
                row_str(r, "id"),
                row_str(r, "title"),
                row_str(r, "message"),
                row_int(r, "sent_at"),
                bool(row_int(r, "is_read")),
            )
            for r in rows
        ]
    finally:
        c.close()


@dataclass(config=CONFIG)
class InboxChange:
    """Only change entries the recipient actually saw."""

    ids: Annotated[list[UUID], Field(min_length=1, max_length=100)]
    read: bool


@router.patch("/announcements")
def mark(body: InboxChange, user: User) -> dict[str, bool]:
    """Mark one or more personal entries read or unread."""
    c = conn()
    try:
        for key in dict.fromkeys(body.ids):
            c.execute(
                "UPDATE announcement_inbox SET is_read=? WHERE user_id=? AND announcement_id=?",
                (int(body.read), user.id, str(key)),
            )
        c.commit()
        return {"ok": True}
    finally:
        c.close()


@router.delete("/announcements/{key}")
def dismiss(key: UUID, user: User) -> dict[str, bool]:
    """Remove a single delivery, never the shared announcement."""
    c = conn()
    try:
        c.execute(
            "DELETE FROM announcement_inbox WHERE user_id=? AND announcement_id=?",
            (user.id, str(key)),
        )
        c.commit()
        return {"ok": True}
    finally:
        c.close()
