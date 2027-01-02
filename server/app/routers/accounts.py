# Copyright (c) 2026
"""Provide backend functionality."""

import re
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from monori.server.app.account_valuation import check_openings, prices_for_write
from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.currencies import validate as validate_currency
from monori.server.app.db import DatabaseConnection, begin_write
from monori.server.app.db_records import AccountRecord, db_int, row_int, row_optional_int, row_str
from monori.server.app.deps import AccountResponse, conn, serialize_account
from monori.server.app.domain_types import AccountType
from monori.server.app.importer import tx_hash
from monori.server.app.routers.account_reconciliation import reconcile
from monori.server.app.routers.accounts_models import (
    AccountBody,
    AccountIdResponse,
    AccountPatch,
    ReconcileBody,
    ReconcileReceipt,
    Reorder,
)
from monori.server.app.rules import load_engine

router = APIRouter(prefix="/api/accounts", tags=["accounts"])

HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")

MAX_ICON_IMAGE = 300_000
MAX_CARD_TAIL_DIGITS = 8

_ACCOUNT_FIELD_UPDATES = {
    "name": "UPDATE accounts SET name=? WHERE id=?",
    "type": "UPDATE accounts SET type=? WHERE id=?",
    "off_budget": "UPDATE accounts SET off_budget=? WHERE id=?",
    "icon": "UPDATE accounts SET icon=? WHERE id=?",
    "color": "UPDATE accounts SET color=? WHERE id=?",
    "opening_balance": "UPDATE accounts SET opening_balance=? WHERE id=?",
    "opening_date": "UPDATE accounts SET opening_date=? WHERE id=?",
    "archived": "UPDATE accounts SET archived=? WHERE id=?",
    "bank_ref": "UPDATE accounts SET bank_ref=? WHERE id=?",
}
_CROSS_BUDGET_REFUND = (
    "SELECT 1 FROM refund_links r"
    " JOIN transactions p ON p.id=r.original_tx_id"
    " JOIN transactions t ON t.id=r.refund_tx_id"
    " JOIN accounts a ON a.id=p.account_id JOIN accounts b ON b.id=t.account_id"
    " WHERE ? IN (a.id, b.id) AND a.off_budget<>b.off_budget LIMIT 1"
)
_HAS_MOVEMENTS = "SELECT 1 FROM transactions WHERE account_id=? LIMIT 1"
_REASSIGNMENT_TARGET = (
    "SELECT a.currency AS source_currency, b.currency AS target_currency,"
    " a.off_budget AS source_off_budget, b.off_budget AS target_off_budget"
    " FROM accounts a JOIN accounts b ON b.user_id=a.user_id"
    " WHERE a.id=? AND b.id=? AND a.id<>b.id AND a.user_id=?"
)
_TRANSFER_BETWEEN_ACCOUNTS = (
    "SELECT 1 FROM transactions a JOIN transactions b ON a.transfer_id=b.transfer_id"
    " WHERE a.account_id=? AND b.account_id=? LIMIT 1"
)
_MOVEMENTS_TO_REASSIGN = (
    "SELECT id, date, amount, description, currency, actual_account_amount"
    " FROM transactions WHERE account_id=?"
)
_REASSIGN_MOVEMENT = "UPDATE transactions SET account_id=?, hash=?, base_amount=? WHERE id=?"
_CLEAR_DEFAULT = "UPDATE users SET default_account_id=NULL WHERE default_account_id=?"
_DELETE_ACCOUNT = "DELETE FROM accounts WHERE id=?"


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


