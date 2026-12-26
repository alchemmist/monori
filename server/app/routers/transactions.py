# Copyright (c) 2026
"""Provide backend functionality."""

import hashlib
import json
import sqlite3
from dataclasses import replace
from fractions import Fraction
from threading import Lock
from typing import Annotated, NamedTuple

import monori_mfk
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import ConfigDict, Field, TypeAdapter
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.server.app import db as dbmod
from monori.server.app import load_trace
from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.currencies import validate as validate_currency
from monori.server.app.db import begin_write
from monori.server.app.db_records import (
    CategorySignRecord,
    TransactionRecord,
    db_int,
    row_int,
    row_str,
)
from monori.server.app.deps import (
    IdResponse,
    SplitResponse,
    TransactionResponse,
    begin_ledger_read,
    conn,
    serialize_transactions,
)
from monori.server.app.importer import tx_hash
from monori.server.app.money import (
    base_currency,
    resolve_currency,
    to_base,
    validate_account_valuations,
)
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
    currency: str | None = None
    description: str = ""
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
    currency: str | None = None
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
    source_uid: str | None = Field(default=None, alias="sourceUid")
    source_amount: Money | None = Field(default=None, alias="sourceAmount")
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
        p.account_id AS bank, p.currency AS currency, CAST(r.part_uid AS TEXT) AS part,
        t.id, t.date, t.amount, t.account_id, t.currency AS credit_currency,
        a.off_budget AS purchase_off_budget, b.off_budget AS refund_off_budget,
        s.id AS split_id FROM refund_links r
        JOIN transactions p ON p.id=r.original_tx_id JOIN accounts a ON a.id=p.account_id
        JOIN transactions t ON t.id=r.refund_tx_id JOIN accounts b ON b.id=t.account_id
        LEFT JOIN splits s ON s.uid=r.part_uid AND s.transaction_id=p.id
        WHERE p.id=?
        """,
        (purchase,),
    ):
        if row["currency"] != row["credit_currency"]:
            raise HTTPException(400, "refund currency must match the original purchase")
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


LEDGER_MEDIA = "application/vnd.monori.ledger"


_BASES: dict[tuple[int, str], bytes] = {}


class _Window(NamedTuple):
    tag: str
    total: int
    date: str
    last_id: int


_PAGE_TAGS: dict[tuple[int, str, int, int], _Window] = {}
_TAG_LIMIT = 4096
_BASE_LOCK = Lock()
_BASE_BYTES = 16 * 1024 * 1024


def _ledger_response(request: Request, user_id: int, packet: bytes) -> Response:
    tag = f'W/"{hashlib.sha256(packet).hexdigest()}"'
    headers = {
        "Vary": "Accept, X-Monori-Delta",
        "Cache-Control": "private, no-store",
        "ETag": tag,
    }
    previous = request.headers.get("if-none-match", "")
    with _BASE_LOCK:
        base = _BASES.get((user_id, previous))
        if len(packet) <= _BASE_BYTES:
            _BASES[user_id, tag] = packet
            size = sum(map(len, _BASES.values()))
            while size > _BASE_BYTES:
                size -= len(_BASES.pop(next(iter(_BASES))))
    if previous == tag:
        return Response(status_code=304, headers=headers)
    if base and request.headers.get("x-monori-delta") == "1":
        with load_trace.stage("mfk.ledger_delta"):
            delta = monori_mfk.ledger_delta(base, packet)
        if len(delta) < len(packet):
            headers["X-Monori-Target"] = tag
            return Response(delta, media_type="application/vnd.monori.delta", headers=headers)
    return Response(packet, media_type=LEDGER_MEDIA, headers=headers)


@router.get("", response_model=TransactionListResponse)
def list_transactions(
    request: Request,
    response: Response,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    filters: Annotated[TransactionListFilters, Depends()],
) -> TransactionListResponse | Response:
    """Use the same ownership checks and hydration for both representations."""
    binary = request.headers.get("accept") == LEDGER_MEDIA
    key = None
    previous = None
    c = conn()
    try:
        revision = begin_ledger_read(c, user.id) if binary else None
        if revision is not None and request.query_params.keys() <= {"limit", "offset"}:
            key = (user.id, revision, filters.limit, filters.offset)
            with _BASE_LOCK:
                known = _PAGE_TAGS.get(key)
                previous = _PAGE_TAGS.get(
                    (user.id, revision, filters.limit, filters.offset - filters.limit)
                )
            if known is not None and request.headers.get("if-none-match") == known.tag:
                return Response(
                    status_code=304,
                    headers={
                        "Vary": "Accept, X-Monori-Delta",
                        "Cache-Control": "private, no-store",
                        "ETag": known.tag,
                        "X-Monori-Ledger": revision,
                    },
                )
        if previous is not None and filters.offset < previous.total:
            page = _next_window(c, user.id, filters.limit, previous)
        else:
            page = _read_page(c, user, filters)
    finally:
        c.close()
    headers = {"Vary": "Accept", "Cache-Control": "private, no-store"}
    if revision is not None:
        with load_trace.stage("mfk.ledger_page"):
            packet = monori_mfk.ledger_page(page.total, page.rows)
        result = _ledger_response(request, user.id, packet)
        result.headers["X-Monori-Ledger"] = revision
        if key is not None and page.rows:
            last = page.rows[-1]
            with _BASE_LOCK:
                _PAGE_TAGS[key] = _Window(result.headers["etag"], page.total, last.date, last.id)
                if len(_PAGE_TAGS) > _TAG_LIMIT:
                    del _PAGE_TAGS[next(iter(_PAGE_TAGS))]
        return result
    response.headers.update(headers)
    return page


def _page_with_currency(query: str) -> str:
    projection = (
        "SELECT page.*, a.currency AS account_currency FROM page "
        "JOIN accounts a ON a.id=page.account_id ORDER BY page.date DESC, page.id DESC"
    )
    return f"WITH page AS ({query}) {projection}"


def _next_window(
    c: dbmod.DatabaseConnection, user_id: int, limit: int, previous: _Window
) -> TransactionListResponse:
    """Seek below a verified predecessor instead of sorting the entire prefix again."""
    with load_trace.stage("db.transactions.page"):
        query = (
            "SELECT * FROM transactions INDEXED BY idx_tx_date "
            "WHERE (date,id) < (?,?) AND hidden=0 "
            "AND account_id IN (SELECT id FROM accounts WHERE user_id=?) "
            "ORDER BY date DESC,id DESC LIMIT ?"
            if isinstance(c, sqlite3.Connection)
            else "SELECT * FROM transactions WHERE (date,id) < (?,?) AND hidden=0 "
            "AND account_id IN (SELECT id FROM accounts WHERE user_id=?) "
            "ORDER BY date DESC,id DESC LIMIT ?"
        )
        rows = c.execute(
            _page_with_currency(query), (previous.date, previous.last_id, user_id, limit)
        )
        with load_trace.stage("transactions.hydrate"):
            return TransactionListResponse(
                total=previous.total, rows=serialize_transactions(c.cursor(), rows)
            )


def _read_page(
    c: dbmod.DatabaseConnection, user: AuthenticatedUser, filters: TransactionListFilters
) -> TransactionListResponse:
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
        rows = c.execute(_page_with_currency(query), params)
        cursor = c.cursor()
        with load_trace.stage("transactions.hydrate"):
            return TransactionListResponse(total=total, rows=serialize_transactions(cursor, rows))


@router.post("")
def create_transaction(
    body: TxCreate,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> IdResponse:
    """Handle create transaction."""
    uid = user.id
    c = conn()
    try:
        begin_write(c)
        category = _resolve_category(c, body.category_id, uid, body.amount)
        account = _resolve_account(c, body.account_id, uid)
        currency = validate_currency(resolve_currency(c, account, body.currency))
        converted = to_base(c, body.amount, currency, base_currency(c, uid), body.date)
        cur = c.execute(
            """INSERT INTO transactions
               (date, amount, currency, base_amount, description, bank_category, mcc,
                category_id, account_id, comment, hash, source, card)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'manual', ?)
            """,
            (
                body.date,
                body.amount,
                currency,
                converted,
                body.description,
                body.bank_category,
                body.mcc,
                category,
                account,
                body.comment,
                tx_hash(account, body.date, body.amount, body.description, currency),
                body.card,
            ),
        )
        validate_account_valuations(c, [account])
        c.commit()
        return IdResponse(id=cur.lastrowid)
    finally:
        c.close()


def _validate_transfer_patch(transaction: TransactionRecord, patch: TxPatch) -> None:
    if transaction.transfer_id is None:
        return
    if patch.amount not in (None, transaction.amount):
        raise HTTPException(400, "split the transfer before changing its amount")
    if patch.account_id not in (None, transaction.account_id):
        raise HTTPException(400, "split the transfer before changing its account")
    if patch.hidden is not None and patch.hidden != transaction.hidden:
        raise HTTPException(400, "split the transfer before changing its visibility")
    if patch.category_id is not None and (
        (transaction.category_id is None) != (patch.category_id == 0)
    ):
        raise HTTPException(
            400,
            "budget transfers require a category"
            if transaction.category_id is not None
            else "transfers must stay uncategorized",
        )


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
        _validate_transfer_patch(transaction, patch)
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
        currency = (
            validate_currency(patch.currency)
            if patch.currency is not None
            else transaction.currency
        )
        if (
            currency != transaction.currency
            and c.execute(
                "SELECT 1 FROM refund_links WHERE refund_tx_id=? OR original_tx_id=? LIMIT 1",
                (tx_id, tx_id),
            ).fetchone()
        ):
            raise HTTPException(400, "unlink refunds before changing currency")
        if (
            currency != transaction.currency
            and transaction.transfer_id
            and c.execute(
                "SELECT 1 FROM transactions WHERE transfer_id=? AND id<>? LIMIT 1",
                (transaction.transfer_id, tx_id),
            ).fetchone()
        ):
            raise HTTPException(
                400,
                "a linked transfer leg keeps its currency; delete the transfer instead",
            )
        reprice = (amount, currency, date) != (
            transaction.amount,
            transaction.currency,
            transaction.date,
        )
        converted = (
            to_base(c, amount, currency, base_currency(c, uid), date)
            if reprice
            else transaction.base_amount
        )
        c.execute(
            """
            UPDATE transactions
               SET date=?, amount=?, currency=?, base_amount=?, description=?,
                   bank_category=?, mcc=?, category_id=?,
                   account_id=?, comment=?, hidden=?, hash=?
               WHERE id=?
            """,
            (
                date,
                amount,
                currency,
                converted,
                description,
                bank_category,
                mcc,
                category,
                account,
                comment,
                hidden,
                tx_hash(account, date, amount, description, currency),
                tx_id,
            ),
        )
        if reprice or account != transaction.account_id:
            validate_account_valuations(c, [transaction.account_id, account])
        _validate_links(c, tx_id if link is None else row_int(link, "original_tx_id"))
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
    part_base = round(Fraction(tx.base_amount * part.amount, tx.amount))
    c.execute(
        "UPDATE transactions SET amount=amount-?, base_amount=base_amount-? WHERE id=?",
        (part.amount, part_base, tx.id),
    )
    cur = c.execute(
        "INSERT INTO transactions (date, amount, description, bank_category, mcc, account_id,"
        " comment, hash, source, currency, card, hidden, base_amount)"
        " VALUES (?,?,?,?,?,?,?,?,'manual',?,?,?,?)",
        (
            tx.date,
            part.amount,
            tx.description,
            tx.bank_category,
            tx.mcc,
            tx.account_id,
            part.comment,
            tx_hash(tx.account_id, tx.date, part.amount, tx.description, tx.currency),
            tx.currency,
            tx.card,
            int(tx.hidden),
            part_base,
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
            " JOIN accounts b ON b.id=? AND a.off_budget=b.off_budget"
            " WHERE a.user_id=? AND t.currency=? AND t.amount<0 AND t.date<=?"
            " AND t.transfer_id IS NULL"
            " AND (t.category_id IS NULL OR EXISTS (SELECT 1 FROM categories c"
            " JOIN category_groups g ON g.id=c.group_id"
            " JOIN category_group_types gt ON gt.id=g.type_id"
            " WHERE c.id=t.category_id AND gt.transaction_sign=-1))"
            " ORDER BY t.date DESC,t.id DESC",
            (refund.account_id, uid, refund.currency, refund.date),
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
        row_str(r, "uid"): row_int(r, "id")
        for r in c.execute(
            "SELECT id, CAST(uid AS TEXT) AS uid FROM splits WHERE transaction_id=?", (tx_id,)
        )
    }
    retained = [part.uid for part in parts if part.uid is not None]
    if len(set(retained)) != len(retained) or not set(retained).issubset(existing):
        raise HTTPException(409, "split parts changed; reload the transaction")
    for target in c.execute(
        """
        SELECT CAST(s.uid AS TEXT) AS uid,s.category_id FROM splits s
        JOIN refund_links r ON r.part_uid=s.uid WHERE s.transaction_id=?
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


