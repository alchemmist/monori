# Copyright (c) 2026
"""Provide backend functionality."""

import hashlib
import json
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from threading import Lock
from time import perf_counter
from typing import Annotated, cast

import monori_mfk
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import ConfigDict, Field, TypeAdapter
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.server.app import live, load_trace
from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.db import DatabaseConnection, begin_write
from monori.server.app.db_records import row_int, row_optional_str, row_str
from monori.server.app.deps import SnapshotResponse, conn, snapshot
from monori.server.app.pg_runtime import Connection
from monori.server.app.value_types import BudgetMonth, BudgetYear, Money

router = APIRouter(prefix="/api/budgets", tags=["budgets"])


_CONFIG = ConfigDict(extra="forbid", populate_by_name=True)


@pydantic_dataclass(config=_CONFIG)
class BudgetCell:
    """Represent BudgetCell."""

    year: BudgetYear
    month: BudgetMonth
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

    from_year: BudgetYear = Field(alias="fromYear")
    to_year: BudgetYear = Field(alias="toYear")
    from_month: BudgetMonth | None = Field(default=None, alias="fromMonth")
    to_month: BudgetMonth | None = Field(default=None, alias="toMonth")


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


@contextmanager
def _read() -> Iterator[DatabaseConnection]:
    """Keep the presentation metadata and the financial packet on one read snapshot."""
    c = conn()
    try:
        if isinstance(c, Connection):
            c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        else:
            c.execute("BEGIN")
        yield c
    finally:
        c.close()


def _packet(data: bytes, floor: str) -> bytes:
    """Compile authenticated facts using the native binding."""
    try:
        with load_trace.stage("mfk.budget_basis"):
            return monori_mfk.budget_basis(data, floor)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/basis", response_class=Response)
