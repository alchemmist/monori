# Copyright (c) 2026
"""Provide backend functionality."""

import re
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import ConfigDict, Field, field_validator
from pydantic.dataclasses import dataclass as pydantic_dataclass
from typing_extensions import TypedDict

from monori.common import JsonValue
from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.currencies import normalize
from monori.server.app.currencies import validate as validate_currency
from monori.server.app.db import DatabaseConnection, begin_write
from monori.server.app.db_records import AccountRecord, db_int, row_int, row_optional_int, row_str
from monori.server.app.deps import AccountResponse, conn, serialize_accounts
from monori.server.app.domain_types import AccountType
from monori.server.app.finance import balances
from monori.server.app.importer import tx_hash
from monori.server.app.money import (
    base_currency,
    to_base,
    validate_account_valuations,
)
from monori.server.app.rules import load_engine
from monori.server.app.value_types import Money, TransactionDate

router = APIRouter(prefix="/api/accounts", tags=["accounts"])

HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")

MAX_ICON_IMAGE = 300_000
MAX_CARD_TAIL_DIGITS = 8


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class AccountBody:
    """Represent AccountBody."""

    name: str
    type: AccountType | None = None
    off_budget: bool = Field(default=False, alias="offBudget")
    icon: str | None = None
    color: str | None = None
    icon_image: str | None = Field(default=None, alias="iconImage")
    currency: str | None = None
    opening_balance: Money | None = Field(default=None, alias="openingBalance")
    opening_date: TransactionDate | None = Field(default=None, alias="openingDate")
    connection_id: int | None = Field(default=None, alias="connectionId")
    bank_ref: str | None = Field(default=None, alias="bankRef")
    card_tails: list[str] | None = Field(default=None, alias="cardTails")

    @field_validator("type", mode="before")
    @classmethod
    def validate_type(cls, value: JsonValue) -> AccountType | None:
        """Keep invalid account types as the existing 400 API response."""
        if value is None:
            return None
        if not isinstance(value, str):
            raise HTTPException(400, "type must be one of card, cash, savings, other")
        try:
            return AccountType(value)
        except ValueError as error:
            raise HTTPException(400, "type must be one of card, cash, savings, other") from error


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class AccountPatch:
    """Represent AccountPatch."""

    name: str | None = None
    type: AccountType | None = None
    off_budget: bool | None = Field(default=None, alias="offBudget")
    icon: str | None = None
    color: str | None = None

    icon_image: str | None = Field(default=None, alias="iconImage")
    currency: str | None = None
    opening_balance: Money | None = Field(default=None, alias="openingBalance")
    opening_date: TransactionDate | None = Field(default=None, alias="openingDate")
    archived: bool | None = None

    connection_id: int | None = Field(default=None, alias="connectionId")
    bank_ref: str | None = Field(default=None, alias="bankRef")
    card_tails: list[str] | None = Field(default=None, alias="cardTails")

    @field_validator("type", mode="before")
    @classmethod
    def validate_type(cls, value: JsonValue) -> AccountType | None:
        """Keep invalid account types as the existing 400 API response."""
        if value is None:
            return None
        if not isinstance(value, str):
            raise HTTPException(400, "type must be one of card, cash, savings, other")
        try:
            return AccountType(value)
        except ValueError as error:
            raise HTTPException(400, "type must be one of card, cash, savings, other") from error


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class AccountIdResponse:
    """Represent AccountIdResponse."""

    id: int | None


def _owned_connection(c: DatabaseConnection, connection_id: int, uid: int) -> None:
    if not c.execute(
        "SELECT id FROM bank_connections WHERE id=? AND user_id=? AND bank<>'fns'",
        (connection_id, uid),
    ).fetchone():
        raise HTTPException(400, "unknown connection")


def _validate_color(color: str) -> None:
    if not HEX_COLOR.match(color):
        raise HTTPException(400, "color must be a #rrggbb hex string")


