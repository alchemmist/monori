# Copyright (c) 2026
"""Provide backend functionality."""

import json
import sqlite3
from dataclasses import replace
from typing import Annotated

import monori_mfk
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import ConfigDict, Field, TypeAdapter
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.server.app import db as dbmod
from monori.server.app import load_trace
from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.db import begin_write
from monori.server.app.db_records import (
    CategorySignRecord,
    SplitRecord,
    TransactionRecord,
    db_int,
    row_int,
    row_str,
)
from monori.server.app.deps import (
    SPLITS_BY_TRANSACTION,
    IdResponse,
    SplitResponse,
    TransactionResponse,
    conn,
    serialize_split,
    serialize_transactions,
)
from monori.server.app.importer import tx_hash
from monori.server.app.transfer_service import detach_leg
from monori.server.app.value_types import Money, TransactionDate

router = APIRouter(prefix="/api/transactions", tags=["transactions"])


_CONFIG = ConfigDict(extra="forbid", populate_by_name=True)


@pydantic_dataclass(config=_CONFIG)
class TxCreate:
    """Represent TxCreate."""

    date: TransactionDate
    amount: Money
    account_id: int = Field(alias="accountId")
    description: str = ""
    currency: str = Field(default="", pattern="^([A-Z]{3})?$")
    card: str = Field(default="", pattern=r"^(\*[0-9]{4})?$")
    bank_category: str = Field(default="", alias="bankCategory")
    mcc: str = ""
    category_id: int | None = Field(default=None, alias="categoryId")
    comment: str = ""


@pydantic_dataclass(config=_CONFIG)
class TxPatch:
    """Represent TxPatch."""

    date: TransactionDate | None = None
    amount: Money | None = None
    account_id: int | None = Field(default=None, alias="accountId")
    description: str | None = None
    bank_category: str | None = Field(default=None, alias="bankCategory")
    mcc: str | None = None
    category_id: int | None = Field(default=None, alias="categoryId")
    comment: str | None = None
    hidden: bool | None = None


@pydantic_dataclass(config=_CONFIG)
class BulkBody:
    """Represent BulkBody."""

    action: str
    ids: list[int]
    expected: list[str | None] | None = None
    category_id: int | None = Field(default=None, alias="categoryId")


@pydantic_dataclass(config=_CONFIG)
class SplitPart:
    """Represent SplitPart."""

    uid: str | None = Field(default=None, kw_only=True)

    amount: Money
    category_id: int = Field(alias="categoryId")
    comment: str = ""


@pydantic_dataclass(config=_CONFIG)
class SplitBody:
    """Represent SplitBody."""

    parts: list[SplitPart]


@pydantic_dataclass(config=_CONFIG)
class RefundBody:
    """
    Represent a refund link request.
    """

    original_id: int = Field(alias="originalId")
    part_uid: str | None = Field(default=None, alias="partUid")


@pydantic_dataclass(config=_CONFIG)
class TransactionListResponse:
    """Represent TransactionListResponse."""

    total: int
    rows: list[TransactionResponse]


@pydantic_dataclass(config=_CONFIG)
class TransactionListFilters:
    """Represent query parameters for the transaction list."""

    from_: Annotated[str | None, Query(alias="from")] = None
    to: str | None = None
    category_id: Annotated[int | None, Query(alias="categoryId")] = None
    account_id: Annotated[int | None, Query(alias="accountId")] = None
    uncategorized: bool = False
    hidden: bool = False
    q: str | None = None
    limit: Annotated[int, Query(ge=1, le=5000)] = 100
    offset: Annotated[int, Query(ge=0)] = 0


@pydantic_dataclass(config=_CONFIG)
class OkResponse:
    """Represent OkResponse."""

    ok: bool


@pydantic_dataclass(config=_CONFIG)
class SplitsResponse:
    """Represent SplitsResponse."""

    splits: list[SplitResponse]


@pydantic_dataclass(config=_CONFIG)
class BulkResponse:
    """Represent BulkResponse."""

    affected: int


@pydantic_dataclass(config=_CONFIG)
class RefundLinkResponse:
    """
    Represent a linked refund.
    """

    ok: bool
    refund_of_id: int = Field(serialization_alias="refundOfId")
    refund_part_id: str | None = Field(serialization_alias="refundPartId")
    category_id: int | None = Field(serialization_alias="categoryId")