@router.get("")
def list_accounts(
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> list[AccountResponse]:
    """Handle list accounts."""
    uid = user.id
    c = conn()
    try:
        return [
            serialize_account(AccountRecord.from_row(r))
            for r in c.execute(
                "SELECT id, name, type, icon, color, icon_image, currency, sort, archived,"
                " off_budget, opening_balance, opening_date, connection_id, bank_ref, card_tails"
                " FROM accounts WHERE user_id=? ORDER BY sort, id",
                (uid,),
            )
        ]
    finally:
        c.close()


@router.post("")
def create_account(
    body: AccountBody,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> AccountIdResponse:
    """Handle create account."""
    return insert_account(body, user.id)


def _account_style(body: AccountBody) -> tuple[AccountType, str, str]:
    account_type = body.type or AccountType.OTHER
    icon = body.icon or "wallet"
    color = body.color or "#5b6472"
    return account_type, icon, color


def insert_account(body: AccountBody, uid: int, *, valued: bool = False) -> AccountIdResponse:
    """Check the opening before commit only for trusted valued writes."""
    account_type, icon, color = _account_style(body)
    currency = body.currency or "RUB"
    opening_balance = body.opening_balance if body.opening_balance is not None else 0
    bank_ref = (body.bank_ref or "").strip()
    _validate_color(color)
    _validate_icon_image(body.icon_image)
    c = conn()
    try:
        if valued is True:
            begin_write(c)
            if body.currency is not None:
                currency = validate_currency(body.currency, "")
        connection_id = _check_account(c, uid, body)
        max_sort = _last_position(c, uid)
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
        if valued is True:
            check_openings(c, uid, {db_int(cur.lastrowid, "account id")})
        c.commit()
        return AccountIdResponse(id=cur.lastrowid)
    finally:
        c.close()


@router.patch("/{account_id}")
def patch_account(
    account_id: int,
    patch: AccountPatch,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> dict[str, bool]:
    """Handle patch account."""
    return update_account(account_id, patch, user.id)


def update_account(
    account_id: int, patch: AccountPatch, uid: int, *, valued: bool = False
) -> dict[str, bool]:
    """Update metadata atomically with any requested opening change."""
    c = conn()
    try:
        begin_write(c)
        currency = _require_account(c, account_id, uid)
        if patch.currency is not None and patch.currency != currency:
            raise HTTPException(409, "account currency cannot be changed")
        _validate_account_patch(patch)
        _update_account_fields(c, account_id, uid, patch)
        if (
            patch.off_budget is not None
            and c.execute(_CROSS_BUDGET_REFUND, (account_id,)).fetchone()
        ):
            raise HTTPException(
                409, "unlink refunds between accounts before changing budget participation"
            )
        _update_account_connection(c, account_id, uid, patch.connection_id)
        _update_account_tails(c, account_id, patch.card_tails)
        if valued is True and (patch.opening_balance is not None or patch.opening_date is not None):
            check_openings(c, uid, {account_id})
        c.commit()
        return {"ok": True}
    finally:
        c.close()


def _require_account(c: DatabaseConnection, account_id: int, uid: int) -> str:
    row = c.execute(
        "SELECT currency FROM accounts WHERE id=? AND user_id=?", (account_id, uid)
    ).fetchone()
    if row is None:
        raise HTTPException(404, "account not found")
    return row_str(row, "currency")


def _validate_account_patch(patch: AccountPatch) -> None:
    if patch.color is not None:
        _validate_color(patch.color)
    if patch.icon_image is not None:
        _validate_icon_image(patch.icon_image)


def _update_account_fields(
    c: DatabaseConnection, account_id: int, uid: int, patch: AccountPatch
) -> None:
    _ensure_account_name_available(c, account_id, uid, patch.name)
    fields: dict[str, str | int | None] = {
        "name": patch.name,
        "type": patch.type,
        "off_budget": None if patch.off_budget is None else int(patch.off_budget),
        "icon": patch.icon,
        "color": patch.color,
        "opening_balance": patch.opening_balance,
        "opening_date": patch.opening_date,
        "archived": None if patch.archived is None else int(patch.archived),
        "bank_ref": None if patch.bank_ref is None else patch.bank_ref.strip(),
    }
    for field, value in fields.items():
        if value is not None:
            c.execute(_ACCOUNT_FIELD_UPDATES[field], (value, account_id))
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
    return remove_account(account_id, user.id, reassign_to)


def remove_account(
    account_id: int, uid: int, reassign_to: int | None, *, valued: bool = False
) -> dict[str, bool]:
    """Require a compatible destination and check its opening after the move."""
    c = conn()
    try:
        begin_write(c)
        _check_deletion(c, uid, account_id)
        has_tx = c.execute(_HAS_MOVEMENTS, (account_id,)).fetchone()
        if has_tx:
            if reassign_to is None:
                raise HTTPException(400, "account has transactions; a reassign target is required")
            target = c.execute(_REASSIGNMENT_TARGET, (account_id, reassign_to, uid)).fetchone()
            if not target:
                raise HTTPException(400, "unknown reassign target")
            if row_str(target, "source_currency") != row_str(target, "target_currency"):
                raise HTTPException(409, "cannot reassign transactions across currencies")
            if target["source_off_budget"] != target["target_off_budget"]:
                raise HTTPException(409, "cannot reassign transactions across the budget boundary")
            if c.execute(_TRANSFER_BETWEEN_ACCOUNTS, (account_id, reassign_to)).fetchone():
                raise HTTPException(409, "split transfers between these accounts first")

            prices = prices_for_write(c, uid, reassign_to, valued=valued)
            moved = c.execute(_MOVEMENTS_TO_REASSIGN, (account_id,)).fetchall()
            c.executemany(
                _REASSIGN_MOVEMENT,
                [
                    (
                        reassign_to,
                        tx_hash(
                            reassign_to,
                            row_str(r, "date"),
                            row_int(r, "amount"),
                            row_str(r, "description"),
                        ),
                        prices.moved_base(r) if prices else None,
                        row_int(r, "id"),
                    )
                    for r in moved
                ],
            )
            if prices:
                prices.check_opening()
        c.execute(_CLEAR_DEFAULT, (account_id,))
        c.execute(_DELETE_ACCOUNT, (account_id,))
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
    return reconcile(account_id, user.id, body.actual_balance)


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


def _check_account(c: DatabaseConnection, uid: int, body: AccountBody) -> int | None:

    if c.execute(
        "SELECT id FROM accounts WHERE user_id=? AND name=?",
        (uid, body.name),
    ).fetchone():
        raise HTTPException(409, "account with this name already exists")
    connection_id = body.connection_id
    if connection_id:
        _owned_connection(c, connection_id, uid)

    return connection_id


def _last_position(c: DatabaseConnection, uid: int) -> int:
    max_sort_row = c.execute(
        "SELECT COALESCE(MAX(sort),0) AS max_sort FROM accounts WHERE user_id=?",
        (uid,),
    ).fetchone()
    return row_int(max_sort_row, "max_sort") if max_sort_row is not None else 0