def _clean_tails(tails: list[str]) -> str:
    """
    Normalize card tails to the digits of the masked number ('*8181' -> '8181'),.

    deduplicated in order, stored comma-separated.
    """
    cleaned = []
    for raw in tails:
        digits = "".join(ch for ch in str(raw) if ch.isdigit())
        if not digits or len(digits) > MAX_CARD_TAIL_DIGITS:
            raise HTTPException(400, "card tail must be 1-8 digits")
        if digits not in cleaned:
            cleaned.append(digits)
    return ",".join(cleaned)


def _validate_icon_image(image: str | None) -> None:
    """
    Handle A custom icon is optional; when present it must be an image data URL and.

    stay within the size cap so the snapshot doesn't bloat.
    """
    if not image:
        return
    if len(image) > MAX_ICON_IMAGE or not image.startswith("data:image/"):
        raise HTTPException(400, "icon image must be a data URL image under the size limit")


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class Reorder:
    """Represent Reorder."""

    ids: list[int]


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class ReconcileBody:
    """Represent ReconcileBody."""

    actual_balance: Money = Field(alias="actualBalance")


@router.get("")
def list_accounts(
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> list[AccountResponse]:
    """Handle list accounts."""
    uid = user.id
    c = conn()
    try:
        return serialize_accounts(
            c,
            user.id,
            (
                AccountRecord.from_row(r)
                for r in c.execute(
                    "SELECT id, name, type, icon, color, icon_image, currency, sort, archived,"
                    " off_budget, opening_balance, opening_date, connection_id,"
                    " bank_ref, card_tails"
                    " FROM accounts WHERE user_id=? ORDER BY sort, id",
                    (uid,),
                )
            ),
        )
    finally:
        c.close()


@router.post("")
def create_account(
    body: AccountBody,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> AccountIdResponse:
    """Handle create account."""
    uid = user.id
    account_type = body.type or AccountType.OTHER
    icon = body.icon or "wallet"
    color = body.color or "#5b6472"
    currency = validate_currency(body.currency or "RUB")
    opening_balance = body.opening_balance if body.opening_balance is not None else 0
    bank_ref = (body.bank_ref or "").strip()
    _validate_color(color)
    _validate_icon_image(body.icon_image)
    c = conn()
    try:
        if c.execute(
            "SELECT id FROM accounts WHERE user_id=? AND name=?",
            (uid, body.name),
        ).fetchone():
            raise HTTPException(409, "account with this name already exists")
        connection_id = body.connection_id
        if connection_id:
            _owned_connection(c, connection_id, uid)
        max_sort_row = c.execute(
            "SELECT COALESCE(MAX(sort),0) AS max_sort FROM accounts WHERE user_id=?",
            (uid,),
        ).fetchone()
        max_sort = row_int(max_sort_row, "max_sort") if max_sort_row is not None else 0
        cur = c.execute(
            """
            INSERT INTO accounts
                (user_id, name, type, icon, color, icon_image, currency, opening_balance,
                 opening_date, sort, connection_id, bank_ref, card_tails, off_budget)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                uid,
                body.name,
                account_type,
                icon,
                color,
                body.icon_image or None,
                currency,
                opening_balance,
                body.opening_date,
                max_sort + 1,
                connection_id or None,
                bank_ref,
                _clean_tails(body.card_tails or []),
                int(body.off_budget),
            ),
        )
        created_id = db_int(cur.lastrowid, "id")
        validate_account_valuations(c, [created_id])
        c.commit()
        return AccountIdResponse(id=created_id)
    finally:
        c.close()


@router.patch("/{account_id}")
def patch_account(
    account_id: int,
    patch: AccountPatch,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> dict[str, bool]:
    """Handle patch account."""
    uid = user.id
    c = conn()
    try:
        begin_write(c)
        _require_account(c, account_id, uid)
        _validate_account_patch(patch)
        if patch.currency is not None:
            _reject_currency_relabel(c, account_id, uid, patch.currency)
        if (
            patch.off_budget is not None
            and c.execute(
                "SELECT 1 FROM accounts WHERE id=? AND off_budget != ?"
                " AND EXISTS (SELECT 1 FROM transactions WHERE account_id=?)",
                (account_id, int(patch.off_budget), account_id),
            ).fetchone()
        ):
            raise HTTPException(400, "budget participation cannot change after transactions exist")
        _update_account_fields(c, account_id, uid, patch)
        _update_account_connection(c, account_id, uid, patch.connection_id)
        _update_account_tails(c, account_id, patch.card_tails)
        validate_account_valuations(c, [account_id])
        c.commit()
        return {"ok": True}
    finally:
        c.close()


def _require_account(c: DatabaseConnection, account_id: int, uid: int) -> None:
    if not c.execute(
        "SELECT id FROM accounts WHERE id=? AND user_id=?",
        (account_id, uid),
    ).fetchone():
        raise HTTPException(404, "account not found")


def _reject_currency_relabel(
    c: DatabaseConnection, account_id: int, uid: int, currency: str
) -> None:
    """
    Refuse to re-denominate balances that are not covered anywhere else.

    An opening balance is stored in minor units of the account currency, and a
    reconcile receipt stores raw numbers with no units at all. Relabelling the
    account would silently read them as the new currency, so decline the edit
    and ask for a fresh account instead.
    """
    account = c.execute(
        "SELECT currency, opening_balance FROM accounts WHERE id=? AND user_id=?",
        (account_id, uid),
    ).fetchone()
    if account is None or normalize(row_str(account, "currency")) == validate_currency(currency):
        return
    receipts = c.execute(
        "SELECT 1 FROM reconcile_events WHERE account_id=? AND user_id=? LIMIT 1",
        (account_id, uid),
    ).fetchone()
    if row_int(account, "opening_balance") != 0 or receipts:
        raise HTTPException(
            400,
            "currency is a label on history, not a conversion: move any nonzero opening "
            "balance or reconcile receipts to a fresh account instead of relabelling",
        )


def _validate_account_patch(patch: AccountPatch) -> None:
    if patch.color is not None:
        _validate_color(patch.color)
    if patch.icon_image is not None:
        _validate_icon_image(patch.icon_image)


def _update_account_fields(
    c: DatabaseConnection,
    account_id: int,
    uid: int,
    patch: AccountPatch,
) -> None:
    _ensure_account_name_available(c, account_id, uid, patch.name)
    fields = (
        ("UPDATE accounts SET name=? WHERE id=?", patch.name),
        ("UPDATE accounts SET type=? WHERE id=?", patch.type),
        (
            "UPDATE accounts SET off_budget=? WHERE id=?",
            None if patch.off_budget is None else int(patch.off_budget),
        ),
        ("UPDATE accounts SET icon=? WHERE id=?", patch.icon),
        ("UPDATE accounts SET color=? WHERE id=?", patch.color),
        (
            "UPDATE accounts SET currency=? WHERE id=?",
            validate_currency(patch.currency) if patch.currency is not None else None,
        ),
        ("UPDATE accounts SET opening_balance=? WHERE id=?", patch.opening_balance),
        ("UPDATE accounts SET opening_date=? WHERE id=?", patch.opening_date),
        (
            "UPDATE accounts SET archived=? WHERE id=?",
            None if patch.archived is None else int(patch.archived),
        ),
        (
            "UPDATE accounts SET bank_ref=? WHERE id=?",
            None if patch.bank_ref is None else patch.bank_ref.strip(),
        ),
    )
    for sql, value in fields:
        if value is not None:
            c.execute(sql, (value, account_id))
    _update_icon_image(c, account_id, patch.icon_image)


def _update_icon_image(c: DatabaseConnection, account_id: int, image: str | None) -> None:
    if image is not None:
        c.execute("UPDATE accounts SET icon_image=? WHERE id=?", (image or None, account_id))


def _ensure_account_name_available(
    c: DatabaseConnection,
    account_id: int,
    uid: int,
    name: str | None,
) -> None:
    if (
        name is not None
        and c.execute(
            "SELECT id FROM accounts WHERE user_id=? AND name=? AND id<>?",
            (uid, name, account_id),
        ).fetchone()
    ):
        raise HTTPException(409, "account with this name already exists")


def _update_account_connection(
    c: DatabaseConnection,
    account_id: int,
    uid: int,
    connection_id: int | None,
) -> None:
    if connection_id is None:
        return
    if connection_id == 0:
        c.execute("UPDATE accounts SET connection_id=NULL WHERE id=?", (account_id,))
        return
    _owned_connection(c, connection_id, uid)
    c.execute("UPDATE accounts SET connection_id=? WHERE id=?", (connection_id, account_id))


def _update_account_tails(
    c: DatabaseConnection,
    account_id: int,
    tails: list[str] | None,
) -> None:
    if tails is not None:
        c.execute(
            "UPDATE accounts SET card_tails=? WHERE id=?",
            (_clean_tails(tails), account_id),
        )


def _check_deletion(c: DatabaseConnection, uid: int, account_id: int) -> None:
    if not c.execute(
        "SELECT id FROM accounts WHERE id=? AND user_id=?",
        (account_id, uid),
    ).fetchone():
        raise HTTPException(404, "account not found")
    if c.execute(
        "SELECT 1 FROM bank_connections WHERE pending_account_id=? AND user_id=?",
        (account_id, uid),
    ).fetchone():
        raise HTTPException(409, "Finish or cancel the bank sign-in before deleting this account.")
    if account_id in load_engine(c, uid).document.account_ids():
        raise HTTPException(409, "Reassign this account in Rules first, including paused rules.")
    account_count_row = c.execute(
        "SELECT COUNT(*) AS account_count FROM accounts WHERE user_id=?", (uid,)
    ).fetchone()
    if account_count_row is not None and row_int(account_count_row, "account_count") == 1:
        raise HTTPException(400, "cannot delete the last account")


@router.delete("/{account_id}")
def delete_account(
    account_id: int,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    reassign_to: Annotated[int | None, Query(alias="reassignTo")] = None,
) -> dict[str, bool]:
    """
    Handle Deleting an account reassigns its transactions to another account. A.

    transaction must always belong to an account, so a non-empty account cannot.
    be deleted without a reassign target, and the last account cannot be deleted.
    """
    uid = user.id
    c = conn()
    try:
        begin_write(c)
        _check_deletion(c, uid, account_id)
        has_tx = c.execute(
            "SELECT 1 FROM transactions WHERE account_id=? LIMIT 1",
            (account_id,),
        ).fetchone()
        if has_tx:
            if reassign_to is None:
                raise HTTPException(400, "account has transactions; a reassign target is required")
            target = c.execute(
                "SELECT a.currency AS source_currency, b.currency AS target_currency,"
                " a.off_budget AS source_off_budget, b.off_budget AS target_off_budget"
                " FROM accounts a JOIN accounts b ON b.user_id=a.user_id"
                " WHERE a.id=? AND b.id=? AND a.id<>b.id AND a.user_id=?",
                (account_id, reassign_to, uid),
            ).fetchone()
            if not target:
                raise HTTPException(400, "unknown reassign target")
            if row_str(target, "source_currency") != row_str(target, "target_currency"):
                raise HTTPException(409, "cannot reassign transactions across currencies")
            if target["source_off_budget"] != target["target_off_budget"]:
                raise HTTPException(409, "cannot reassign transactions across the budget boundary")
            if c.execute(
                "SELECT 1 FROM transactions a JOIN transactions b ON a.transfer_id=b.transfer_id"
                " WHERE a.account_id=? AND b.account_id=? LIMIT 1",
                (account_id, reassign_to),
            ).fetchone():
                raise HTTPException(409, "split transfers between these accounts first")

            moved = c.execute(
                "SELECT id, date, amount, currency, description FROM transactions"
                " WHERE account_id=?",
                (account_id,),
            ).fetchall()
            c.executemany(
                "UPDATE transactions SET account_id=?, hash=? WHERE id=?",
                [
                    (
                        reassign_to,
                        tx_hash(
                            reassign_to,
                            row_str(r, "date"),
                            row_int(r, "amount"),
                            row_str(r, "description"),
                            row_str(r, "currency"),
                        ),
                        row_int(r, "id"),
                    )
                    for r in moved
                ],
            )
            validate_account_valuations(c, [reassign_to])
        c.execute(
            "UPDATE users SET default_account_id=NULL WHERE default_account_id=?",
            (account_id,),
        )
        c.execute("DELETE FROM accounts WHERE id=?", (account_id,))
        c.commit()
        return {"ok": True}
    finally:
        c.close()


@router.post("/{account_id}/reconcile")
def reconcile_account(
    account_id: int,
    body: ReconcileBody,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> dict[str, int]:
    """
    Bring an account's computed balance to the real bank balance by posting a.

    single adjustment transaction for the difference. Returns the delta applied.
    """
    uid = user.id
    c = conn()
    try:
        begin_write(c)
        acc = c.execute(
            "SELECT opening_balance, currency FROM accounts WHERE id=? AND user_id=?",
            (account_id, uid),
        ).fetchone()
        if not acc:
            raise HTTPException(404, "account not found")

        account = balances(
            c, uid, {account_id: row_int(acc, "opening_balance")}, {account_id: body.actual_balance}
        )[account_id]
        current, delta = account.accepted, account.delta
        if delta is None:
            msg = "missing reconciliation result"
            raise RuntimeError(msg)
        now = datetime.now(UTC)
        adjustment_id = None
        if delta != 0:
            date = now.strftime("%Y-%m-%dT%H:%M:%S")
            desc = "Reconcile adjustment"
            currency = normalize(row_str(acc, "currency"))
            adjustment_id = c.execute(
                """
                INSERT INTO transactions
                   (date, amount, currency, base_amount, description, account_id, hash, source)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'adjustment')
                """,
                (
                    date,
                    delta,
                    currency,
                    to_base(c, delta, currency, base_currency(c, uid), date),
                    desc,
                    account_id,
                    tx_hash(account_id, date, delta, desc, currency),
                ),
            ).lastrowid
            validate_account_valuations(c, [account_id])
        c.execute(
            "INSERT INTO reconcile_events "
            "(account_id,user_id,created_at,actual_balance,"
            "computed_balance,delta,adjustment_tx_id) "
            "VALUES (?,?,?,?,?,?,?)",
            (account_id, uid, now.isoformat(), body.actual_balance, current, delta, adjustment_id),
        )
        c.commit()
        return {"delta": delta}
    finally:
        c.close()


@router.post("/reorder")
def reorder_accounts(
    body: Reorder,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> dict[str, bool]:
    """Handle reorder accounts."""
    uid = user.id
    c = conn()
    try:
        known = {
            row_int(r, "id") for r in c.execute("SELECT id FROM accounts WHERE user_id=?", (uid,))
        }
        if set(body.ids) != known:
            raise HTTPException(400, "ids must list every existing account exactly once")
        for sort, aid in enumerate(body.ids, 1):
            c.execute("UPDATE accounts SET sort=? WHERE id=?", (sort, aid))
        c.commit()
        return {"ok": True}
    finally:
        c.close()


class ReconcileReceipt(TypedDict):
    """Immutable balances with a nullable link to the live adjustment."""

    id: int
    createdAt: str
    actualBalance: int
    computedBalance: int
    delta: int
    adjustmentTxId: int | None


@router.get("/{account_id}/reconciles")
def reconcile_history(
    account_id: int, user: Annotated[AuthenticatedUser, Depends(current_user)]
) -> list[ReconcileReceipt]:
    """Return the most recent 50 reconciliation receipts, newest first."""
    c = conn()
    try:
        _require_account(c, account_id, user.id)
        rows = c.execute(
            "SELECT id,created_at,actual_balance,computed_balance,delta,adjustment_tx_id "
            "FROM reconcile_events WHERE account_id=? AND user_id=? ORDER BY id DESC LIMIT 50",
            (account_id, user.id),
        ).fetchall()
        return [
            {
                "id": row_int(row, "id"),
                "createdAt": row_str(row, "created_at"),
                "actualBalance": row_int(row, "actual_balance"),
                "computedBalance": row_int(row, "computed_balance"),
                "delta": row_int(row, "delta"),
                "adjustmentTxId": row_optional_int(row, "adjustment_tx_id"),
            }
            for row in rows
        ]
    finally:
        c.close()
