# Copyright (c) 2026
"""Explicit, atomic repair for T-Bank detail rows stored under a next-day heading."""

from typing import Annotated

from fastapi import Depends, HTTPException
from pydantic import ConfigDict, Field
from pydantic.dataclasses import dataclass

from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.connectors.bank_links import tbank_operation_stamp
from monori.server.app.db import begin_write
from monori.server.app.db_records import row_str
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.deps import conn


@dataclass(config=ConfigDict(extra="forbid"))
class DuplicatePair:
    """Keep the precise statement row, removing only its linked midnight copy."""

    keep: int = Field(gt=0, strict=True)
    remove: int = Field(gt=0, strict=True)


@dataclass(config=ConfigDict(extra="forbid"))
class Repair:
    """Validate the entire list before applying any changes."""

    pairs: list[DuplicatePair] = Field(min_length=1, max_length=50, strict=True)
    apply: bool = Field(default=False, strict=True)


def _reference(c: DatabaseConnection, uid: int, pair: DuplicatePair) -> str:
    row = c.execute(
        """
        SELECT d.bank_operation, d.date AS heading, t.date AS stamp
        FROM transactions t JOIN transactions d ON d.account_id=t.account_id
        JOIN accounts a ON a.id=t.account_id
        JOIN import_batches b ON b.id=t.batch_id AND b.account_id=t.account_id
        JOIN import_batches old ON old.id=d.batch_id AND old.account_id=d.account_id
        JOIN bank_connections bc ON bc.id=b.connection_id AND bc.user_id=a.user_id
        WHERE a.user_id=? AND t.id=? AND d.id=? AND bc.bank='tbank'
          AND old.connection_id=b.connection_id AND old.id<>b.id
          AND t.source='sync' AND d.source='sync'
          AND t.bank_operation IS NULL AND d.bank_operation LIKE 'tbank:detail:%'
          AND t.amount=d.amount AND t.description=d.description
          AND COALESCE(NULLIF(t.currency,''),a.currency)=COALESCE(NULLIF(d.currency,''),a.currency)
          AND t.hidden=d.hidden AND t.comment=d.comment AND t.bank_category=d.bank_category
          AND (t.category_id=d.category_id OR (t.category_id IS NULL AND d.category_id IS NULL))
          AND (d.card='' OR d.card=t.card) AND (d.mcc='' OR d.mcc=t.mcc)
          AND t.transfer_id IS NULL AND d.transfer_id IS NULL
          AND NOT EXISTS (SELECT 1 FROM splits WHERE transaction_id IN (t.id,d.id))
          AND NOT EXISTS (SELECT 1 FROM refund_links WHERE refund_tx_id IN (t.id,d.id)
                          OR original_tx_id IN (t.id,d.id))
          AND NOT EXISTS (SELECT 1 FROM transfers WHERE out_tx_id IN (t.id,d.id)
                          OR in_tx_id IN (t.id,d.id))
          AND NOT EXISTS (SELECT 1 FROM transactions x WHERE x.account_id=t.account_id
                          AND x.id NOT IN (t.id,d.id) AND (x.bank_operation=d.bank_operation
                          OR (x.date=t.date AND x.amount=t.amount AND x.description=t.description)))
        """,
        (uid, pair.keep, pair.remove),
    ).fetchone()
    if row is not None:
        ref = row_str(row, "bank_operation")
        stamp, heading = row_str(row, "stamp"), row_str(row, "heading")
        if stamp[:10] < heading[:10] and tbank_operation_stamp(heading, ref) == stamp:
            return ref
    raise HTTPException(409, "Not an unambiguous next-day T-Bank duplicate")


def merge_tbank_duplicates(
    body: Repair, user: Annotated[AuthenticatedUser, Depends(current_user)]
) -> dict[str, list[int] | bool]:
    """Preview exact T-Bank duplicates. Only apply after confirmation: deletes remove IDs."""
    ids = {i for p in body.pairs for i in (p.keep, p.remove)}
    if len(ids) != 2 * len(body.pairs):
        raise HTTPException(422, "Duplicate pairs must be disjoint")
    c = conn()
    try:
        begin_write(c)
        refs = [_reference(c, user.id, pair) for pair in body.pairs]
        if body.apply:
            for pair, ref in zip(body.pairs, refs, strict=True):
                c.execute(
                    "UPDATE transactions SET bank_operation=? WHERE id=?",
                    (ref, pair.keep),
                )
                c.execute(
                    "INSERT INTO transfer_rejections(out_tx_id,in_tx_id)"
                    " SELECT CASE WHEN out_tx_id=? THEN ? ELSE out_tx_id END,"
                    " CASE WHEN in_tx_id=? THEN ? ELSE in_tx_id END FROM transfer_rejections"
                    " WHERE out_tx_id=? OR in_tx_id=? ON CONFLICT DO NOTHING",
                    (pair.remove, pair.keep, pair.remove, pair.keep, pair.remove, pair.remove),
                )
                c.execute("DELETE FROM transactions WHERE id=?", (pair.remove,))
            c.commit()
        return {"kept": [p.keep for p in body.pairs], "applied": body.apply}
    finally:
        c.close()