@pydantic_dataclass(config=_CONFIG)
class RefundUnlinkResponse:
    """
    Represent an unlinked refund.
    """

    ok: bool
    category_id: int | None = Field(serialization_alias="categoryId")


@pydantic_dataclass(config=_CONFIG)
class RefundSuggestionsResponse:
    """
    Represent candidate purchases for a refund.
    """

    rows: list[TransactionResponse]


def _validate_category_type(transaction_sign: int, amount: int, *, is_refund: bool = False) -> None:
    if amount < 0 and transaction_sign != -1:
        raise HTTPException(400, "expense transaction requires an expense category")
    if amount > 0 and not is_refund and transaction_sign != 1:
        raise HTTPException(400, "income transaction requires an income category")
    if amount > 0 and is_refund and transaction_sign != -1:
        raise HTTPException(400, "linked refund requires an expense category")


def _resolve_category(
    c: dbmod.DatabaseConnection,
    category_id: int | None,
    uid: int,
    amount: int | None = None,
    *,
    is_refund: bool = False,
) -> int | None:
    """0 (or None handled by caller) means uncategorized; else must exist."""
    if category_id in (None, 0):
        return None
    category = c.execute(
        "SELECT c.id, t.transaction_sign FROM categories c"
        " JOIN category_groups g ON g.id = c.group_id"
        " JOIN category_group_types t ON t.id=g.type_id"
        " WHERE c.id=? AND g.user_id=?",
        (category_id, uid),
    ).fetchone()
    if not category:
        raise HTTPException(400, "unknown category")
    if amount is not None:
        _validate_category_type(
            CategorySignRecord.from_row(category).transaction_sign,
            amount,
            is_refund=is_refund,
        )
    return category_id


def _owned_transaction(
    c: dbmod.DatabaseConnection, tx_id: int, uid: int
) -> TransactionRecord | None:
    row = c.execute(
        "SELECT t.* FROM transactions t JOIN accounts a ON a.id=t.account_id"
        " WHERE t.id=? AND a.user_id=?",
        (tx_id, uid),
    ).fetchone()
    return None if row is None else TransactionRecord.from_row(row)


def _validate_links(c: dbmod.DatabaseConnection, purchase: int) -> None:
    """Replay persisted credits, including hidden ones, per exact target before commit."""
    requests: dict[str, dict[str, str]] = {}
    linked_credits: dict[str, list[dict[str, str]]] = {}
    for row in c.execute(
        """
        SELECT p.date AS purchased, COALESCE(s.amount,p.amount) AS debit,
        p.account_id AS bank, a.currency AS currency, CAST(r.part_uid AS TEXT) AS part,
        t.id, t.date, COALESCE(r.credit,t.amount) AS amount, t.account_id,
        b.currency AS credit_currency,
        CAST(r.source_uid AS TEXT) AS source_uid,s.id AS split_id FROM refund_credits r
        JOIN transactions p ON p.id=r.original_tx_id JOIN accounts a ON a.id=p.account_id
        JOIN transactions t ON t.id=r.refund_tx_id JOIN accounts b ON b.id=t.account_id
        LEFT JOIN splits s ON s.uid=r.part_uid AND s.transaction_id=p.id
        WHERE p.id=?
        """,
        (purchase,),
    ):
        if row["part"] is not None and row["split_id"] is None:
            raise HTTPException(409, "linked split part no longer exists")
        part = row_str(row, "part") if row["part"] is not None else "whole"
        purchased = row_str(row, "purchased")
        posted = row_str(row, "date")
        if posted < purchased:
            raise HTTPException(400, "a refund cannot predate its original purchase")
        requests[part] = {
            "id": str(purchase),
            "account": str(row_int(row, "bank")),
            "date": purchased[:10],
            "amount": str(row_int(row, "debit")),
            "currency": row_str(row, "currency"),
        }
        linked_credits.setdefault(part, []).append(
            {
                "id": row_str(row, "source_uid")
                if row["source_uid"] is not None
                else str(row_int(row, "id")),
                "account": str(row_int(row, "account_id")),
                "date": posted[:10],
                "amount": str(row_int(row, "amount")),
                "currency": row_str(row, "credit_currency"),
            }
        )
    for part, debit in requests.items():
        request = {"purchase": debit, "category": part, "refunds": linked_credits[part]}
        response = json.loads(monori_mfk.calculate(json.dumps(request)))
        if "error" in response:
            code = response["error"]["code"]
            raise HTTPException(
                400,
                "refunds cannot exceed the original purchase"
                if code == "refund_exceeds_purchase"
                else code,
            )


