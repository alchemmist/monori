# Copyright (c) 2026
"""Provide backend functionality."""

import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import ConfigDict, Field
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.db import begin_write
from monori.server.app.db_records import TransactionRecord, db_int, row_int
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.deps import TransactionResponse, conn, serialize_tx
from monori.server.app.importer import tx_hash
from monori.server.app.money import (
    account_currency,
    base_currency,
    to_base,
    validate_account_valuations,
)
from monori.server.app.rates import RateUnavailableError, convert
from monori.server.app.transfer_match import AUTO_DAYS, SUGGEST_DAYS, split_confident
from monori.server.app.transfer_service import (
    LinkError,
    LinkRequest,
    MergedTransfer,
    TransferResponse,
    candidates,
    detect,
    list_transfers,
    owned_tx,
    reject,
)
from monori.server.app.transfer_service import link as link_pair
from monori.server.app.transfer_service import split as split_transfer
from monori.server.app.value_types import Money, TransactionDate

router = APIRouter(prefix="/api/transfers", tags=["transfers"])
TRANSFER_LEGS = 2

LEGS_BY_ID = (
    "SELECT t.*, a.currency AS account_currency"
    " FROM transactions t JOIN accounts a ON a.id = t.account_id"
    " WHERE a.user_id=? AND t.id IN (SELECT value FROM json_each(?))"
)


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class TransferBody:
    """Represent TransferBody."""

    amount: Money
    date: TransactionDate
    from_account_id: int = Field(alias="fromAccountId")
    to_account_id: int = Field(alias="toAccountId")
    to_amount: Money | None = Field(default=None, gt=0, alias="toAmount")
    category_id: int | None = Field(default=None, alias="categoryId")
    comment: str = ""


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class PairBody:
    """Represent PairBody."""

    out_tx_id: int = Field(alias="outTxId")
    in_tx_id: int = Field(alias="inTxId")
    note: str = ""


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class LinkBody(PairBody):
    """Optional account corrections for an existing pair."""

    original_accounts: tuple[int, int] | None = Field(default=None, alias="originalAccounts")
    account_names: tuple[str, str] | None = Field(default=None, alias="accountNames")
    from_account_id: int | None = Field(default=None, alias="fromAccountId")
    to_account_id: int | None = Field(default=None, alias="toAccountId")
    category_id: int | None = Field(default=None, alias="categoryId")


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class ConvertBody:
    """
    Select the account for the missing transfer leg.
    """

    account_id: int = Field(alias="accountId")
    category_id: int | None = Field(default=None, alias="categoryId")


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class TransfersResponse:
    """Represent TransfersResponse."""

    rows: list[TransferResponse]


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class SuggestionsResponse:
    """Represent SuggestionsResponse."""

    rows: list["SuggestionResponse"]
    transactions: list[TransactionResponse]


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class SuggestionResponse:
    """Represent SuggestionResponse."""

    amount: int
    currency: str
    days: int
    hint: bool
    mismatch: bool
    out_tx_id: int
    in_tx_id: int


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class TransferIdResponse:
    """Represent TransferIdResponse."""

    transfer_id: str


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class DetectionResponse:
    """Represent DetectionResponse."""

    merged: list[MergedTransfer]
    suggested: int


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class OkResponse:
    """Represent OkResponse."""

    ok: bool


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class DeletedResponse:
    """Represent the number of transaction legs removed."""

    deleted: int


def account_exists(c: DatabaseConnection, account_id: int, uid: int) -> bool:
    """Handle account exists."""
    return (
        c.execute("SELECT id FROM accounts WHERE id=? AND user_id=?", (account_id, uid)).fetchone()
        is not None
    )


@router.get("")
def get_transfers(user: Annotated[AuthenticatedUser, Depends(current_user)]) -> TransfersResponse:
    """Handle get transfers."""
    c = conn()
    try:
        return TransfersResponse(rows=list_transfers(c, user.id))
    finally:
        c.close()


