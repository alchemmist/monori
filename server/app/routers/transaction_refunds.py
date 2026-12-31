# Copyright (c) 2026
"""Manage refund suggestions and links, including split credits."""

import json
from collections.abc import Sequence
from dataclasses import replace
from typing import Annotated

import monori_mfk
from fastapi import APIRouter, Depends, HTTPException
from pydantic import TypeAdapter

from monori.server.app import db as dbmod
from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.db import begin_write
from monori.server.app.db_records import (
    TransactionRecord,
    db_int,
    row_int,
    row_str,
)
from monori.server.app.db_types import DatabaseRow
from monori.server.app.deps import (
    SplitResponse,
    TransactionResponse,
    conn,
    serialize_transactions,
)
from monori.server.app.importer import tx_hash
from monori.server.app.routers.transaction_checks import (
    _owned_transaction,
    _resolve_category,
    _serialized_splits,
    _validate_links,
)
from monori.server.app.routers.transactions_models import (
    RefundBody,
    RefundLinkResponse,
    RefundSuggestionsResponse,
    RefundUnlinkResponse,
)

router = APIRouter()


def _eligible_parts(
    c: dbmod.DatabaseConnection,
    uid: int,
    refund: TransactionRecord,
    candidates: list[TransactionResponse],
) -> dict[str, list[str | None]]:
    purchases: list[tuple[int, str | None, int]] = []
    for t in candidates:
        if t.splits:
            purchases.extend((t.id, p.uid, p.amount) for p in t.splits)
        else:
            purchases.append((t.id, None, t.amount))
    linked = [
        (row_int(r, "original_tx_id"), r["part"], row_int(r, "amount"))
        for r in c.execute(
            "SELECT r.original_tx_id,CAST(r.part_uid AS TEXT) AS part,t.amount FROM refund_links r"
            " JOIN transactions t ON t.id=r.refund_tx_id JOIN accounts a ON a.id=t.account_id"
            " WHERE a.user_id=? AND t.id<>?",
            (uid, refund.id),
        )
    ]
    query = {"eligible": {"credit": refund.amount, "purchases": purchases, "linked": linked}}
    result = json.loads(monori_mfk.calculate(json.dumps(query)))
    if "error" in result:
        raise HTTPException(422, result["error"]["code"])
    return TypeAdapter(dict[str, list[str | None]]).validate_python(result["value"])


def _source_part(c: dbmod.DatabaseConnection, tx_id: int, source_uid: str) -> SplitResponse:
    for part in _serialized_splits(c, tx_id):
        if part.uid == source_uid and part.amount > 0:
            return part
    raise HTTPException(409, "refund part changed; reload the transaction")


def _extract_credit(c: dbmod.DatabaseConnection, tx: TransactionRecord, body: RefundBody) -> int:
    """Move a saved allocation to its own credit within the link transaction."""
    if body.source_uid is None:
        if body.source_amount is not None:
            raise HTTPException(400, "select a refund part")
        return tx.id
    part = _source_part(c, tx.id, body.source_uid)
    if part.amount != body.source_amount or part.amount >= tx.amount:
        raise HTTPException(409, "refund amount changed; reload the transaction")
    deleted = c.execute(
        "DELETE FROM splits WHERE id=? AND transaction_id=? AND amount=?",
        (part.id, tx.id, part.amount),
    )
    remaining = _serialized_splits(c, tx.id)
    if deleted.rowcount != 1 or sum(p.amount for p in remaining) != tx.amount - part.amount:
        raise HTTPException(409, "split changed; reload the transaction")
    if len(remaining) == 1:
        last = remaining[0]
        c.execute("DELETE FROM splits WHERE transaction_id=?", (tx.id,))
        c.execute(
            "UPDATE transactions SET category_id=?, comment=? WHERE id=?",
            (last.category_id, "\n".join(filter(None, [tx.comment, last.comment])), tx.id),
        )
    c.execute(
        "UPDATE transactions SET amount=amount-?, base_amount=NULL WHERE id=?",
        (part.amount, tx.id),
    )
    cur = c.execute(
        "INSERT INTO transactions (date, amount, description, bank_category, mcc, account_id,"
        " comment, hash, source, currency, card, hidden) VALUES (?,?,?,?,?,?,?,?,'manual',?,?,?)",
        (
            tx.date,
            part.amount,
            tx.description,
            tx.bank_category,
            tx.mcc,
            tx.account_id,
            part.comment,
            tx_hash(tx.account_id, tx.date, part.amount, tx.description),
            tx.currency,
            tx.card,
            int(tx.hidden),
        ),
    )
    return db_int(cur.lastrowid, "refund_tx_id")


def _suggestion_credit(
    c: dbmod.DatabaseConnection, refund: TransactionRecord, source_uid: str | None
) -> TransactionRecord:
    if source_uid is not None:
        return replace(refund, amount=_source_part(c, refund.id, source_uid).amount)
    if c.execute("SELECT 1 FROM splits WHERE transaction_id=? LIMIT 1", (refund.id,)).fetchone():
        raise HTTPException(400, "split transactions cannot be refunds")
    return refund


