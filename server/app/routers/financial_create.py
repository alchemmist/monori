# Copyright (c) 2026
"""Durable, per-user receipts for manual transaction and transfer creation."""

import hashlib
import json
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header, HTTPException, Request

from monori.server.app.db import begin_write
from monori.server.app.db_records import row_str
from monori.server.app.db_types import DatabaseConnection


def idempotency_key(
    request: Request,
    key: Annotated[
        str | None, Header(alias="Idempotency-Key", description="One UUID per intended create")
    ] = None,
) -> str | None:
    """Accept one hyphenated UUID and normalize case before lookup."""
    if key is None:
        return None
    try:
        normalized = str(UUID(key))
    except ValueError:
        raise HTTPException(422, "invalid idempotency key") from None
    if normalized != key.lower() or len(request.headers.getlist("Idempotency-Key")) != 1:
        raise HTTPException(422, "invalid idempotency key")
    return normalized


IdempotencyKey = Annotated[str | None, Depends(idempotency_key)]


class FinancialCreate:
    """Look up and record a validated request inside the caller's single write transaction."""

    def __init__(
        self, user_id: int, key: str | None, operation: str, fields: dict[str, str | int | None]
    ) -> None:
        """Bind every validated field, including defaults, independently of JSON key order."""
        self.user_id = user_id
        self.key = key
        if key is not None:
            payload = json.dumps([operation, fields], sort_keys=True, separators=(",", ":"))
            self.request_hash = hashlib.sha256(payload.encode()).hexdigest()

    def replay(self, c: DatabaseConnection) -> str | None:
        """Serialize concurrent attempts before checking the receipt or resolving accounts."""
        begin_write(c)
        if self.key is None:
            return None
        row = c.execute(
            "SELECT request_hash, result_id FROM financial_create_receipts"
            " WHERE user_id=? AND idempotency_key=?",
            (self.user_id, self.key),
        ).fetchone()
        if row is None:
            return None
        if row["request_hash"] != self.request_hash:
            raise HTTPException(409, "idempotency key already used for a different request")
        return row_str(row, "result_id")

    def record(self, c: DatabaseConnection, result_id: str | int) -> None:
        """Keep the original response ID even if the user later removes the ledger entry."""
        if self.key is not None:
            c.execute(
                "INSERT INTO financial_create_receipts"
                " (user_id,idempotency_key,request_hash,result_id) VALUES (?,?,?,?)",
                (self.user_id, self.key, self.request_hash, str(result_id)),
            )
