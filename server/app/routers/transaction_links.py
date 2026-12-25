# Copyright (c) 2026
"""
Private links to live ledger rows. Links grant no additional access.
"""

import base64
import hashlib
import json
import secrets
import time
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import ConfigDict, Field
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.db import begin_write
from monori.server.app.db_records import row_int, row_optional_int, row_optional_str, row_str
from monori.server.app.deps import conn

router = APIRouter(prefix="/api/transaction-links", tags=["transactions"])
User = Annotated[AuthenticatedUser, Depends(current_user)]


UUID_LENGTH = 36
SLUG_LENGTH = 22


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class Selection:
    """
    Transaction IDs selected in the authenticated ledger.
    """

    ids: list[Annotated[int, Field(gt=0, le=9223372036854775807)]] = Field(
        min_length=1, max_length=10000
    )


def new_uuid7() -> str:
    """
    Generate an RFC 9562 section 5.7 random-suffix UUID on Python 3.13.
    """
    return str(
        UUID(
            int=((time.time_ns() // 1000000) << 80)
            | (7 << 76)
            | (secrets.randbits(12) << 64)
            | (2 << 62)
            | secrets.randbits(62)
        )
    )


@router.post("")
def create_link(body: Selection, user: User) -> dict[str, str]:
    """
    Reuse a private selection or return a direct UUID for one row.
    """
    ids = sorted(set(body.ids))
    c = conn()
    try:
        begin_write(c)
        rows = c.execute(
            "SELECT CAST(t.uid AS TEXT) AS uid FROM transactions t"
            " JOIN accounts a ON a.id=t.account_id"
            " WHERE a.user_id=? AND t.id IN (SELECT value FROM json_each(?))",
            (user.id, json.dumps(ids)),
        ).fetchall()
        keys = [row_str(r, "uid") for r in rows]
        if len(keys) != len(ids):
            raise HTTPException(404, "Transaction unavailable")
        if len(keys) == 1:
            return {"link": keys[0]}
        digest = hashlib.sha256("".join(sorted(keys)).encode()).hexdigest()
        found = c.execute(
            "SELECT CAST(id AS TEXT) AS id FROM transaction_selections"
            " WHERE user_id=? AND digest=?",
            (user.id, digest),
        ).fetchone()
        if found is None:
            key = new_uuid7()
            c.execute(
                "INSERT INTO transaction_selections(id,user_id,digest,size) VALUES(?,?,?,?)",
                (key, user.id, digest, len(keys)),
            )
            c.executemany(
                "INSERT INTO transaction_selection_items(selection_id,transaction_uid) VALUES(?,?)",
                [(key, k) for k in keys],
            )
            c.commit()
        else:
            key = row_str(found, "id")
        return {"link": base64.urlsafe_b64encode(UUID(key).bytes).decode().rstrip("=")}
    finally:
        c.close()


@router.get("/{link}")
def resolve_link(link: str, user: User) -> dict[str, list[int] | int]:
    """
    Resolve only rows that still belong to the authenticated user.
    """
    c = conn()
    try:
        if len(link) == UUID_LENGTH:
            key = str(UUID(link))
            rows = c.execute(
                "SELECT t.id FROM transactions t JOIN accounts a ON a.id=t.account_id"
                " WHERE t.uid=? AND a.user_id=?",
                (key, user.id),
            ).fetchall()
            if not rows:
                raise HTTPException(404, "Link unavailable")
            size = 1
        elif len(link) == SLUG_LENGTH:
            key = str(UUID(bytes=base64.b64decode(link + "==", altchars=b"-_", validate=True)))
            record = c.execute(
                "SELECT size FROM transaction_selections WHERE id=? AND user_id=?", (key, user.id)
            ).fetchone()
            if record is None:
                raise HTTPException(404, "Link unavailable")
            size = row_int(record, "size")
            rows = c.execute(
                "SELECT t.id FROM transaction_selection_items i"
                " JOIN transactions t ON t.uid=i.transaction_uid"
                " JOIN accounts a ON a.id=t.account_id"
                " WHERE i.selection_id=? AND a.user_id=?",
                (key, user.id),
            ).fetchall()
        else:
            raise HTTPException(404, "Link unavailable")
        return {"size": size, "ids": [row_int(r, "id") for r in rows]}
    except ValueError as exc:
        raise HTTPException(404, "Link unavailable") from exc
    finally:
        c.close()


def inspect_transaction_link(link: str, user: User) -> list[dict[str, int | str | None]]:
    """List the owner's selected transaction IDs and originating import batches."""
    ids = resolve_link(link, user)["ids"]
    c = conn()
    try:
        return [
            {
                "id": row_int(row, "id"),
                "source": row_str(row, "source"),
                "batchId": row_optional_int(row, "batch_id"),
                "importedAt": row_optional_str(row, "created_at"),
                "method": row_optional_str(row, "method"),
                "bank": row_optional_str(row, "bank"),
            }
            for row in c.execute(
                "SELECT t.id,t.source,b.id AS batch_id,b.created_at,b.source AS method,bc.bank"
                " FROM transactions t JOIN accounts a ON a.id=t.account_id"
                " LEFT JOIN import_batches b ON b.id=t.batch_id AND b.account_id=t.account_id"
                " LEFT JOIN bank_connections bc ON bc.id=b.connection_id AND bc.user_id=a.user_id"
                " WHERE a.user_id=? AND t.id IN (SELECT value FROM json_each(?)) ORDER BY t.id",
                (user.id, json.dumps(ids)),
            )
        ]
    finally:
        c.close()
