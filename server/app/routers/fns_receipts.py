# Copyright (c) 2026
"""Import receipt metadata and link it without writing to the ledger."""

from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import TypeAdapter

from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.db import begin_write
from monori.server.app.db_records import row_int, row_optional_int, row_str
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.deps import conn
from monori.server.app.fns import Receipt

router = APIRouter(prefix="/api/fns-receipts", tags=["transactions"])
User = Annotated[AuthenticatedUser, Depends(current_user)]

receipt_json = TypeAdapter(Receipt)


@dataclass
class Entry:
    """An unlinked manual decision opts the receipt out of auto-matching."""

    receipt: Receipt
    linked: int | None = None
    manual: bool = False


def _entries(db: DatabaseConnection, uid: int) -> dict[str, Entry]:
    entries = {}
    for row in db.execute(
        "SELECT metadata, transaction_id, manual FROM fns_receipts WHERE user_id=?", (uid,)
    ).fetchall():
        receipt = receipt_json.validate_json(row_str(row, "metadata"))
        entries[receipt.key] = Entry(
            receipt=receipt,
            linked=row_optional_int(row, "transaction_id"),
            manual=bool(row_int(row, "manual")),
        )
    return entries


@dataclass
class Report:
    """Cumulative candidate counts for each date window."""

    new: int = 0
    matched: int = 0
    skipped: int = 0
    ambiguous: int = 0
    unmatched: int = 0
    windows: list[int] = field(default_factory=lambda: [0] * 4)
    conflicts: list[int] = field(default_factory=lambda: [0] * 4)
    cash_only: int = 0


def _day(issued: str) -> int:
    return date.fromisoformat(issued[:10]).toordinal()


def _windows(
    report: Report,
    candidates: dict[tuple[int, int], list[int]],
    counts: Counter[tuple[int, int]],
    day: int,
    amount: int,
) -> int:
    """Count both multiple transactions per receipt and competing receipts per transaction."""
    hits = 0
    for radius in range(4):
        days = range(day - radius, day + radius + 1)
        hits = sum(len(candidates.get((other, amount), [])) for other in days)
        if not hits:
            continue
        report.windows[radius] += 1
        candidate = next(other for other in days if (other, amount) in candidates)
        nearby = range(candidate - radius, candidate + radius + 1)
        if hits > 1 or sum(counts[other, amount] for other in nearby) > 1:
            report.conflicts[radius] += 1
    return hits


def _revision(db: DatabaseConnection, uid: int) -> int:
    row = db.execute("SELECT ledger_revision FROM users WHERE id=?", (uid,)).fetchone()
    if row is None:
        raise HTTPException(404, "Account not found.")
    return row_int(row, "ledger_revision")


def _save(
    db: DatabaseConnection,
    uid: int,
    revision: int,
    before: dict[str, tuple[int | None, bool]],
    entries: dict[str, Entry],
) -> None:
    """Prepare writes without holding the writer lock, then validate the snapshot."""
    writes = [
        (uid, key, receipt_json.dump_json(entry.receipt).decode(), entry.linked)
        for key, entry in entries.items()
        if before.get(key) != (entry.linked, entry.manual)
    ]
    if not writes:
        return
    begin_write(db)
    current = {
        row_str(r, "receipt_id"): (
            row_optional_int(r, "transaction_id"),
            bool(row_int(r, "manual")),
        )
        for r in db.execute(
            "SELECT receipt_id,transaction_id,manual FROM fns_receipts WHERE user_id=?", (uid,)
        ).fetchall()
    }
    if current != before or revision != _revision(db, uid):
        raise HTTPException(409, "Transactions or receipts changed. Sync again.")
    insert = "INSERT INTO fns_receipts(user_id,receipt_id,metadata,transaction_id) VALUES "
    update = " ON CONFLICT(user_id,receipt_id) DO UPDATE SET transaction_id=excluded.transaction_id"
    for start in range(0, len(writes), 200):
        batch = writes[start : start + 200]
        db.execute(
            insert + ",".join(["(?,?,?,?)"] * len(batch)) + update,
            tuple(value for row in batch for value in row),
        )


def _candidates(
    db: DatabaseConnection, uid: int, occupied: set[int]
) -> dict[tuple[int, int], list[int]]:
    candidates: dict[tuple[int, int], list[int]] = defaultdict(list)
    for row in db.execute(
        "SELECT t.id, t.date, t.amount FROM transactions t JOIN accounts a ON a.id=t.account_id "
        "WHERE a.user_id=? AND t.transfer_id IS NULL AND t.hidden=0 AND a.currency='RUB' "
        "AND t.currency IN ('', 'RUB')",
        (uid,),
    ).fetchall():
        tx = row_int(row, "id")
        if tx not in occupied:
            candidates[_day(row_str(row, "date")), row_int(row, "amount")].append(tx)
    return candidates


def match_receipts(
    db: DatabaseConnection, uid: int, incoming: list[Receipt], *, auto_link: bool
) -> Report:
    """Stage decisions in the caller's transaction, including late bank matches."""
    revision = _revision(db, uid)
    entries = _entries(db, uid)
    before = {key: (entry.linked, entry.manual) for key, entry in entries.items()}
    keys = {item.key for item in incoming}
    report = Report(new=len(keys - entries.keys()))
    _register(entries, incoming)
    candidates, counts = _index(db, uid, entries)
    for key in entries.keys() if auto_link else keys:
        _match_one(
            entries[key], report, (candidates, counts), fresh=key in keys, auto_link=auto_link
        )
    _save(db, uid, revision, before, entries)
    return report


