# Copyright (c) 2026
"""
Manage recurring payments and advance due schedules under the ledger write lock.
"""

import calendar
import os
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import ConfigDict, Field
from pydantic.dataclasses import dataclass as validated

from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.db import begin_write
from monori.server.app.db_records import (
    db_int,
    row_int,
    row_optional_int,
    row_optional_str,
    row_str,
)
from monori.server.app.db_types import DatabaseConnection, DatabaseRow
from monori.server.app.deps import IdResponse, conn
from monori.server.app.importer import tx_hash
from monori.server.app.value_types import Money


def _require_enabled() -> None:
    if os.getenv("MONORI_RECURRING") != "1":
        raise HTTPException(409, "recurring payments are disabled")


router = APIRouter(
    prefix="/api/recurring", tags=["recurring"], dependencies=[Depends(_require_enabled)]
)
User = Annotated[AuthenticatedUser, Depends(current_user)]
MAX_MATERIALIZED_OCCURRENCES = 200


@validated(config=ConfigDict(extra="forbid"), kw_only=True)
class RecurringBody:
    """
    Editable schedule fields; amounts use signed minor units.
    """

    account_id: int = Field(alias="accountId")
    category_id: int | None = Field(default=None, alias="categoryId")
    payee: str = ""
    description: str = ""
    amount: Money
    frequency: Literal["daily", "weekly", "monthly", "yearly"]
    interval: int = Field(default=1, ge=1, le=366)
    start_date: date = Field(alias="startDate")
    end_date: date | None = Field(default=None, alias="endDate")
    auto_create: bool = Field(default=True, alias="autoCreate")

    def values_for_write(self, next_date: date) -> tuple[str | int | None, ...]:
        """
        Bind the shared insert and update fields in column order.
        """
        return (
            self.account_id,
            self.category_id,
            self.payee,
            self.description,
            self.amount,
            self.frequency,
            self.interval,
            self.start_date.isoformat(),
            next_date.isoformat(),
            self.end_date.isoformat() if self.end_date else None,
            int(self.auto_create),
        )


type RecurringRow = dict[str, str | int | bool | None]


def _serialize(row: DatabaseRow) -> RecurringRow:
    return {
        "id": row_int(row, "id"),
        "accountId": row_int(row, "account_id"),
        "categoryId": row_optional_int(row, "category_id"),
        "payee": row_str(row, "payee"),
        "description": row_str(row, "description"),
        "amount": row_int(row, "amount"),
        "frequency": row_str(row, "frequency"),
        "interval": row_int(row, "interval"),
        "startDate": row_str(row, "start_date"),
        "nextDate": row_str(row, "next_date"),
        "endDate": row_optional_str(row, "end_date"),
        "autoCreate": bool(row_int(row, "auto_create")),
        "active": bool(row_int(row, "active")),
    }


def advance(value: date, frequency: str, interval: int, *, anchor: date) -> date:
    """
    Preserve the original day or month-end across shorter months.
    """
    if frequency == "daily":
        return value + timedelta(days=interval)
    if frequency == "weekly":
        return value + timedelta(weeks=interval)
    months = interval if frequency == "monthly" else interval * 12
    year, index = divmod(value.year * 12 + value.month - 1 + months, 12)
    month = index + 1
    last = calendar.monthrange(year, month)[1]
    month_end = anchor.day == calendar.monthrange(anchor.year, anchor.month)[1]
    return date(year, month, last if month_end else min(anchor.day, last))


def _validate_refs(c: DatabaseConnection, uid: int, body: RecurringBody) -> None:
    if not c.execute(
        "SELECT 1 FROM accounts WHERE id=? AND user_id=?", (body.account_id, uid)
    ).fetchone():
        raise HTTPException(400, "unknown account")
    if body.category_id is not None:
        category = c.execute(
            "SELECT t.transaction_sign FROM categories c"
            " JOIN category_groups g ON g.id=c.group_id"
            " JOIN category_group_types t ON t.id=g.type_id"
            " WHERE c.id=? AND g.user_id=?",
            (body.category_id, uid),
        ).fetchone()
        if not category:
            raise HTTPException(400, "unknown category")
        if row_int(category, "transaction_sign") != (-1 if body.amount < 0 else 1):
            raise HTTPException(400, "category does not match transaction direction")
    if body.end_date and body.end_date < body.start_date:
        raise HTTPException(400, "end date must not precede start date")


def _record(c: DatabaseConnection, row: DatabaseRow, due: date, created: list[int]) -> None:
    rid = row_int(row, "id")
    tx_id = None
    if row_int(row, "auto_create"):
        timestamp = f"{due}T12:00:00"
        digest = tx_hash(
            row_int(row, "account_id"), timestamp, row_int(row, "amount"), row_str(row, "payee")
        )
        cur = c.execute(
            """
            INSERT INTO transactions
            (date, amount, description, bank_category, mcc, category_id, account_id,
             comment, hash, source, currency)
            SELECT ?, r.amount, r.payee, '', '', r.category_id, r.account_id,
                   r.description, ?, 'recurring', a.currency
            FROM recurring_transactions r JOIN accounts a ON a.id=r.account_id WHERE r.id=?
            """,
            (timestamp, digest, rid),
        )
        tx_id = db_int(cur.lastrowid)
        created.append(tx_id)
    c.execute(
        "INSERT INTO recurring_occurrences (recurring_id, due_date, transaction_id,"
        " reminder_pending) VALUES (?, ?, ?, ?)",
        (rid, due.isoformat(), tx_id, int(tx_id is None)),
    )