@router.get("/{refund_tx_id}/refund-suggestions")
def refund_suggestions(
    refund_tx_id: int,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    *,
    include_all: bool = False,
    source_uid: str | None = None,
) -> RefundSuggestionsResponse:
    """
    Suggest purchases, or return every eligible purchase for manual selection.
    """
    uid = user.id
    c = conn()
    try:
        refund = _owned_transaction(c, refund_tx_id, uid)
        if refund is None:
            raise HTTPException(404, "transaction not found")
        if refund.amount <= 0:
            raise HTTPException(400, "only a positive transaction can be a refund")
        if refund.transfer_id is not None:
            raise HTTPException(400, "transfer transactions cannot be refunds")
        refund = _suggestion_credit(c, refund, source_uid)
        current = c.execute(
            "SELECT original_tx_id FROM refund_links WHERE refund_tx_id=?",
            (refund_tx_id,),
        ).fetchone()
        current_id = row_int(current, "original_tx_id") if current is not None else None
        rows = c.execute(
            "SELECT t.* FROM transactions t JOIN accounts a ON a.id=t.account_id"
            " JOIN accounts b ON b.id=? AND b.currency=a.currency"
            " AND a.off_budget=b.off_budget"
            " WHERE a.user_id=? AND t.amount<0 AND t.date<=? AND t.transfer_id IS NULL"
            " AND (t.category_id IS NULL OR EXISTS (SELECT 1 FROM categories c"
            " JOIN category_groups g ON g.id=c.group_id"
            " JOIN category_group_types gt ON gt.id=g.type_id"
            " WHERE c.id=t.category_id AND gt.transaction_sign=-1))"
            " ORDER BY t.date DESC,t.id DESC",
            (refund.account_id, uid, refund.date),
        ).fetchall()
        suggestions = _prioritize(rows, refund, current_id, include_all=include_all)
        candidates = serialize_transactions(c.cursor(), suggestions)
        eligible = _eligible_parts(c, uid, refund, candidates)
        selected = []
        for candidate in candidates:
            if str(candidate.id) not in eligible:
                continue
            parts = eligible[str(candidate.id)]
            candidate.splits[:] = [p for p in candidate.splits if p.uid in parts]
            selected.append(candidate)
        return RefundSuggestionsResponse(rows=selected)
    finally:
        c.close()


@router.put("/{refund_tx_id}/refund")
def link_refund(
    refund_tx_id: int,
    body: RefundBody,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> RefundLinkResponse:
    """
    Link a positive transaction to its original purchase.
    """
    uid = user.id
    c = conn()
    try:
        begin_write(c)
        refund = _owned_transaction(c, refund_tx_id, uid)
        original = _owned_transaction(c, body.original_id, uid)
        if refund is None or original is None:
            raise HTTPException(404, "transaction not found")
        if refund.amount <= 0 or original.amount >= 0:
            raise HTTPException(400, "a refund must link a positive transaction to a purchase")
        if refund.transfer_id is not None or original.transfer_id is not None:
            raise HTTPException(400, "transfer transactions cannot be refunds")
        refund_tx_id = _extract_credit(c, refund, body)
        if c.execute("SELECT 1 FROM splits WHERE transaction_id=?", (refund_tx_id,)).fetchone():
            raise HTTPException(400, "split transactions cannot be refunds")
        category = _purchase_category(c, uid, original, body)
        c.execute(
            "INSERT INTO refund_links (refund_tx_id,original_tx_id,part_uid) VALUES (?,?,?)"
            " ON CONFLICT(refund_tx_id) DO UPDATE SET original_tx_id=excluded.original_tx_id,"
            " part_uid=excluded.part_uid",
            (refund_tx_id, body.original_id, body.part_uid),
        )
        _validate_links(c, body.original_id)
        if body.part_uid is not None:
            c.execute("UPDATE transactions SET category_id=? WHERE id=?", (category, refund_tx_id))
        c.commit()
        return RefundLinkResponse(
            ok=True,
            refund_of_id=body.original_id,
            refund_part_id=body.part_uid,
            category_id=category,
        )
    finally:
        c.close()


@router.delete("/{refund_tx_id}/refund")
def unlink_refund(
    refund_tx_id: int,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> RefundUnlinkResponse:
    """
    Remove a refund link and clear its inherited category.
    """
    uid = user.id
    c = conn()
    try:
        begin_write(c)
        refund = _owned_transaction(c, refund_tx_id, uid)
        if refund is None:
            raise HTTPException(404, "transaction not found")
        deleted = c.execute(
            "DELETE FROM refund_links WHERE refund_tx_id=?",
            (refund_tx_id,),
        ).rowcount
        if not deleted:
            raise HTTPException(404, "refund link not found")
        c.commit()
        return RefundUnlinkResponse(ok=True, category_id=None)
    finally:
        c.close()


def _prioritize(
    rows: Sequence[DatabaseRow],
    refund: TransactionRecord,
    current_id: int | None,
    *,
    include_all: bool,
) -> list[DatabaseRow]:

    descriptions = [refund.description, *(row_str(row, "description") for row in rows)]
    result = json.loads(monori_mfk.calculate(json.dumps({"refund_keys": descriptions})))
    key, *keys = TypeAdapter(list[str]).validate_python(result["value"])
    matches = []
    others = []
    for row, merchant in zip(rows, keys, strict=True):
        if key and merchant == key:
            matches.append(row)
        elif (
            include_all
            or row_int(row, "id") == current_id
            or -row_int(row, "amount") == refund.amount
        ):
            others.append(row)
    return matches + others


def _purchase_category(
    c: dbmod.DatabaseConnection, uid: int, original: TransactionRecord, body: RefundBody
) -> int | None:

    parts = {
        row_str(r, "uid"): (row_int(r, "category_id"), row_int(r, "amount"))
        for r in c.execute(
            "SELECT CAST(uid AS TEXT) AS uid, category_id, amount"
            " FROM splits WHERE transaction_id=?",
            (body.original_id,),
        )
    }
    category, debit = original.category_id, original.amount
    if body.part_uid is not None:
        if body.part_uid not in parts:
            raise HTTPException(409, "split part not found on this purchase")
        category, debit = parts[body.part_uid]
    elif parts:
        raise HTTPException(400, "select one split part for the refund")
    if category is not None:
        _resolve_category(c, category, uid, debit)

    return category
