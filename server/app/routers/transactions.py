# Copyright (c) 2026
"""Provide backend functionality."""

import json
from dataclasses import asdict
from typing import Annotated

import monori_mfk
from fastapi import APIRouter, Depends, HTTPException
from pydantic import ConfigDict, Field
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.server.app import db as dbmod
from monori.server.app import db_records
from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.db import begin_write
from monori.server.app.db_types import DatabaseRow
from monori.server.app.deps import (
    IdResponse,
    conn,
)
from monori.server.app.importer import tx_hash
from monori.server.app.routers import transaction_pages, transaction_refunds
from monori.server.app.routers.financial_create import FinancialCreate, IdempotencyKey
from monori.server.app.routers.transaction_checks import (
    _edited_category,
    _resolve_account,
    _resolve_category,
    _serialized_splits,
    _validate_links,
)
from monori.server.app.routers.transactions_models import (
    BulkResponse,
    OkResponse,
    SplitBody,
    SplitPart,
    SplitsResponse,
    TransactionListResponse,
    TxCreate,
    TxPatch,
)
from monori.server.app.transfer_service import delete_transactions

router = APIRouter(prefix="/api/transactions", tags=["transactions"])


router.add_api_route(
    "", transaction_pages.list_transactions, methods=["GET"], response_model=TransactionListResponse
)


@router.post("")
def create_transaction(
    body: TxCreate,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    key: IdempotencyKey,
) -> IdResponse:
    """Handle create transaction."""
    uid = user.id
    receipt = FinancialCreate(uid, key, "transaction", asdict(body))
    c = conn()
    try:
        previous = receipt.replay(c)
        if previous is not None:
            return IdResponse(id=int(previous))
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
        transaction_id = db_records.db_int(cur.lastrowid, "transaction id")
        receipt.record(c, transaction_id)
        c.commit()
        return IdResponse(id=transaction_id)
    finally:
        c.close()


def _validate_transfer_patch(transaction: db_records.TransactionRecord, patch: TxPatch) -> None:
    if transaction.transfer_id is None:
        return
    if patch.amount not in (None, transaction.amount):
        raise HTTPException(400, "split the transfer before changing its amount")
    if patch.account_id not in (None, transaction.account_id):
        raise HTTPException(400, "split the transfer before changing its account")
    if patch.hidden is not None and patch.hidden != transaction.hidden:
        raise HTTPException(400, "split the transfer before changing its visibility")
    if patch.category_id not in (None, 0):
        raise HTTPException(400, "transfers must stay uncategorized")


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
        transaction = db_records.TransactionRecord.from_row(row)
        date = patch.date if patch.date is not None else transaction.date
        amount = patch.amount if patch.amount is not None else transaction.amount
        _validate_transfer_patch(transaction, patch)
        link = c.execute(
            "SELECT original_tx_id FROM refund_links WHERE refund_tx_id=?", (tx_id,)
        ).fetchone()
        is_refund = link is not None
        _check_amount(c, tx_id, transaction, amount, is_refund=is_refund)
        description, bank_category, mcc, comment = _edited_details(patch, transaction)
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
                   account_id=?, comment=?, hidden=?, hash=?,
                   base_amount=CASE WHEN date=? AND amount=? AND account_id=?
                                    THEN base_amount ELSE NULL END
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
                date,
                amount,
                account,
                tx_id,
            ),
        )
        _validate_links(c, tx_id if link is None else db_records.row_int(link, "original_tx_id"))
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


router.include_router(transaction_refunds.router)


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


def _split_parent(
    c: dbmod.DatabaseConnection, tx_id: int, uid: int
) -> db_records.TransactionRecord:
    row = c.execute(
        "SELECT t.* FROM transactions t JOIN accounts a ON a.id=t.account_id"
        " WHERE t.id=? AND a.user_id=?",
        (tx_id, uid),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "transaction not found")
    transaction = db_records.TransactionRecord.from_row(row)
    if transaction.transfer_id is not None:
        raise HTTPException(400, "transfer transactions cannot be split")
    return transaction