def _materialize(c: DatabaseConnection, uid: int, today: date) -> tuple[list[int], bool]:
    created: list[int] = []
    truncated = False
    rows = c.execute(
        "SELECT * FROM recurring_transactions WHERE user_id=? AND active=1"
        " AND next_date<=? ORDER BY next_date, id",
        (uid, today.isoformat()),
    ).fetchall()
    for row in rows:
        due = date.fromisoformat(row_str(row, "next_date"))
        start = date.fromisoformat(row_str(row, "start_date"))
        end = row_optional_str(row, "end_date")
        cutoff = min(today, date.fromisoformat(end)) if end else today
        for _ in range(MAX_MATERIALIZED_OCCURRENCES):
            if due > cutoff:
                break
            _record(c, row, due, created)
            due = advance(due, row_str(row, "frequency"), row_int(row, "interval"), anchor=start)
        truncated |= due <= cutoff
        c.execute(
            "UPDATE recurring_transactions SET next_date=?, active=? WHERE id=?",
            (due.isoformat(), int(end is None or due.isoformat() <= end), row_int(row, "id")),
        )
    return created, truncated


@router.get("")
def list_recurring(user: User) -> dict[str, list[RecurringRow] | list[int] | bool]:
    """
    Process due payments exactly once before returning the user's schedules.
    """
    with closing(conn()) as c:
        begin_write(c)
        created, truncated = _materialize(c, user.id, datetime.now(UTC).date())
        rows = c.execute(
            "SELECT * FROM recurring_transactions WHERE user_id=?"
            " ORDER BY active DESC, next_date, id",
            (user.id,),
        ).fetchall()
        pending = c.execute(
            "SELECT recurring_id, due_date FROM recurring_occurrences o"
            " JOIN recurring_transactions r ON r.id=o.recurring_id"
            " WHERE r.user_id=? AND reminder_pending=1 ORDER BY due_date, recurring_id",
            (user.id,),
        ).fetchall()
        reminders: list[RecurringRow] = [
            {"recurringId": row_int(o, "recurring_id"), "dueDate": row_str(o, "due_date")}
            for o in pending
        ]
        c.commit()
        return {
            "rows": [_serialize(row) for row in rows],
            "createdTransactionIds": created,
            "dueReminders": reminders,
            "materializationTruncated": truncated,
        }


@router.post("")
def create_recurring(body: RecurringBody, user: User) -> IdResponse:
    """
    Create a schedule starting on its first due date.
    """
    with closing(conn()) as c:
        begin_write(c)
        _validate_refs(c, user.id, body)
        cur = c.execute(
            """
            INSERT INTO recurring_transactions
            (user_id, account_id, category_id, payee, description, amount, frequency, interval,
             start_date, next_date, end_date, auto_create, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (user.id, *body.values_for_write(body.start_date), datetime.now(UTC).isoformat()),
        )
        c.commit()
        return IdResponse(id=cur.lastrowid)


@router.put("/{recurring_id}")
def edit_recurring(recurring_id: int, body: RecurringBody, user: User) -> dict[str, bool]:
    """
    Reschedule pending payments without rewriting recorded ledger history.
    """
    with closing(conn()) as c:
        begin_write(c)
        row = c.execute(
            "SELECT start_date, (SELECT MAX(due_date) FROM recurring_occurrences"
            " WHERE recurring_id=r.id) AS last_due FROM recurring_transactions r"
            " WHERE id=? AND user_id=?",
            (recurring_id, user.id),
        ).fetchone()
        if not row:
            raise HTTPException(404, "recurring transaction not found")
        _validate_refs(c, user.id, body)
        last = row_optional_str(row, "last_due")
        due = body.start_date
        if last and due.isoformat() <= last:
            if due.isoformat() != row_str(row, "start_date"):
                raise HTTPException(400, "new start date must follow the last processed occurrence")
            due = advance(
                date.fromisoformat(last), body.frequency, body.interval, anchor=body.start_date
            )
        c.execute(
            "UPDATE recurring_transactions SET account_id=?, category_id=?, payee=?,"
            " description=?, amount=?, frequency=?, interval=?, start_date=?, next_date=?,"
            " end_date=?, auto_create=?, active=? WHERE id=? AND user_id=?",
            (
                *body.values_for_write(due),
                int(not body.end_date or due <= body.end_date),
                recurring_id,
                user.id,
            ),
        )
        c.commit()
        return {"ok": True}


@router.delete("/{recurring_id}")
def delete_recurring(recurring_id: int, user: User) -> dict[str, bool]:
    """
    Remove a schedule, leaving its transactions in the ledger.
    """
    with closing(conn()) as c:
        begin_write(c)
        cur = c.execute(
            "DELETE FROM recurring_transactions WHERE id=? AND user_id=?", (recurring_id, user.id)
        )
        if not cur.rowcount:
            raise HTTPException(404, "recurring transaction not found")
        c.commit()
        return {"ok": True}


@router.delete("/{recurring_id}/reminders/{due_date}")
def acknowledge_reminder(recurring_id: int, due_date: date, user: User) -> dict[str, bool]:
    """
    Clear one pending reminder without removing its occurrence history.
    """
    with closing(conn()) as c:
        begin_write(c)
        c.execute(
            "UPDATE recurring_occurrences SET reminder_pending=0 WHERE recurring_id=?"
            " AND due_date=? AND recurring_id IN"
            " (SELECT id FROM recurring_transactions WHERE user_id=?)",
            (recurring_id, due_date.isoformat(), user.id),
        )
        c.commit()
        return {"ok": True}