@router.get("/suggestions")
def get_suggestions(
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    max_days: Annotated[int, Query(ge=0, le=31, alias="maxDays")] = SUGGEST_DAYS,
    *,
    review_accounts: Annotated[bool, Query(alias="reviewAccounts")] = False,
) -> SuggestionsResponse:
    """
    Pairs that look like a transfer but that detection would not merge unasked.

    — too far apart in time, or the two descriptions disagree. The transactions.
    themselves ride along so the UI can show both sides without a second round
    trip.
    """
    uid = user.id
    c = conn()
    try:
        if review_accounts:
            pairs = candidates(c, uid, max_days, review=True)
        else:
            _, pairs = split_confident(candidates(c, uid, max_days))
        ids = sorted({p.out_tx_id for p in pairs} | {p.in_tx_id for p in pairs})
        legs = (
            [
                serialize_tx(c, TransactionRecord.from_row(row), str(row["account_currency"]))
                for row in c.execute(LEGS_BY_ID, (uid, json.dumps(ids)))
            ]
            if ids
            else []
        )
        return SuggestionsResponse(
            rows=[
                SuggestionResponse(
                    out_tx_id=pair.out_tx_id,
                    in_tx_id=pair.in_tx_id,
                    amount=pair.amount,
                    currency=pair.currency,
                    days=pair.days,
                    hint=pair.hint,
                    mismatch=pair.mismatch,
                )
                for pair in pairs
            ],
            transactions=legs,
        )
    finally:
        c.close()


