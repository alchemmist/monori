# Copyright (c) 2026
"""Resolve owned records and enforce transaction edit and refund invariants."""

import json

import monori_mfk
from fastapi import HTTPException

from monori.server.app import db as dbmod
from monori.server.app.db_records import (
    CategorySignRecord,
    TransactionRecord,
    row_int,
    row_str,
)
from monori.server.app.deps import (
    SplitResponse,
)
from monori.server.app.routers.transactions_models import (
    TxPatch,
)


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
        t.id, t.date, t.amount, t.account_id, b.currency AS credit_currency,
        a.off_budget AS purchase_off_budget, b.off_budget AS refund_off_budget,
        s.id AS split_id FROM refund_links r
        JOIN transactions p ON p.id=r.original_tx_id JOIN accounts a ON a.id=p.account_id
        JOIN transactions t ON t.id=r.refund_tx_id JOIN accounts b ON b.id=t.account_id
        LEFT JOIN splits s ON s.uid=r.part_uid AND s.transaction_id=p.id
        WHERE p.id=?
        """,
        (purchase,),
    ):
        if row["purchase_off_budget"] != row["refund_off_budget"]:
            raise HTTPException(400, "refunds cannot cross the budget boundary; use a transfer")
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
                "id": str(row_int(row, "id")),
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


def _serialized_splits(c: dbmod.DatabaseConnection, tx_id: int) -> list[SplitResponse]:
    rows = c.execute(
        "SELECT id, CAST(uid AS TEXT) AS uid, category_id, amount, comment FROM splits"
        " WHERE transaction_id=? ORDER BY sort, id",
        (tx_id,),
    )
    return [
        SplitResponse(
            uid=row_str(row, "uid"),
            id=row_int(row, "id"),
            category_id=row_int(row, "category_id"),
            amount=row_int(row, "amount"),
            comment=row_str(row, "comment"),
        )
        for row in rows
    ]
