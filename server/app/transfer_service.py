# Copyright (c) 2026
"""
The database side of transfers: merging two transactions into one entity,.

splitting them apart again, and running detection over a user's ledger.

Kept out of the router so the import and sync pipelines can merge freshly
ingested rows through exactly the same code path the UI uses.
"""

import json
import sqlite3
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from itertools import batched

from pydantic import ConfigDict
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.server.app.db import begin_write
from monori.server.app.db_records import (
    TransactionRecord,
    TransferRecord,
    TransferSplitRecord,
    db_int,
    db_optional_int,
    db_optional_str,
    db_str,
    row_int,
)
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.importer import tx_hash
from monori.server.app.money import validate_account_valuations
from monori.server.app.transfer_match import (
    AUTO_DAYS,
    SUGGEST_DAYS,
    TransferCandidate,
    TransferMatchRow,
    find_pairs,
    has_hint,
    split_confident,
)

PAIR_SIZE = 2
SQL_CHUNK = 500

LINKABLE_COLUMNS = (
    "SELECT t.id, t.date, t.amount, t.currency, t.description, t.account_id, t.transfer_id,"
    " a.off_budget, gt.transaction_sign"
    " FROM transactions t JOIN accounts a ON a.id = t.account_id"
    " LEFT JOIN categories cat ON cat.id=t.category_id"
    " LEFT JOIN category_groups g ON g.id=cat.group_id AND g.user_id=a.user_id"
    " LEFT JOIN category_group_types gt ON gt.id=g.type_id"
    " WHERE a.user_id=? AND t.transfer_id IS NULL"
    " AND t.source != 'adjustment'"
    " AND NOT EXISTS (SELECT 1 FROM splits WHERE transaction_id=t.id)"
    " AND NOT EXISTS (SELECT 1 FROM refund_links WHERE refund_tx_id=t.id OR original_tx_id=t.id)"
)


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class TransferResponse:
    """Represent TransferResponse."""

    id: str
    origin: str
    note: str
    out_tx_id: int
    in_tx_id: int
    created_at: str


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class MergedTransfer:
    """Represent MergedTransfer."""

    id: str
    amount: int
    days: int
    hint: bool
    mismatch: bool
    out_tx_id: int
    in_tx_id: int


def serialize_transfer(record: TransferRecord) -> TransferResponse:
    """Handle serialize transfer."""
    return TransferResponse(
        id=record.id,
        out_tx_id=record.out_tx_id,
        in_tx_id=record.in_tx_id,
        origin=record.origin,
        note=record.note,
        created_at=record.created_at,
    )


def list_transfers(c: DatabaseConnection, uid: int) -> list[TransferResponse]:
    """Handle list transfers."""
    return [
        serialize_transfer(TransferRecord.from_row(r))
        for r in c.execute(
            "SELECT id, out_tx_id, in_tx_id, origin, note, created_at FROM transfers"
            " WHERE user_id=? ORDER BY created_at DESC, id",
            (uid,),
        )
    ]


def owned_tx(c: DatabaseConnection, uid: int, tx_id: int) -> TransactionRecord | None:
    """Handle owned tx."""
    row = c.execute(
        "SELECT t.* FROM transactions t JOIN accounts a ON a.id = t.account_id"
        " WHERE t.id=? AND a.user_id=?",
        (tx_id, uid),
    ).fetchone()
    return TransactionRecord.from_row(row) if row is not None else None


class LinkError(Exception):
    """Why a pair cannot become a transfer. The router turns it into a 400."""


@dataclass(frozen=True, slots=True)
class LinkRequest:
    """Represent the two transaction legs and metadata for a transfer."""

    out_tx_id: int
    in_tx_id: int
    origin: str = "manual"
    note: str = ""
    original_accounts: tuple[int, int] | None = None
    account_names: tuple[str, str] | None = None
    from_account_id: int | None = None
    to_account_id: int | None = None
    category_id: int | None = None