def _owned(db: DatabaseConnection, uid: int, tx: int) -> tuple[str, bool]:
    row = db.execute(
        "SELECT CAST(t.uid AS TEXT) AS uid, a.currency AS account_currency, t.currency "
        "FROM transactions t JOIN accounts a ON a.id=t.account_id WHERE a.user_id=? AND t.id=?",
        (uid, tx),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Transaction not found.")
    eligible = row_str(row, "account_currency") == "RUB" and row_str(row, "currency") in ("", "RUB")
    return row_str(row, "uid"), eligible


@dataclass(kw_only=True)
class Choice(Entry):
    """Bind every decision to the ledger row seen when opening the dialog."""

    transaction_uid: str


@router.get("")
def outstanding_receipts(user: User, response: Response) -> list[Receipt]:
    """List saved receipts still open for review, regardless of the last sync period."""
    response.headers["Cache-Control"] = "no-store"
    with closing(conn()) as db:
        rows = db.execute(
            "SELECT metadata FROM fns_receipts "
            "WHERE user_id=? AND transaction_id IS NULL AND manual=0",
            (user.id,),
        ).fetchall()
    receipts = [receipt_json.validate_json(row_str(row, "metadata")) for row in rows]
    return sorted(receipts, key=lambda r: (r.issued, r.key), reverse=True)


@router.get("/{tx}")
def choices(user: User, tx: int, response: Response) -> list[Choice]:
    """Offer free receipts and the current link only."""
    response.headers["Cache-Control"] = "no-store"
    with closing(conn()) as db:
        identity, eligible = _owned(db, user.id, tx)
        return [
            Choice(entry.receipt, entry.linked, entry.manual, transaction_uid=identity)
            for entry in _entries(db, user.id).values()
            if entry.linked == tx or (eligible and entry.linked is None)
        ]


@dataclass
class Decision:
    """Compare against the previous decision before replacing a link."""

    previous: str | None
    key: str
    link: bool
    transaction_uid: str


@router.put("/{tx}")
def decide(user: User, tx: int, body: Decision) -> bool:
    """Replace a link atomically or exclude an unlinked receipt."""
    with closing(conn()) as db:
        begin_write(db)
        identity, eligible = _owned(db, user.id, tx)
        if not eligible and body.link:
            raise HTTPException(
                409, "Receipts can only be linked to RUB transactions on RUB accounts."
            )
        previous = _previous(db, user.id, tx, body, identity)
        if body.link and previous:
            db.execute(
                "UPDATE fns_receipts SET manual=1, transaction_id=NULL "
                "WHERE user_id=? AND receipt_id=?",
                (user.id, previous),
            )
        db.execute(
            "UPDATE fns_receipts SET manual=1, transaction_id=? WHERE user_id=? AND receipt_id=?",
            (tx if body.link else None, user.id, body.key),
        )
        db.commit()
    return True


def _register(entries: dict[str, Entry], incoming: list[Receipt]) -> None:

    for receipt in incoming:
        if entries.setdefault(receipt.key, Entry(receipt=receipt)).receipt != receipt:
            raise HTTPException(
                409,
                "An FNS receipt has different metadata. Sync was not saved. "
                "Check receipts from this sync period in My Receipts Online and try again.",
            )


def _index(
    db: DatabaseConnection, uid: int, entries: dict[str, Entry]
) -> tuple[dict[tuple[int, int], list[int]], Counter[tuple[int, int]]]:

    occupied = {e.linked for e in entries.values() if e.linked is not None}
    counts = Counter(
        (_day(e.receipt.issued), e.receipt.amount)
        for e in entries.values()
        if not e.manual and e.linked is None
    )
    candidates = _candidates(db, uid, occupied)

    return candidates, counts


def _match_one(
    entry: Entry,
    report: Report,
    index: tuple[dict[tuple[int, int], list[int]], Counter[tuple[int, int]]],
    *,
    fresh: bool,
    auto_link: bool,
) -> None:

    candidates, counts = index
    day, amount = _day(entry.receipt.issued), entry.receipt.amount
    if not amount:
        report.cash_only += int(fresh)
        return
    if entry.manual or entry.linked is not None:
        report.skipped += int(fresh)
        return
    exact = candidates.get((day, amount), [])
    hits = fresh and _windows(report, candidates, counts, day, amount)
    if len(exact) == counts[day, amount] == 1:
        if auto_link:
            entry.linked = exact[0]
        report.matched += 1
    elif hits:
        report.ambiguous += 1
    elif fresh:
        report.unmatched += 1


def _previous(
    db: DatabaseConnection, uid: int, tx: int, body: Decision, identity: str
) -> str | None:

    current = db.execute(
        "SELECT receipt_id FROM fns_receipts WHERE user_id=? AND transaction_id=?",
        (uid, tx),
    ).fetchone()
    previous = row_str(current, "receipt_id") if current else None
    target = db.execute(
        "SELECT transaction_id FROM fns_receipts WHERE user_id=? AND receipt_id=?",
        (uid, body.key),
    ).fetchone()
    if (
        identity != body.transaction_uid
        or previous != body.previous
        or target is None
        or row_optional_int(target, "transaction_id") not in (None, tx)
    ):
        raise HTTPException(409, "Receipt links changed. Reopen the dialog.")

    return previous