@router.delete("/{tx_id}")
def delete_transaction(
    tx_id: int,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> OkResponse:
    """Handle delete transaction."""
    uid = user.id
    c = conn()
    try:
        begin_write(c)
        row = c.execute(
            "SELECT t.account_id FROM transactions t JOIN accounts a ON a.id=t.account_id"
            " WHERE t.id=? AND a.user_id=?",
            (tx_id, uid),
        ).fetchone()
        detach_leg(c, uid, tx_id)
        cur = c.execute(
            "DELETE FROM transactions WHERE id=?"
            " AND account_id IN (SELECT id FROM accounts WHERE user_id=?)",
            (tx_id, uid),
        )
        if row is not None:
            validate_account_valuations(c, [row_int(row, "account_id")])
        c.commit()
        if cur.rowcount == 0:
            raise HTTPException(404, "transaction not found")
        return OkResponse(ok=True)
    finally:
        c.close()


def _check_selection(c: dbmod.DatabaseConnection, uid: int, body: BulkBody) -> None:
    if (
        body.action in ("categorize", "move")
        and c.execute(
            "SELECT 1 FROM transactions t JOIN accounts a ON a.id=t.account_id"
            " WHERE a.user_id=? AND t.id IN (SELECT value FROM json_each(?))"
            " AND t.transfer_id IS NOT NULL AND (t.category_id IS NULL) != (?=0) LIMIT 1",
            (uid, json.dumps(body.ids), body.category_id or 0),
        ).fetchone()
    ):
        raise HTTPException(400, "only the budget leg of a boundary transfer requires a category")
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
            affected_accounts = [
                row_int(row, "account_id")
                for row in c.execute(
                    "SELECT DISTINCT t.account_id FROM transactions t"
                    " JOIN accounts a ON a.id=t.account_id"
                    " WHERE a.user_id=? AND t.id IN (SELECT value FROM json_each(?))",
                    (uid, json.dumps(body.ids)),
                )
            ]
            for tx_id in dict.fromkeys(body.ids):
                detach_leg(c, uid, tx_id)
                affected += c.execute(
                    "DELETE FROM transactions WHERE id=?"
                    " AND account_id IN (SELECT id FROM accounts WHERE user_id=?)",
                    (tx_id, uid),
                ).rowcount
            validate_account_valuations(c, affected_accounts)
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