def _budget_category(
    c: DatabaseConnection,
    uid: int,
    request: LinkRequest,
    targets: tuple[int, int],
    rows: tuple[TransactionRecord, TransactionRecord],
) -> tuple[int, int] | None:
    source, target = targets
    out_row, in_row = rows
    accounts = c.execute(
        "SELECT id, off_budget FROM accounts WHERE user_id=? AND id IN (?, ?)",
        (uid, source, target),
    ).fetchall()
    tracking = {row_int(row, "id") for row in accounts if row_int(row, "off_budget")}
    if (source in tracking) == (target in tracking):
        if request.category_id is not None:
            msg = "only transfers across the budget boundary need a category"
            raise LinkError(msg)
        return None
    budget_leg = in_row if source in tracking else out_row
    category = request.category_id if request.category_id is not None else budget_leg.category_id
    sign = 1 if source in tracking else -1
    if (
        category is None
        or not c.execute(
            "SELECT 1 FROM categories cat JOIN category_groups g ON g.id=cat.group_id"
            " JOIN category_group_types t ON t.id=g.type_id"
            " WHERE cat.id=? AND g.user_id=? AND t.transaction_sign=?",
            (category, uid, sign),
        ).fetchone()
    ):
        msg = "select a matching category on the budget side before linking this transfer"
        raise LinkError(msg)
    return budget_leg.id, category


def _validate_review(
    c: DatabaseConnection,
    uid: int,
    request: LinkRequest,
    current: tuple[int, int],
    targets: tuple[int, int],
) -> None:
    """Check both reviewed assignments under the write lock before moving either leg."""
    if request.original_accounts is None and request.account_names is None and current == targets:
        return
    if request.original_accounts != current or request.account_names is None:
        msg = "transaction accounts changed; review the pair again"
        raise LinkError(msg)
    for previous, account, name in zip(current, targets, request.account_names, strict=True):
        if not c.execute(
            "SELECT 1 FROM accounts WHERE id=? AND user_id=? AND name=? AND (archived=0 OR id=?)",
            (account, uid, name, previous),
        ).fetchone():
            msg = "unknown, renamed or archived account; review the pair again"
            raise LinkError(msg)


def _move_leg(c: DatabaseConnection, row: TransactionRecord, account: int) -> None:
    """Apply an explicit account correction in the link transaction."""
    if account == row.account_id:
        return
    c.execute(
        "UPDATE transactions SET account_id=?, hash=? WHERE id=?",
        (account, tx_hash(account, row.date, row.amount, row.description, row.currency), row.id),
    )


def link(
    c: DatabaseConnection,
    uid: int,
    request: LinkRequest,
) -> str:
    """
    Merge two existing transactions into a transfer. The rows are left in place.

    — only ``transfer_id`` is stamped and the categories are moved aside, so a.
    later split restores exactly what was there.
    """
    begin_write(c)
    out_row = owned_tx(c, uid, request.out_tx_id)
    in_row = owned_tx(c, uid, request.in_tx_id)
    if out_row is None or in_row is None:
        msg = "unknown transaction"
        raise LinkError(msg)
    if out_row.amount >= 0 or in_row.amount <= 0:
        msg = "a transfer needs one outflow and one inflow"
        raise LinkError(msg)
    source = out_row.account_id if request.from_account_id is None else request.from_account_id
    target = in_row.account_id if request.to_account_id is None else request.to_account_id
    if source == target:
        msg = "both legs are on the same account"
        raise LinkError(msg)
    if out_row.transfer_id or in_row.transfer_id:
        msg = "already part of a transfer"
        raise LinkError(msg)
    if c.execute(
        "SELECT 1 FROM splits WHERE transaction_id IN (?, ?) LIMIT 1",
        (request.out_tx_id, request.in_tx_id),
    ).fetchone():
        msg = "split transactions cannot be linked as a transfer"
        raise LinkError(msg)

    if (
        any(row.source == "adjustment" for row in (out_row, in_row))
        or c.execute(
            "SELECT 1 FROM refund_links WHERE refund_tx_id IN (?, ?) OR original_tx_id IN (?, ?)",
            (out_row.id, in_row.id, out_row.id, in_row.id),
        ).fetchone()
    ):
        msg = "adjustments and linked refunds cannot become transfers"
        raise LinkError(msg)
    _validate_review(c, uid, request, (out_row.account_id, in_row.account_id), (source, target))
    budget_category = _budget_category(c, uid, request, (source, target), (out_row, in_row))
    _move_leg(c, out_row, source)
    _move_leg(c, in_row, target)
    if (source, target) != (out_row.account_id, in_row.account_id):
        validate_account_valuations(c, [out_row.account_id, in_row.account_id, source, target])
    transfer_id = uuid.uuid4().hex

    try:
        c.execute(
            "INSERT INTO transfers"
            " (id, user_id, out_tx_id, in_tx_id, origin, out_category_id, in_category_id,"
            "  note, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                transfer_id,
                uid,
                request.out_tx_id,
                request.in_tx_id,
                request.origin,
                out_row.category_id,
                in_row.category_id,
                request.note,
                datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S"),
            ),
        )
    except sqlite3.IntegrityError as e:
        msg = "already part of a transfer"
        raise LinkError(msg) from e
    c.execute(
        "UPDATE transactions SET transfer_id=?, category_id=NULL WHERE id IN (?, ?)",
        (transfer_id, request.out_tx_id, request.in_tx_id),
    )
    if budget_category is not None:
        transaction, category = budget_category
        c.execute("UPDATE transactions SET category_id=? WHERE id=?", (category, transaction))
    c.execute(
        "DELETE FROM transfer_rejections WHERE out_tx_id=? AND in_tx_id=?",
        (request.out_tx_id, request.in_tx_id),
    )
    return transfer_id


