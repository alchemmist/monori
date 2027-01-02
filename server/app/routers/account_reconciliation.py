# Copyright (c) 2026
"""Post a reconciliation adjustment and its immutable receipt together."""

from datetime import UTC, datetime

from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError

from monori.server.app.account_valuation import prices_for_write
from monori.server.app.db import begin_write
from monori.server.app.db_records import row_int
from monori.server.app.deps import conn
from monori.server.app.finance import balances
from monori.server.app.importer import tx_hash
from monori.server.app.value_types import Money

_NON_NATIVE_MOVEMENT = (
    "SELECT 1 FROM transactions WHERE account_id=? AND"
    " (currency IS NULL OR currency<>? OR actual_account_amount IS NOT NULL) LIMIT 1"
)
_OWNED_OPENING = "SELECT opening_balance FROM accounts WHERE id=? AND user_id=?"
_INSERT_RECEIPT = (
    "INSERT INTO reconcile_events "
    "(account_id,user_id,created_at,actual_balance,"
    "computed_balance,delta,adjustment_tx_id) "
    "VALUES (?,?,?,?,?,?,?)"
)


def reconcile(
    account_id: int, uid: int, actual_balance: int, *, valued: bool = False
) -> dict[str, int]:
    """Allow the raw balance adapter only for native movements on the valued path."""
    try:
        TypeAdapter(Money).validate_python(actual_balance, strict=True)
    except ValidationError as error:
        raise HTTPException(422, "balance exceeds the application money range") from error
    c = conn()
    try:
        begin_write(c)
        prices = prices_for_write(c, uid, account_id, valued=valued)
        if prices:
            if c.execute(_NON_NATIVE_MOVEMENT, (account_id, prices.currency)).fetchone():
                raise HTTPException(409, "reconciliation requires native account movements")
            opening = prices.opening_balance
        else:
            acc = c.execute(_OWNED_OPENING, (account_id, uid)).fetchone()
            if not acc:
                raise HTTPException(404, "account not found")
            opening = row_int(acc, "opening_balance")

        account = balances(c, uid, {account_id: opening}, {account_id: actual_balance})[account_id]
        current, delta = account.accepted, account.delta
        if delta is None:
            msg = "missing reconciliation result"
            raise RuntimeError(msg)
        now = datetime.now(UTC)
        adjustment_id = None
        if delta != 0:
            date = now.strftime("%Y-%m-%dT%H:%M:%S")
            desc = "Reconcile adjustment"
            adjustment_id = c.execute(
                """
                INSERT INTO transactions
                    (date, amount, description, account_id, hash, source, currency, base_amount)
                VALUES (?, ?, ?, ?, ?, 'adjustment', ?, ?)
                """,
                (
                    date,
                    delta,
                    desc,
                    account_id,
                    tx_hash(account_id, date, delta, desc),
                    prices.currency if prices else "",
                    prices.to_base(delta, date) if prices else None,
                ),
            ).lastrowid
        if prices:
            prices.check_opening()
        c.execute(
            _INSERT_RECEIPT,
            (account_id, uid, now.isoformat(), actual_balance, current, delta, adjustment_id),
        )
        c.commit()
        return {"delta": delta}
    finally:
        c.close()