def _edited_category(
    c: dbmod.DatabaseConnection,
    patch: TxPatch,
    transaction: TransactionRecord,
    amount: int,
    uid: int,
) -> int | None:
    is_refund = (
        c.execute("SELECT 1 FROM refund_links WHERE refund_tx_id=?", (transaction.id,)).fetchone()
        is not None
    )
    category = transaction.category_id
    if patch.category_id is not None:
        if c.execute("SELECT 1 FROM splits WHERE transaction_id=?", (transaction.id,)).fetchone():
            raise HTTPException(400, "remove the split before categorizing the parent")
        category = _resolve_category(c, patch.category_id, uid, amount, is_refund=is_refund)
        if is_refund:
            original_category = next(
                iter(
                    c.execute(
                        "SELECT COALESCE(s.category_id,t.category_id) FROM refund_links r"
                        " LEFT JOIN splits s ON s.uid=r.part_uid"
                        " JOIN transactions t ON t.id=r.original_tx_id WHERE r.refund_tx_id=?",
                        (transaction.id,),
                    )
                )
            )[0]
            if category != original_category:
                raise HTTPException(400, "refund category must match the original purchase")
    elif patch.amount is not None and category is not None:
        _resolve_category(c, category, uid, amount, is_refund=is_refund)
    return category


def _resolve_account(c: dbmod.DatabaseConnection, account_id: int, uid: int) -> int:
    if not c.execute(
        "SELECT id FROM accounts WHERE id=? AND user_id=?",
        (account_id, uid),
    ).fetchone():
        raise HTTPException(400, "unknown account")
    return account_id


@router.get("")
def list_transactions(
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    filters: Annotated[TransactionListFilters, Depends()],
) -> TransactionListResponse:
    """Handle list transactions."""
    uid = user.id
    params = {
        "uid": uid,
        "from": filters.from_,
        "to": filters.to,
        "uncat": 1 if filters.uncategorized else 0,
        "hidden": 1 if filters.hidden else 0,
        "cat": filters.category_id,
        "acct": filters.account_id,
        "q": f"%{filters.q.lower()}%" if filters.q else None,
        "limit": filters.limit,
        "offset": filters.offset,
    }
    c = conn()
    try:
        where = """
            FROM transactions
            WHERE account_id IN (SELECT id FROM accounts WHERE user_id=:uid)
              AND hidden = :hidden
              AND (:from IS NULL OR date(date) >= date(:from))
              AND (:to IS NULL OR date(date) <= date(:to))
              AND (:uncat = 0 OR (category_id IS NULL AND NOT EXISTS (
                    SELECT 1 FROM splits s WHERE s.transaction_id=transactions.id
                  )))
              AND (:uncat = 1 OR :cat IS NULL OR category_id = :cat OR EXISTS (
                    SELECT 1 FROM splits s
                    WHERE s.transaction_id=transactions.id AND s.category_id=:cat
                  ))
              AND (:acct IS NULL OR account_id = :acct)
              AND (:q IS NULL OR LOWER(description) LIKE :q)
        """
        with load_trace.stage("db.transactions.count"):
            count_row = c.execute("SELECT COUNT(*)" + where, params).fetchone()
        if count_row is None:
            msg = "transaction count query returned no row"
            raise RuntimeError(msg)
        total = db_int(count_row[0], "transaction count")
        order = " ORDER BY date DESC, id DESC"
        page = where + order + " LIMIT :limit OFFSET :offset"
        if isinstance(c, sqlite3.Connection) and filters.offset >= filters.limit:
            prefix = "SELECT * FROM transactions WHERE id IN (SELECT id"
            query = prefix + page + ")" + order
        else:
            query = "SELECT *" + page
        with load_trace.stage("db.transactions.page"):
            rows = c.execute(query, params)
            cursor = c.cursor()
            with load_trace.stage("transactions.hydrate"):
                return TransactionListResponse(
                    total=total, rows=serialize_transactions(cursor, rows)
                )
    finally:
        c.close()