def split(c: DatabaseConnection, uid: int, transfer_id: str) -> bool:
    """
    Undo a merge: both transactions stay, get their categories back and stop.

    pointing at the transfer. Returns False when the transfer is not the user's.
    """
    begin_write(c)
    raw_row = c.execute(
        "SELECT out_tx_id, in_tx_id, out_category_id, in_category_id FROM transfers"
        " WHERE id=? AND user_id=?",
        (transfer_id, uid),
    ).fetchone()
    if raw_row is None:
        return False
    row = TransferSplitRecord.from_row(raw_row)
    for category, tx_id, sign in (
        (row.out_category_id, row.out_tx_id, -1),
        (row.in_category_id, row.in_tx_id, 1),
    ):
        c.execute(
            "UPDATE transactions SET transfer_id=NULL, category_id=("
            " SELECT c.id FROM categories c JOIN category_groups g ON g.id=c.group_id"
            " JOIN category_group_types t ON t.id=g.type_id"
            " WHERE c.id=? AND g.user_id=? AND t.transaction_sign=?) WHERE id=? AND transfer_id=?",
            (category, uid, sign, tx_id, transfer_id),
        )
    c.execute("DELETE FROM transfers WHERE id=?", (transfer_id,))
    return True


def _detach_transfers(c: DatabaseConnection, uid: int, selection: str) -> bool:
    """Split each touched pair once, restoring the surviving leg before FK cascades."""
    begin_write(c)
    transfers = c.execute(
        "SELECT id FROM transfers WHERE user_id=? AND ("
        "out_tx_id IN (SELECT value FROM json_each(?)) OR "
        "in_tx_id IN (SELECT value FROM json_each(?)))",
        (uid, selection, selection),
    ).fetchall()
    for row in transfers:
        split(c, uid, db_str(row["id"], "id"))
    return bool(transfers)


def detach_leg(c: DatabaseConnection, uid: int, tx_id: int) -> bool:
    """Split the transfer containing this transaction, keeping both legs."""
    return _detach_transfers(c, uid, json.dumps([tx_id]))


def delete_transactions(c: DatabaseConnection, uid: int, ids: list[int]) -> int:
    """Detach and delete owned transactions under one lock, leaving commit to the caller."""
    deleted = 0
    for chunk in batched(ids, SQL_CHUNK):
        selection = json.dumps(chunk)
        _detach_transfers(c, uid, selection)
        deleted += c.execute(
            "DELETE FROM transactions WHERE id IN (SELECT value FROM json_each(?))"
            " AND account_id IN (SELECT id FROM accounts WHERE user_id=?)",
            (selection, uid),
        ).rowcount
    return deleted


def reject(c: DatabaseConnection, uid: int, out_tx_id: int, in_tx_id: int) -> None:
    """Remember that this pair is not a transfer, so detection stops proposing it."""
    if owned_tx(c, uid, out_tx_id) is None or owned_tx(c, uid, in_tx_id) is None:
        msg = "unknown transaction"
        raise LinkError(msg)
    c.execute(
        "INSERT OR IGNORE INTO transfer_rejections (out_tx_id, in_tx_id) VALUES (?, ?)",
        (out_tx_id, in_tx_id),
    )