def budget_basis(
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    floor: Annotated[str, Query(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")],
) -> Response:
    """Export one consistent, private budget projection without transaction details."""
    with _read() as c:
        ledger = snapshot(c, user.id)
    return Response(
        content=_packet(TypeAdapter(SnapshotResponse).dump_json(ledger, by_alias=True), floor),
        media_type="application/vnd.monori.mfk",
        headers={"Cache-Control": "private, no-store"},
    )


_VIEWS: dict[tuple[int, int, int | None, bytes], bytes] = {}
_VIEW_LOCK = Lock()
_TABLE_LOCK = Lock()
_VIEW_LIMIT = 32
_MAX_FRAME = 1024 * 1024


def _facts(c: DatabaseConnection, user_id: int) -> str:
    """Fetch only projection inputs, without constructing a Python record per movement."""
    aggregate = (
        "SELECT COALESCE(CAST(json_agg(json_build_array("
        if isinstance(c, Connection)
        else "SELECT COALESCE(CAST(json_group_array(json_array("
    )
    fields = """t.id, t.date, t.amount, t.category_id, t.account_id, t.transfer_id, t.source,
                      r.original_tx_id, CAST(r.part_uid AS TEXT))) AS TEXT), '[]') AS facts
               FROM transactions t JOIN accounts a ON a.id=t.account_id
               LEFT JOIN refund_links r ON r.refund_tx_id=t.id AND EXISTS (
                   SELECT 1 FROM transactions p JOIN accounts b ON b.id=p.account_id
                   WHERE p.id=r.original_tx_id AND b.user_id=a.user_id)
               WHERE a.user_id=? AND t.hidden=0"""
    (row,) = c.execute(aggregate + fields, (user_id,)).fetchall()
    return row_str(row, "facts")


def _response(frame: bytes, cursor: str, started: float, read: float, *, hit: bool) -> Response:
    """Return timings without exposing financial facts or internal identifiers."""
    cache = "hit" if hit else "miss"
    load_trace.budget_timing(cache, started, read)
    return Response(
        content=frame,
        media_type="application/vnd.monori.budget",
        headers={
            "Cache-Control": "private, no-store",
            "X-Monori-Cursor": cursor,
            "Server-Timing": f"read;dur={(read - started) * 1000:.2f}, "
            f"project;dur={(perf_counter() - read) * 1000:.2f}, cache;desc={cache}",
        },
    )


def _view_frame(payload: bytes, packet: bytes, year: int | None) -> bytes:
    """
    Frame one projection, optionally including its initial budget table.
    """
    if year is None or not _TABLE_LOCK.acquire(blocking=False):
        return b"MBV1" + len(payload).to_bytes(4, "little") + payload + packet
    try:
        with load_trace.stage("mfk.budget_table"):
            table = monori_mfk.budget_table(packet, year)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        _TABLE_LOCK.release()
    return (
        b"MBV2"
        + len(payload).to_bytes(4, "little")
        + len(table).to_bytes(4, "little")
        + len(packet).to_bytes(4, "little")
        + payload
        + table
        + packet
    )


@router.get("/view", response_class=Response)
def budget_view(
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    floor: Annotated[int, Query(ge=1000, le=9999)],
    year: Annotated[int | None, Query(ge=1000, le=9999)] = None,
) -> Response:
    """Frame the editor metadata and native packet without shipping ledger rows."""
    started = perf_counter()
    cursor = live.revision(user.id).cursor
    counts: Counter[int] = Counter()

    with load_trace.stage("db.budget"), _read() as c:
        ledger = snapshot(c, user.id, tx_limit=0)
        parts: dict[int, list[dict[str, int | str | None]]] = {}
        for part in c.execute(
            """SELECT s.id, s.transaction_id, s.category_id, s.amount, CAST(s.uid AS TEXT) AS uid
               FROM splits s JOIN transactions t ON t.id=s.transaction_id
               JOIN accounts a ON a.id=t.account_id WHERE a.user_id=? AND t.hidden=0
               ORDER BY s.transaction_id, s.sort, s.id""",
            (user.id,),
        ):
            category = row_int(part, "category_id")
            counts[category] += 1
            parts.setdefault(row_int(part, "transaction_id"), []).append(
                {
                    "id": row_int(part, "id"),
                    "uid": row_optional_str(part, "uid"),
                    "categoryId": category,
                    "amount": row_int(part, "amount"),
                }
            )
        with load_trace.stage("db.budget.facts"):
            facts = _facts(c, user.id)
    read = perf_counter()
    metadata = TypeAdapter(SnapshotResponse).dump_python(ledger, mode="json", by_alias=True)
    digest = hashlib.sha256(json.dumps([metadata, parts], separators=(",", ":")).encode())
    digest.update(facts.encode())
    key = (user.id, floor, year, digest.digest())
    with _VIEW_LOCK:
        cached = _VIEWS.get(key)
    if cached is not None:
        return _response(cached, cursor, started, read, hit=True)
    rows, first, last = _view_movements(facts, parts, counts, floor)
    start = min(first, min((cell.year for cell in ledger.budgets), default=first))
    metadata["transactions"] = rows
    packet = _packet(json.dumps(metadata, separators=(",", ":")).encode(), f"{start:04d}-01")
    del metadata["transactions"], metadata["transfers"]
    metadata.update(first=first, last=last, start=start, counts=counts)
    if year is not None:
        metadata["year"] = year
    payload = json.dumps(metadata, ensure_ascii=False, separators=(",", ":")).encode()
    frame = _view_frame(payload, packet, year)
    _store_frame(frame, key, year)
    return _response(frame, cursor, started, read, hit=False)


def _view_movements(
    facts: str,
    parts: dict[int, list[dict[str, int | str | None]]],
    counts: Counter[int],
    floor: int,
) -> tuple[list[dict[str, int | str | list[dict[str, int | str | None]] | None]], int, int]:
    first = last = floor
    rows: list[dict[str, int | str | list[dict[str, int | str | None]] | None]] = []
    for (
        tx_id,
        timestamp,
        amount,
        category_id,
        account,
        transfer,
        source,
        refund,
        part_uid,
    ) in json.loads(facts):
        if tx_id not in parts and category_id is not None:
            counts[category_id] += 1
        date = timestamp[:10]
        if not date[:4].isascii() or not date[:4].isdigit():
            raise HTTPException(422, "invalid_date")
        movement_year = int(date[:4])
        first = min(first, movement_year)
        last = max(last, movement_year)
        rows.append(
            {
                "id": tx_id,
                "date": date,
                "amount": amount,
                "accountId": account,
                "categoryId": category_id,
                "source": source,
                "transferId": transfer,
                "refundOfId": refund,
                "refundPartId": part_uid,
                "splits": parts.get(tx_id, []),
            }
        )

    return rows, first, last


def _store_frame(frame: bytes, key: tuple[int, int, int | None, bytes], year: int | None) -> None:

    if len(frame) <= _MAX_FRAME and (year is None or frame.startswith(b"MBV2")):
        with _VIEW_LOCK:
            if len(_VIEWS) >= _VIEW_LIMIT:
                _VIEWS.pop(next(iter(_VIEWS)))
            _VIEWS[key] = frame