@router.post("")
def create_transaction(
    body: TxCreate,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> IdResponse:
    """Handle create transaction."""
    uid = user.id
    c = conn()
    try:
        category = _resolve_category(c, body.category_id, uid, body.amount)
        account = _resolve_account(c, body.account_id, uid)
        cur = c.execute(
            """INSERT INTO transactions
               (date, amount, description, bank_category, mcc, category_id, account_id,
                comment, hash, source, currency, card)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'manual', ?, ?)""",
            (
                body.date,
                body.amount,
                body.description,
                body.bank_category,
                body.mcc,
                category,
                account,
                body.comment,
                tx_hash(account, body.date, body.amount, body.description),
                body.currency,
                body.card,
            ),
        )
        c.commit()
        return IdResponse(id=cur.lastrowid)
    finally:
        c.close()


@router.patch("/{tx_id}")
def patch_transaction(
    tx_id: int,
    patch: TxPatch,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> OkResponse:
    """Handle patch transaction."""
    uid = user.id
    c = conn()
    try:
        begin_write(c)
        row = c.execute(
            "SELECT t.* FROM transactions t JOIN accounts a ON a.id = t.account_id"
            " WHERE t.id=? AND a.user_id=?",
            (tx_id, uid),
        ).fetchone()
        if not row:
            raise HTTPException(404, "transaction not found")
        transaction = TransactionRecord.from_row(row)
        date = patch.date if patch.date is not None else transaction.date
        amount = patch.amount if patch.amount is not None else transaction.amount
        if transaction.transfer_id is not None:
            if amount != transaction.amount:
                raise HTTPException(400, "split the transfer before changing its amount")
            if patch.account_id not in (None, transaction.account_id):
                raise HTTPException(400, "split the transfer before changing its account")
            if patch.category_id not in (None, 0):
                raise HTTPException(400, "transfers must stay uncategorized")
        link = c.execute(
            "SELECT original_tx_id FROM refund_links WHERE refund_tx_id=?", (tx_id,)
        ).fetchone()
        is_refund = link is not None
        if is_refund and amount <= 0:
            raise HTTPException(400, "a linked refund must remain positive")
        if (
            amount != transaction.amount
            and c.execute("SELECT 1 FROM splits WHERE transaction_id=?", (tx_id,)).fetchone()
        ):
            raise HTTPException(400, "edit the split parts before changing the total amount")
        description = (
            patch.description if patch.description is not None else transaction.description
        )
        bank_category = (
            patch.bank_category if patch.bank_category is not None else transaction.bank_category
        )
        mcc = patch.mcc if patch.mcc is not None else transaction.mcc
        comment = patch.comment if patch.comment is not None else transaction.comment
        category = _edited_category(
            c,
            patch,
            transaction,
            amount,
            uid,
        )
        account = transaction.account_id
        if patch.account_id is not None:
            account = _resolve_account(c, patch.account_id, uid)
        hidden = int(patch.hidden) if patch.hidden is not None else int(transaction.hidden)
        c.execute(
            """
            UPDATE transactions
               SET date=?, amount=?, description=?, bank_category=?, mcc=?, category_id=?,
                   account_id=?, comment=?, hidden=?, hash=?
               WHERE id=?
            """,
            (
                date,
                amount,
                description,
                bank_category,
                mcc,
                category,
                account,
                comment,
                hidden,
                tx_hash(account, date, amount, description),
                tx_id,
            ),
        )
        _validate_edited_links(c, tx_id)
        if not is_refund and category != transaction.category_id:
            c.execute(
                "UPDATE transactions SET category_id=? WHERE id IN"
                " (SELECT refund_tx_id FROM refund_links WHERE original_tx_id=?)",
                (category, tx_id),
            )
        c.commit()
        return OkResponse(ok=True)
    finally:
        c.close()


def _validate_edited_links(c: dbmod.DatabaseConnection, tx_id: int) -> None:
    _validate_links(c, tx_id)
    for target in c.execute(
        "SELECT DISTINCT original_tx_id FROM refund_credits WHERE refund_tx_id=?", (tx_id,)
    ):
        _validate_links(c, row_int(target, "original_tx_id"))


def _credit(
    c: dbmod.DatabaseConnection, refund: TransactionRecord, source_uid: str | None
) -> TransactionRecord:
    if source_uid is None:
        if c.execute("SELECT 1 FROM splits WHERE transaction_id=?", (refund.id,)).fetchone():
            raise HTTPException(400, "split transactions cannot be refunds")
        return refund
    part = c.execute(
        "SELECT amount FROM splits WHERE transaction_id=? AND CAST(uid AS TEXT)=?",
        (refund.id, source_uid),
    ).fetchone()
    if part is None:
        raise HTTPException(409, "refund source part no longer exists")
    return replace(refund, amount=row_int(part, "amount"))


def _eligible_parts(
    c: dbmod.DatabaseConnection,
    uid: int,
    refund: TransactionRecord,
    candidates: list[TransactionResponse],
    source_uid: str | None,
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
            "SELECT r.original_tx_id,CAST(r.part_uid AS TEXT) AS part,"
            " COALESCE(r.credit,t.amount) AS amount FROM refund_credits r"
            " JOIN transactions t ON t.id=r.refund_tx_id JOIN accounts a ON a.id=t.account_id"
            " WHERE a.user_id=? AND (t.id<>? OR COALESCE(CAST(r.source_uid AS TEXT),'')<>?)",
            (uid, refund.id, source_uid or ""),
        )
    ]
    query = {"eligible": {"credit": refund.amount, "purchases": purchases, "linked": linked}}
    result = json.loads(monori_mfk.calculate(json.dumps(query)))
    if "error" in result:
        raise HTTPException(422, result["error"]["code"])
    return TypeAdapter(dict[str, list[str | None]]).validate_python(result["value"])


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
        refund = _credit(c, refund, source_uid)
        current = c.execute(
            "SELECT original_tx_id FROM refund_credits WHERE refund_tx_id=?"
            " AND COALESCE(CAST(source_uid AS TEXT),'')=?",
            (refund_tx_id, source_uid or ""),
        ).fetchone()
        current_id = row_int(current, "original_tx_id") if current is not None else None
        rows = c.execute(
            "SELECT t.* FROM transactions t JOIN accounts a ON a.id=t.account_id"
            " JOIN accounts b ON b.id=? AND b.currency=a.currency"
            " WHERE a.user_id=? AND t.amount<0 AND t.date<=? AND t.transfer_id IS NULL"
            " AND (t.category_id IS NULL OR EXISTS (SELECT 1 FROM categories c"
            " JOIN category_groups g ON g.id=c.group_id"
            " JOIN category_group_types gt ON gt.id=g.type_id"
            " WHERE c.id=t.category_id AND gt.transaction_sign=-1))"
            " ORDER BY t.date DESC,t.id DESC",
            (refund.account_id, uid, refund.date),
        ).fetchall()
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
        suggestions = matches + others
        candidates = serialize_transactions(c.cursor(), suggestions)
        eligible = _eligible_parts(c, uid, refund, candidates, source_uid)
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
    source_uid: str | None = None,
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
        _credit(c, refund, source_uid)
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
        if source_uid is not None:
            c.execute(
                "INSERT INTO split_refunds(source_uid,original_tx_id,part_uid) VALUES (?,?,?)"
                " ON CONFLICT(source_uid) DO UPDATE SET original_tx_id=excluded.original_tx_id,"
                " part_uid=excluded.part_uid",
                (source_uid, body.original_id, body.part_uid),
            )
        else:
            c.execute(
                "INSERT INTO refund_links (refund_tx_id,original_tx_id,part_uid) VALUES (?,?,?)"
                " ON CONFLICT(refund_tx_id) DO UPDATE SET original_tx_id=excluded.original_tx_id,"
                " part_uid=excluded.part_uid",
                (refund_tx_id, body.original_id, body.part_uid),
            )
        _validate_links(c, body.original_id)
        if source_uid is None and body.part_uid is not None:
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
    source_uid: str | None = None,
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
        if source_uid is not None:
            _credit(c, refund, source_uid)
            deleted = c.execute(
                "DELETE FROM split_refunds WHERE source_uid=?", (source_uid,)
            ).rowcount
        else:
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


@router.put("/{tx_id}/splits")
def replace_splits(
    tx_id: int,
    body: SplitBody,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> SplitsResponse:
    """Atomically replace every categorized part, or clear the split with an empty list."""
    uid = user.id
    c = conn()
    try:
        begin_write(c)
        transaction = _split_parent(c, tx_id, uid)
        _validate_split_parts(c, transaction, body.parts, uid)
        _replace_split_rows(c, tx_id, body.parts)
        _validate_links(c, tx_id)
        response = SplitsResponse(splits=_serialized_splits(c, tx_id))
        c.commit()
        return response
    finally:
        c.close()


def _split_parent(c: dbmod.DatabaseConnection, tx_id: int, uid: int) -> TransactionRecord:
    row = c.execute(
        "SELECT t.* FROM transactions t JOIN accounts a ON a.id=t.account_id"
        " WHERE t.id=? AND a.user_id=?",
        (tx_id, uid),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "transaction not found")
    transaction = TransactionRecord.from_row(row)
    if transaction.transfer_id is not None:
        raise HTTPException(400, "transfer transactions cannot be split")
    return transaction


def _validate_split_parts(
    c: dbmod.DatabaseConnection,
    transaction: TransactionRecord,
    parts: list[SplitPart],
    uid: int,
) -> None:
    if not parts:
        return
    if c.execute(
        """
        SELECT 1 FROM refund_credits WHERE (refund_tx_id=? AND source_uid IS NULL) OR
        (original_tx_id=? AND part_uid IS NULL) LIMIT 1
        """,
        (transaction.id, transaction.id),
    ).fetchone():
        raise HTTPException(400, "refund transactions cannot be split")
    request = {"split": {"total": transaction.amount, "parts": [p.amount for p in parts]}}
    result = json.loads(monori_mfk.calculate(json.dumps(request)))
    if "error" in result or not result["value"]["valid"]:
        raise HTTPException(
            400, "split requires at least two signed parts totaling the transaction amount"
        )
    for part in parts:
        _resolve_category(c, part.category_id, uid, part.amount)


def _replace_split_rows(c: dbmod.DatabaseConnection, tx_id: int, parts: list[SplitPart]) -> None:
    existing = {
        row_str(r, "uid"): row_int(r, "id")
        for r in c.execute(
            "SELECT id, CAST(uid AS TEXT) AS uid FROM splits WHERE transaction_id=?", (tx_id,)
        )
    }
    retained = [part.uid for part in parts if part.uid is not None]
    if len(set(retained)) != len(retained) or not set(retained).issubset(existing):
        raise HTTPException(409, "split parts changed; reload the transaction")
    for credit in c.execute(
        "SELECT CAST(uid AS TEXT) AS uid, amount, category_id FROM ledger_splits"
        " WHERE transaction_id=? AND original_tx_id IS NOT NULL",
        (tx_id,),
    ):
        if not any(
            p.uid == row_str(credit, "uid")
            and p.amount == row_int(credit, "amount")
            and p.category_id == row_int(credit, "category_id")
            for p in parts
        ):
            raise HTTPException(409, "unlink the refund before changing its source part")
    for target in c.execute(
        """
        SELECT CAST(s.uid AS TEXT) AS uid,s.category_id FROM splits s
        JOIN refund_credits r ON r.part_uid=s.uid WHERE s.transaction_id=?
        """,
        (tx_id,),
    ):
        if not any(
            p.uid == row_str(target, "uid") and p.category_id == row_int(target, "category_id")
            for p in parts
        ):
            raise HTTPException(409, "unlink the refund before deleting or recategorizing its part")
    c.execute("UPDATE splits SET sort=-sort-1 WHERE transaction_id=?", (tx_id,))
    for sort, part in enumerate(parts):
        if part.uid is not None:
            c.execute(
                "UPDATE splits SET category_id=?, amount=?, comment=?, sort=?"
                " WHERE id=? AND transaction_id=?",
                (part.category_id, part.amount, part.comment, sort, existing[part.uid], tx_id),
            )
            continue
        c.execute(
            "INSERT INTO splits"
            " (transaction_id, category_id, amount, comment, sort) VALUES (?, ?, ?, ?, ?)",
            (tx_id, part.category_id, part.amount, part.comment, sort),
        )
    c.execute("DELETE FROM splits WHERE transaction_id=? AND sort<0", (tx_id,))
    if parts:
        c.execute("UPDATE transactions SET category_id=NULL WHERE id=?", (tx_id,))


def _serialized_splits(c: dbmod.DatabaseConnection, tx_id: int) -> list[SplitResponse]:
    rows = c.execute(SPLITS_BY_TRANSACTION, (json.dumps([tx_id]),))
    return [serialize_split(SplitRecord.from_row(row)) for row in rows]


@router.delete("/{tx_id}")
def delete_transaction(
    tx_id: int,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> OkResponse:
    """Handle delete transaction."""
    uid = user.id
    c = conn()
    try:
        detach_leg(c, uid, tx_id)
        cur = c.execute(
            "DELETE FROM transactions WHERE id=?"
            " AND account_id IN (SELECT id FROM accounts WHERE user_id=?)",
            (tx_id, uid),
        )
        c.commit()
        if cur.rowcount == 0:
            raise HTTPException(404, "transaction not found")
        return OkResponse(ok=True)
    finally:
        c.close()


def _check_selection(c: dbmod.DatabaseConnection, uid: int, body: BulkBody) -> None:
    if body.expected is None:
        return
    if len(body.expected) != len(body.ids):
        raise HTTPException(400, "expected one transfer reference per transaction")
    for tx_id, expected in zip(body.ids, body.expected, strict=True):
        row = c.execute(
            "SELECT transfer_id FROM transactions WHERE id=?"
            " AND account_id IN (SELECT id FROM accounts WHERE user_id=?)",
            (tx_id, uid),
        ).fetchone()
        if row is None or row["transfer_id"] != expected:
            raise HTTPException(409, "Selection changed. Reload and select transactions again.")


def _bulk_visibility(c: dbmod.DatabaseConnection, uid: int, body: BulkBody) -> int:
    affected = 0
    for tx_id in dict.fromkeys(body.ids):
        affected += c.execute(
            "UPDATE transactions SET hidden=? WHERE id=? AND transfer_id IS NULL"
            " AND account_id IN (SELECT id FROM accounts WHERE user_id=?)",
            (int(body.action == "hide"), tx_id, uid),
        ).rowcount
    return affected


@router.post("/bulk")
def bulk_transactions(
    body: BulkBody,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> BulkResponse:
    """Handle bulk transactions."""
    uid = user.id
    if body.action not in ("categorize", "move", "delete", "hide", "unhide"):
        raise HTTPException(400, "unsupported bulk transaction action")
    c = conn()
    try:
        begin_write(c)
        _check_selection(c, uid, body)
        affected = 0
        if body.action in ("hide", "unhide"):
            affected = _bulk_visibility(c, uid, body)
        elif body.action == "delete":
            for tx_id in dict.fromkeys(body.ids):
                detach_leg(c, uid, tx_id)
                affected += c.execute(
                    "DELETE FROM transactions WHERE id=?"
                    " AND account_id IN (SELECT id FROM accounts WHERE user_id=?)",
                    (tx_id, uid),
                ).rowcount
        else:
            category = _resolve_category(c, body.category_id, uid)
            selected = set(body.ids)

            for tx_id in body.ids:
                row = c.execute(
                    "SELECT t.amount, (SELECT COUNT(*) FROM splits s"
                    " WHERE s.transaction_id=t.id) AS is_split"
                    ", EXISTS(SELECT 1 FROM refund_links r"
                    " WHERE r.refund_tx_id=t.id) AS is_refund"
                    ", (SELECT r.original_tx_id FROM refund_links r"
                    " WHERE r.refund_tx_id=t.id) AS original_id"
                    ", (SELECT COALESCE(s.category_id,original.category_id) FROM refund_links r"
                    " LEFT JOIN splits s ON s.uid=r.part_uid"
                    " JOIN transactions original ON original.id=r.original_tx_id"
                    " WHERE r.refund_tx_id=t.id) AS original_category"
                    " FROM transactions t JOIN accounts a ON a.id = t.account_id"
                    " WHERE t.id=? AND a.user_id=?",
                    (tx_id, uid),
                ).fetchone()
                if row is not None and db_int(row["is_split"], "is_split"):
                    raise HTTPException(400, "remove the split before categorizing the parent")
                if row is not None and category is not None:
                    _resolve_category(
                        c,
                        category,
                        uid,
                        row_int(row, "amount"),
                        is_refund=bool(row["is_refund"]),
                    )
                if (
                    row is not None
                    and row["original_id"] is not None
                    and row_int(row, "original_id") not in selected
                    and category != row["original_category"]
                ):
                    raise HTTPException(400, "refund category must match the original purchase")
            for tx_id in body.ids:
                affected += c.execute(
                    "UPDATE transactions SET category_id=? WHERE id=?"
                    " AND account_id IN (SELECT id FROM accounts WHERE user_id=?)",
                    (category, tx_id, uid),
                ).rowcount
                c.execute(
                    "UPDATE transactions SET category_id=? WHERE id IN"
                    " (SELECT refund_tx_id FROM refund_links WHERE original_tx_id=?)",
                    (category, tx_id),
                )
        c.commit()
        return BulkResponse(affected=affected)
    finally:
        c.close()