def rejections(c: DatabaseConnection, uid: int) -> set[tuple[int, int]]:
    """Handle rejections."""
    return {
        (db_int(r["out_tx_id"], "out_tx_id"), db_int(r["in_tx_id"], "in_tx_id"))
        for r in c.execute(
            "SELECT r.out_tx_id, r.in_tx_id FROM transfer_rejections r"
            " JOIN transactions t ON t.id = r.out_tx_id"
            " JOIN accounts a ON a.id = t.account_id WHERE a.user_id=?",
            (uid,),
        )
    }


def _account_reviews(
    rows: list[TransferMatchRow],
    used: set[int],
    rejected: set[tuple[int, int]],
) -> list[TransferCandidate]:
    """Review only unique, explicitly hinted same-day pairs left over after normal matching."""
    groups: dict[tuple[int, str, str, int], list[TransferMatchRow]] = {}
    for row in rows:
        if row.id not in used and row.amount and has_hint(row.description):
            key = (row.account_id, row.date[:10], row.currency, abs(row.amount))
            groups.setdefault(key, []).append(row)
    reviews = []
    for group in groups.values():
        if len(group) != PAIR_SIZE:
            continue
        out, incoming = sorted(group, key=lambda row: row.amount)
        if out.amount < 0 < incoming.amount and (out.id, incoming.id) not in rejected:
            reviews.append(
                TransferCandidate(
                    out.id, incoming.id, incoming.amount, incoming.currency, 0, hint=True
                )
            )
    return reviews


def candidates(
    c: DatabaseConnection,
    uid: int,
    max_days: int = SUGGEST_DAYS,
    *,
    review: bool = False,
) -> list[TransferCandidate]:
    """Handle candidates."""
    records = list(c.execute(LINKABLE_COLUMNS, (uid,)))
    tracking = {db_int(r["id"], "id") for r in records if db_int(r["off_budget"], "off_budget")}
    signs = {
        db_int(r["id"], "id"): db_optional_int(r["transaction_sign"], "transaction_sign")
        for r in records
    }
    rows = [
        TransferMatchRow(
            id=db_int(row["id"], "id"),
            date=db_str(row["date"], "date"),
            amount=db_int(row["amount"], "amount"),
            description=db_str(row["description"], "description"),
            account_id=db_int(row["account_id"], "account_id"),
            transfer_id=db_optional_str(row["transfer_id"], "transfer_id"),
            currency=db_str(row["currency"], "currency"),
        )
        for row in records
    ]
    rejected = rejections(c, uid)
    pairs = find_pairs(rows, max_days, rejected)
    for index, pair in enumerate(pairs):
        outgoing, incoming = pair.out_tx_id, pair.in_tx_id
        if (outgoing in tracking) != (incoming in tracking):
            sign = signs[incoming] if outgoing in tracking else signs[outgoing]
            if sign != (1 if outgoing in tracking else -1):
                pairs[index] = replace(pair, requires_category=True)
    if not review:
        return pairs
    used = {leg for pair in pairs for leg in (pair.out_tx_id, pair.in_tx_id)}
    _, suggestions = split_confident(pairs)
    return suggestions + _account_reviews(rows, used, rejected)


def detect(
    c: DatabaseConnection,
    uid: int,
    auto_days: int = AUTO_DAYS,
    max_days: int = SUGGEST_DAYS,
) -> tuple[list[MergedTransfer], list[TransferCandidate]]:
    """
    Scan the ledger and merge what is unambiguous. Pairs that landed on the same.

    day (or one apart, since banks post the legs at different times) are merged.
    outright; anything looser is handed back as a suggestion for the user.

    Returns ``(merged, suggestions)`` where ``merged`` carries the new transfer
    ids so the caller can offer an undo.
    """
    auto, suggested = split_confident(candidates(c, uid, max_days), auto_days)
    merged: list[MergedTransfer] = []
    for pair in auto:
        try:
            transfer_id = link(
                c,
                uid,
                LinkRequest(pair.out_tx_id, pair.in_tx_id, origin="matched"),
            )
        except LinkError:
            continue
        merged.append(
            MergedTransfer(
                id=transfer_id,
                out_tx_id=pair.out_tx_id,
                in_tx_id=pair.in_tx_id,
                amount=pair.amount,
                days=pair.days,
                hint=pair.hint,
                mismatch=pair.mismatch,
            ),
        )
    return merged, suggested