def _validate_split_parts(
    c: dbmod.DatabaseConnection,
    transaction: db_records.TransactionRecord,
    parts: list[SplitPart],
    uid: int,
) -> None:
    if not parts:
        return
    if c.execute(
        """
        SELECT 1 FROM refund_links WHERE refund_tx_id=? OR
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
        db_records.row_str(r, "uid"): db_records.row_int(r, "id")
        for r in c.execute(
            "SELECT id, CAST(uid AS TEXT) AS uid FROM splits WHERE transaction_id=?", (tx_id,)
        )
    }
    retained = [part.uid for part in parts if part.uid is not None]
    if len(set(retained)) != len(retained) or not set(retained).issubset(existing):
        raise HTTPException(409, "split parts changed; reload the transaction")
    _validate_refund_parts(c, tx_id, parts)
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


@router.delete("/{tx_id}")
def delete_transaction(
    tx_id: int,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> OkResponse:
    """Handle delete transaction."""
    uid = user.id
    c = conn()
    try:
        if not delete_transactions(c, uid, [tx_id]):
            raise HTTPException(404, "transaction not found")
        c.commit()
        return OkResponse(ok=True)
    finally:
        c.close()


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class BulkBody:
    """Represent a bulk transaction request, distinct from the budget bulk API."""

    action: str
    ids: list[int]
    expected: list[str | None] | None = None
    category_id: int | None = Field(default=None, alias="categoryId")


def _check_selection(c: dbmod.DatabaseConnection, uid: int, body: BulkBody) -> None:
    if (
        body.action in ("categorize", "move")
        and body.category_id not in (None, 0)
        and c.execute(
            "SELECT 1 FROM transactions t JOIN accounts a ON a.id=t.account_id"
            " WHERE a.user_id=? AND t.id IN (SELECT value FROM json_each(?))"
            " AND t.transfer_id IS NOT NULL LIMIT 1",
            (uid, json.dumps(body.ids)),
        ).fetchone()
    ):
        raise HTTPException(400, "transfers must stay uncategorized")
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
            affected = delete_transactions(c, uid, body.ids)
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
                _validate_bulk_category(c, uid, row, category, selected)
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


def _check_amount(
    c: dbmod.DatabaseConnection,
    tx_id: int,
    transaction: db_records.TransactionRecord,
    amount: int,
    *,
    is_refund: bool,
) -> None:

    if is_refund and amount <= 0:
        raise HTTPException(400, "a linked refund must remain positive")
    if (
        amount != transaction.amount
        and c.execute("SELECT 1 FROM splits WHERE transaction_id=?", (tx_id,)).fetchone()
    ):
        raise HTTPException(400, "edit the split parts before changing the total amount")


def _edited_details(
    patch: TxPatch, transaction: db_records.TransactionRecord
) -> tuple[str, str, str, str]:

    description = patch.description if patch.description is not None else transaction.description
    bank_category = (
        patch.bank_category if patch.bank_category is not None else transaction.bank_category
    )
    mcc = patch.mcc if patch.mcc is not None else transaction.mcc
    comment = patch.comment if patch.comment is not None else transaction.comment

    return description, bank_category, mcc, comment


def _validate_refund_parts(c: dbmod.DatabaseConnection, tx_id: int, parts: list[SplitPart]) -> None:

    for target in c.execute(
        """
        SELECT CAST(s.uid AS TEXT) AS uid,s.category_id FROM splits s
        JOIN refund_links r ON r.part_uid=s.uid WHERE s.transaction_id=?
        """,
        (tx_id,),
    ):
        if not any(
            p.uid == db_records.row_str(target, "uid")
            and p.category_id == db_records.row_int(target, "category_id")
            for p in parts
        ):
            raise HTTPException(409, "unlink the refund before deleting or recategorizing its part")


def _validate_bulk_category(
    c: dbmod.DatabaseConnection,
    uid: int,
    row: DatabaseRow | None,
    category: int | None,
    selected: set[int],
) -> None:

    if row is not None and db_records.db_int(row["is_split"], "is_split"):
        raise HTTPException(400, "remove the split before categorizing the parent")
    if row is not None and category is not None:
        _resolve_category(
            c,
            category,
            uid,
            db_records.row_int(row, "amount"),
            is_refund=bool(row["is_refund"]),
        )
    if (
        row is not None
        and row["original_id"] is not None
        and db_records.row_int(row, "original_id") not in selected
        and category != row["original_category"]
    ):
        raise HTTPException(400, "refund category must match the original purchase")