@router.post("")
def create_transfer(
    body: TransferBody,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> TransferIdResponse:
    """
    Handle A transfer is two linked transactions: a negative row on the source account.

    and a positive row on the destination, merged into one ``transfers`` entity.
    Transfers across the budget boundary retain a category on the budget leg.
    """
    uid = user.id
    if body.amount <= 0:
        raise HTTPException(422, "amount must be positive")
    if body.from_account_id == body.to_account_id:
        raise HTTPException(400, "cannot transfer to the same account")
    c = conn()
    try:
        begin_write(c)
        if not account_exists(c, body.from_account_id, uid) or not account_exists(
            c,
            body.to_account_id,
            uid,
        ):
            raise HTTPException(400, "unknown account")
        out_currency = account_currency(c, body.from_account_id)
        in_currency = account_currency(c, body.to_account_id)
        if body.to_amount is not None and out_currency == in_currency:
            raise HTTPException(400, "toAmount only applies between two currencies")
        try:
            landed = body.to_amount or convert(c, body.amount, out_currency, in_currency, body.date)
        except RateUnavailableError as error:
            raise HTTPException(400, f"{error}; state the amount that arrived") from error
        if landed <= 0:
            message = "received amount must be positive; state the amount that arrived"
            raise HTTPException(422, message)
        reporting_currency = base_currency(c, uid)
        description = "Transfer"
        legs: list[int] = []
        for account_id, amount, currency in (
            (body.from_account_id, -body.amount, out_currency),
            (body.to_account_id, landed, in_currency),
        ):
            cur = c.execute(
                """INSERT INTO transactions
                   (date, amount, currency, base_amount, description, account_id,
                    comment, hash, source)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'transfer')
                """,
                (
                    body.date,
                    amount,
                    currency,
                    to_base(c, amount, currency, reporting_currency, body.date),
                    description,
                    account_id,
                    body.comment,
                    tx_hash(account_id, body.date, amount, description, currency),
                ),
            )
            legs.append(db_int(cur.lastrowid, "transaction id"))
        transfer_id = link_pair(
            c, uid, LinkRequest(legs[0], legs[1], note=body.comment, category_id=body.category_id)
        )
        validate_account_valuations(c, [body.from_account_id, body.to_account_id])
        c.commit()
        return TransferIdResponse(transfer_id=transfer_id)
    except LinkError as e:
        raise HTTPException(400, str(e)) from e
    finally:
        c.close()


@router.post("/from-transaction/{transaction_id}")
def convert_transaction(
    transaction_id: int,
    body: ConvertBody,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> TransferIdResponse:
    """
    Preserve an existing transaction and create its opposite leg atomically.
    """
    c = conn()
    try:
        begin_write(c)
        original = owned_tx(c, user.id, transaction_id)
        if original is None:
            raise HTTPException(404, "unknown transaction")
        if original.source == "adjustment" or original.amount == 0:
            raise HTTPException(400, "adjustments and zero amounts cannot become transfers")
        if not c.execute(
            "SELECT id FROM accounts WHERE id=? AND user_id=? AND archived=0",
            (body.account_id, user.id),
        ).fetchone():
            raise HTTPException(400, "unknown or archived account")
        if c.execute(
            "SELECT 1 FROM refund_links WHERE refund_tx_id=? OR original_tx_id=?",
            (transaction_id, transaction_id),
        ).fetchone():
            raise HTTPException(400, "unlink refunds before converting to a transfer")
        currency = account_currency(c, body.account_id)
        amount = convert(c, -original.amount, original.currency, currency, original.date)
        if not amount:
            raise HTTPException(422, "opposite transfer amount rounds to zero")
        cur = c.execute(
            "INSERT INTO transactions"
            " (date, amount, currency, base_amount, description, account_id, comment, hash, source)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'transfer')",
            (
                original.date,
                amount,
                currency,
                to_base(c, amount, currency, base_currency(c, user.id), original.date),
                "Transfer",
                body.account_id,
                original.comment,
                tx_hash(body.account_id, original.date, amount, "Transfer", currency),
            ),
        )
        paired_id = db_int(cur.lastrowid, "lastrowid")
        out_id, in_id = (
            (paired_id, transaction_id) if original.amount > 0 else (transaction_id, paired_id)
        )
        transfer_id = link_pair(
            c,
            user.id,
            LinkRequest(out_id, in_id, note=original.comment, category_id=body.category_id),
        )
        validate_account_valuations(c, [body.account_id])
        c.commit()
        return TransferIdResponse(transfer_id=transfer_id)
    except LinkError as e:
        raise HTTPException(400, str(e)) from e
    finally:
        c.close()


@router.post("/link")
def link_transactions(
    body: LinkBody,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> TransferIdResponse:
    """
    Merge a pair that is already in the ledger — the usual case for rows the.

    bank sent us itself. Nothing is inserted or deleted: both transactions keep.
    their IDs. Moving a leg recomputes its account-dependent hash.
    """
    c = conn()
    try:
        transfer_id = link_pair(
            c,
            user.id,
            LinkRequest(
                body.out_tx_id,
                body.in_tx_id,
                note=body.note,
                original_accounts=body.original_accounts,
                account_names=body.account_names,
                from_account_id=body.from_account_id,
                to_account_id=body.to_account_id,
                category_id=body.category_id,
            ),
        )
        c.commit()
        return TransferIdResponse(transfer_id=transfer_id)
    except LinkError as e:
        raise HTTPException(400, str(e)) from e
    finally:
        c.close()


@router.post("/suggestions/dismiss")
def dismiss_suggestion(
    body: PairBody,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> OkResponse:
    """Handle dismiss suggestion."""
    c = conn()
    try:
        reject(c, user.id, body.out_tx_id, body.in_tx_id)
        c.commit()
        return OkResponse(ok=True)
    except LinkError as e:
        raise HTTPException(400, str(e)) from e
    finally:
        c.close()


@router.post("/detect")
def run_detection(
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    max_days: Annotated[int, Query(ge=0, le=31, alias="maxDays")] = SUGGEST_DAYS,
) -> DetectionResponse:
    """Merge the pairs that are beyond doubt and report the rest as suggestions."""
    c = conn()
    try:
        merged, suggested = detect(c, user.id, AUTO_DAYS, max_days)
        c.commit()
        return DetectionResponse(merged=merged, suggested=len(suggested))
    finally:
        c.close()


@router.delete("/{transfer_id}")
def delete_transfer(
    transfer_id: str,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> OkResponse:
    """
    Split a transfer back into two ordinary transactions, categories and all.

    The rows are never deleted here: half of them came from a bank, and deleting
    them would only invite the next sync to bring them back unlinked.
    """
    c = conn()
    try:
        if not split_transfer(c, user.id, str(transfer_id)):
            raise HTTPException(404, "transfer not found")
        c.commit()
        return OkResponse(ok=True)
    finally:
        c.close()


@router.delete("/{transfer_id}/with-legs")
def delete_transfer_with_legs(
    transfer_id: str,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> DeletedResponse:
    """Remove a transfer entity and both owned transaction legs atomically."""
    c = conn()
    try:
        begin_write(c)
        row = c.execute(
            "SELECT out_tx_id, in_tx_id FROM transfers WHERE id=? AND user_id=?",
            (transfer_id, user.id),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "transfer not found")
        leg_ids = (row_int(row, "out_tx_id"), row_int(row, "in_tx_id"))
        owned_row = c.execute(
            "SELECT COUNT(*) AS owned_legs FROM transactions t JOIN accounts a ON a.id=t.account_id"
            " WHERE a.user_id=? AND t.transfer_id=? AND t.id IN (?, ?)",
            (user.id, transfer_id, *leg_ids),
        ).fetchone()
        if owned_row is None or row_int(owned_row, "owned_legs") != TRANSFER_LEGS:
            raise HTTPException(409, "transfer does not have two owned legs")
        # collected only after the ownership check, so a transfer whose legs point
        # at somebody else's rows never drags a foreign account into validation
        account_ids = [
            row_int(account, "account_id")
            for account in c.execute(
                "SELECT account_id FROM transactions WHERE id IN (?, ?)",
                leg_ids,
            )
        ]
        c.execute("DELETE FROM transactions WHERE id=?", (leg_ids[0],))
        c.execute("DELETE FROM transactions WHERE id=?", (leg_ids[1],))
        validate_account_valuations(c, account_ids)
        c.commit()
        return DeletedResponse(deleted=TRANSFER_LEGS)
    finally:
        c.close()
