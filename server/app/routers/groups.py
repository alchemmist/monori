# Copyright (c) 2026
"""Provide backend functionality."""

import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import ConfigDict, field_validator
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.common import JsonValue
from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.db import begin_write
from monori.server.app.db_records import GroupRecord, row_int
from monori.server.app.deps import GroupResponse, IdResponse, conn, serialize_group
from monori.server.app.domain_types import CategoryGroupKind

router = APIRouter(prefix="/api/groups", tags=["groups"])


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class GroupBody:
    """Represent GroupBody."""

    name: str
    kind: CategoryGroupKind

    @field_validator("kind", mode="before")
    @classmethod
    def validate_kind(cls, value: JsonValue) -> CategoryGroupKind:
        """Preserve the existing 400 response for unsupported group kinds."""
        if not isinstance(value, str):
            raise HTTPException(400, "kind must be 'income', 'expense', or 'goal'")
        try:
            return CategoryGroupKind(value)
        except ValueError as error:
            raise HTTPException(400, "kind must be 'income', 'expense', or 'goal'") from error


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class GroupPatch:
    """Represent GroupPatch."""

    name: str | None = None
    kind: CategoryGroupKind | None = None

    @field_validator("kind", mode="before")
    @classmethod
    def validate_kind(cls, value: JsonValue) -> CategoryGroupKind | None:
        """Preserve the existing 400 response for unsupported group kinds."""
        if value is None:
            return None
        if not isinstance(value, str):
            raise HTTPException(400, "kind must be 'income', 'expense', or 'goal'")
        try:
            return CategoryGroupKind(value)
        except ValueError as error:
            raise HTTPException(400, "kind must be 'income', 'expense', or 'goal'") from error


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class Reorder:
    """Represent Reorder."""

    ids: list[int]


@router.get("")
def list_groups(
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> list[GroupResponse]:
    """Handle list groups."""
    uid = user.id
    c = conn()
    try:
        return [
            serialize_group(GroupRecord.from_row(r))
            for r in c.execute(
                "SELECT g.id, g.name, g.sort, t.type AS kind FROM category_groups g"
                " JOIN category_group_types t ON t.id=g.type_id"
                " WHERE g.user_id=? ORDER BY g.sort",
                (uid,),
            )
        ]
    finally:
        c.close()


@router.post("")
def create_group(
    body: GroupBody,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> IdResponse:
    """Handle create group."""
    uid = user.id
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "name cannot be empty")
    c = conn()
    try:
        group_type = c.execute(
            "SELECT id FROM category_group_types WHERE type=?",
            (body.kind,),
        ).fetchone()
        if not group_type:
            raise HTTPException(400, "kind must be 'income', 'expense', or 'goal'")
        if c.execute(
            "SELECT id FROM category_groups WHERE user_id=? AND name=?",
            (uid, name),
        ).fetchone():
            raise HTTPException(409, "group with this name already exists")
        max_sort_row = c.execute(
            "SELECT COALESCE(MAX(sort),0) AS sort FROM category_groups WHERE user_id=?",
            (uid,),
        ).fetchone()
        if max_sort_row is None:
            raise ValueError
        max_sort = row_int(max_sort_row, "sort")
        cur = c.execute(
            "INSERT INTO category_groups (user_id, name, sort, type_id) VALUES (?, ?, ?, ?)",
            (uid, name, max_sort + 1, row_int(group_type, "id")),
        )
        c.commit()
        return IdResponse(id=cur.lastrowid)
    finally:
        c.close()


@router.patch("/{group_id}")
def patch_group(
    group_id: int,
    patch: GroupPatch,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> dict[str, bool]:
    """Handle patch group."""
    uid = user.id
    c = conn()
    try:
        begin_write(c)
        group = c.execute(
            "SELECT t.transaction_sign FROM category_groups g"
            " JOIN category_group_types t ON t.id=g.type_id WHERE g.id=? AND g.user_id=?",
            (group_id, uid),
        ).fetchone()
        if not group:
            raise HTTPException(404, "group not found")
        patch_name = patch.name
        if patch_name is not None:
            dup = c.execute(
                "SELECT id FROM category_groups WHERE user_id=? AND name=? AND id<>?",
                (uid, patch_name, group_id),
            ).fetchone()
            if dup:
                raise HTTPException(409, "group with this name already exists")
            c.execute("UPDATE category_groups SET name=? WHERE id=?", (patch_name, group_id))
        patch_kind = patch.kind
        if patch_kind is not None:
            group_type = c.execute(
                "SELECT id, transaction_sign FROM category_group_types WHERE type=?",
                (patch_kind,),
            ).fetchone()
            if not group_type:
                raise HTTPException(400, "kind must be 'income', 'expense', or 'goal'")
            if (
                row_int(group, "transaction_sign") != row_int(group_type, "transaction_sign")
                and c.execute(
                    "SELECT 1 FROM transfers t JOIN categories c"
                    " ON c.id IN (t.out_category_id, t.in_category_id)"
                    " WHERE t.user_id=? AND c.group_id=?"
                    " UNION ALL SELECT 1 FROM recurring_transactions r"
                    " JOIN categories c ON c.id=r.category_id WHERE c.group_id=? LIMIT 1",
                    (uid, group_id, group_id),
                ).fetchone()
            ):
                raise HTTPException(409, "cannot change the direction of a used group")
            try:
                c.execute(
                    "UPDATE category_groups SET type_id=? WHERE id=?",
                    (row_int(group_type, "id"), group_id),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(409, "cannot change the direction of a used group") from None
        c.commit()
        return {"ok": True}
    finally:
        c.close()


@router.delete("/{group_id}")
def delete_group(
    group_id: int,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> dict[str, bool]:
    """Handle delete group."""
    uid = user.id
    c = conn()
    try:
        if not c.execute(
            "SELECT id FROM category_groups WHERE id=? AND user_id=?",
            (group_id, uid),
        ).fetchone():
            raise HTTPException(404, "group not found")
        cur = c.execute(
            "DELETE FROM category_groups WHERE id=?"
            " AND NOT EXISTS (SELECT 1 FROM categories WHERE group_id=?)",
            (group_id, group_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(409, "group still has categories; move or delete them first")
        c.commit()
        return {"ok": True}
    finally:
        c.close()


@router.post("/reorder")
def reorder_groups(
    body: Reorder,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> dict[str, bool]:
    """Handle reorder groups."""
    uid = user.id
    c = conn()
    try:
        known = {
            row_int(r, "id")
            for r in c.execute("SELECT id FROM category_groups WHERE user_id=?", (uid,))
        }
        if set(body.ids) != known:
            raise HTTPException(400, "ids must list every existing group exactly once")
        for sort, gid in enumerate(body.ids, 1):
            c.execute("UPDATE category_groups SET sort=? WHERE id=?", (sort, gid))
        c.commit()
        return {"ok": True}
    finally:
        c.close()
