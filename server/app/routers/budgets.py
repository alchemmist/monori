# Copyright (c) 2026
"""Provide backend functionality."""

from typing import Annotated, cast

import monori_mfk
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import ConfigDict, Field, TypeAdapter
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.db import DatabaseConnection, begin_write
from monori.server.app.db_records import row_int
from monori.server.app.deps import SnapshotResponse, conn, snapshot
from monori.server.app.pg_runtime import Connection
from monori.server.app.value_types import Money

router = APIRouter(prefix="/api/budgets", tags=["budgets"])
MONTHS_IN_YEAR = 12


_CONFIG = ConfigDict(extra="forbid", populate_by_name=True)


@pydantic_dataclass(config=_CONFIG)
class BudgetCell:
    """Represent BudgetCell."""

    year: int
    month: int
    amount: Money
    category_id: int = Field(alias="categoryId")


@pydantic_dataclass(config=_CONFIG)
class BudgetEdit(BudgetCell):
    """Optional precondition for clients that loaded the previous assignment."""

    expected_amount: Money | None = Field(default=None, alias="expectedAmount")


@pydantic_dataclass(config=_CONFIG)
class BulkBody:
    """Represent BulkBody."""

    cells: list[BudgetEdit]


@pydantic_dataclass(config=_CONFIG)
class CopyBody:
    """Represent CopyBody."""

    from_year: int = Field(alias="fromYear")
    to_year: int = Field(alias="toYear")
    from_month: int | None = Field(default=None, alias="fromMonth")
    to_month: int | None = Field(default=None, alias="toMonth")


@pydantic_dataclass(config=_CONFIG)
class OkResponse:
    """Represent OkResponse."""

    ok: bool


@pydantic_dataclass(config=_CONFIG)
class SetResponse:
    """Represent SetResponse."""

    set: int


@pydantic_dataclass(config=_CONFIG)
class CopyResponse:
    """Represent CopyResponse."""

    copied: int
    budgets: list[BudgetCell]


def _set_cell(c: DatabaseConnection, cell: BudgetEdit, uid: int) -> None:
    if not 1 <= cell.month <= MONTHS_IN_YEAR:
        raise HTTPException(422, "month must be between 1 and 12")
    if not c.execute(
        "SELECT c.id FROM categories c JOIN category_groups g ON g.id = c.group_id"
        " WHERE c.id=? AND g.user_id=?",
        (cell.category_id, uid),
    ).fetchone():
        raise HTTPException(400, "unknown category")
    if cell.expected_amount is not None:
        stored = c.execute(
            "SELECT amount FROM budgets WHERE category_id=? AND year=? AND month=?",
            (cell.category_id, cell.year, cell.month),
        ).fetchone()
        if (row_int(stored, "amount") if stored else 0) != cell.expected_amount:
            raise HTTPException(409, "budget assignment changed; reload before saving")
    if cell.amount == 0:
        c.execute(
            "DELETE FROM budgets WHERE category_id=? AND year=? AND month=?",
            (cell.category_id, cell.year, cell.month),
        )
    else:
        c.execute(
            """INSERT INTO budgets (category_id, year, month, amount) VALUES (?, ?, ?, ?)
               ON CONFLICT(category_id, year, month) DO UPDATE SET amount=excluded.amount""",
            (cell.category_id, cell.year, cell.month, cell.amount),
        )


@router.put("")
def put_budget(
    cell: BudgetEdit,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> OkResponse:
    """Handle put budget."""
    uid = user.id
    c = conn()
    try:
        begin_write(c)
        _set_cell(c, cell, uid)
        c.commit()
        return OkResponse(ok=True)
    finally:
        c.close()


@router.post("/bulk")
def bulk_budgets(
    body: BulkBody,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> SetResponse:
    """Handle bulk budgets."""
    uid = user.id
    c = conn()
    try:
        begin_write(c)
        for cell in body.cells:
            _set_cell(c, cell, uid)
        c.commit()
        return SetResponse(set=len(body.cells))
    finally:
        c.close()


@router.post("/copy")
def copy_budgets(
    body: CopyBody,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> CopyResponse:
    """
    Copy month->month (both months given) or a whole year->year (months.

    omitted). The destination scope is cleared first, so it becomes an exact.
    copy of the source.
    """
    uid = user.id
    from_month = body.from_month
    to_month = body.to_month
    month_mode = from_month is not None and to_month is not None
    year_mode = from_month is None and to_month is None
    if not (month_mode or year_mode):
        raise HTTPException(400, "give both fromMonth and toMonth, or neither")
    c = conn()
    try:
        begin_write(c)
        copied: list[BudgetCell] = []
        if month_mode:
            from_month = cast("int", from_month)
            to_month = cast("int", to_month)
            src = c.execute(
                "SELECT category_id, amount FROM budgets WHERE year=? AND month=?"
                " AND category_id IN (SELECT c.id FROM categories c"
                " JOIN category_groups g ON g.id = c.group_id WHERE g.user_id=?)"
                " ORDER BY category_id",
                (body.from_year, from_month, uid),
            ).fetchall()
            c.execute(
                "DELETE FROM budgets WHERE year=? AND month=?"
                " AND category_id IN (SELECT c.id FROM categories c"
                " JOIN category_groups g ON g.id = c.group_id WHERE g.user_id=?)",
                (body.to_year, to_month, uid),
            )
            for r in src:
                c.execute(
                    "INSERT INTO budgets (category_id, year, month, amount) VALUES (?, ?, ?, ?)",
                    (r["category_id"], body.to_year, to_month, r["amount"]),
                )
                copied.append(
                    BudgetCell(
                        categoryId=row_int(r, "category_id"),
                        year=body.to_year,
                        month=to_month,
                        amount=row_int(r, "amount"),
                    )
                )
        else:
            src = c.execute(
                "SELECT category_id, month, amount FROM budgets WHERE year=?"
                " AND category_id IN (SELECT c.id FROM categories c"
                " JOIN category_groups g ON g.id = c.group_id WHERE g.user_id=?)"
                " ORDER BY month, category_id",
                (body.from_year, uid),
            ).fetchall()
            c.execute(
                "DELETE FROM budgets WHERE year=? AND category_id IN (SELECT c.id FROM categories c"
                " JOIN category_groups g ON g.id = c.group_id WHERE g.user_id=?)",
                (body.to_year, uid),
            )
            for r in src:
                c.execute(
                    "INSERT INTO budgets (category_id, year, month, amount) VALUES (?, ?, ?, ?)",
                    (r["category_id"], body.to_year, r["month"], r["amount"]),
                )
                copied.append(
                    BudgetCell(
                        categoryId=row_int(r, "category_id"),
                        year=body.to_year,
                        month=row_int(r, "month"),
                        amount=row_int(r, "amount"),
                    )
                )
        c.commit()
        return CopyResponse(copied=len(copied), budgets=copied)
    finally:
        c.close()


@router.get("/basis", response_class=Response)
def budget_basis(
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    floor: Annotated[str, Query(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")],
) -> Response:
    """Export one consistent, private budget projection without transaction details."""
    c = conn()
    try:
        if isinstance(c, Connection):
            c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        else:
            c.execute("BEGIN")
        ledger = snapshot(c, user.id)
    finally:
        c.close()
    data = TypeAdapter(SnapshotResponse).dump_json(ledger, by_alias=True)
    try:
        packet = monori_mfk.budget_basis(data, floor)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return Response(
        content=packet,
        media_type="application/vnd.monori.mfk",
        headers={"Cache-Control": "private, no-store"},
    )
