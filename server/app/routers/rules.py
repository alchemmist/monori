# Copyright (c) 2026
"""
Private rule sets and explicitly confirmed history runs.
"""

import hashlib
from collections import Counter
from dataclasses import field
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, TypeAdapter, ValidationError
from pydantic.dataclasses import dataclass as validated

from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.db import DatabaseConnection, begin_write
from monori.server.app.db_records import db_int, row_int, row_str
from monori.server.app.deps import LedgerCatalog, begin_ledger_read, conn, ledger_catalog
from monori.server.app.rule_history import HISTORY_ROW, eligible_rows, history_seed
from monori.server.app.rules import (
    CONFIG,
    Condition,
    Engine,
    Group,
    Rule,
    Rules,
    load_engine,
)

router = APIRouter(prefix="/api/rules", tags=["rules"])
User = Annotated[AuthenticatedUser, Depends(current_user)]


@validated(config=CONFIG)
class PreviewTransaction:
    """Display fields for a prediction, independent of the client ledger."""

    description: str
    date: str
    amount: int
    currency: str
    account_id: int | None
    category_id: int | None


@validated(config=CONFIG)
class Prediction:
    """
    One visible, unsplit, non-transfer, non-refund transaction.
    """

    id: int
    category: int | None
    hits: list[str]
    pending: bool
    comment: str
    tx: PreviewTransaction = field(repr=False)


@validated(config=CONFIG)
class Preview:
    """
    Bind confirmation to the exact predictions and rule revision.
    """

    rows: list[Prediction]
    token: str


@validated(config=CONFIG)
class Confirmation:
    """
    A token returned by the saved rules preview.
    """

    token: str = Field(min_length=64, max_length=64)
    ids: list[int] | None = None


@validated(config=CONFIG)
class Event:
    """
    Record only IDs and change flags, never descriptions or comment contents.
    """

    count: int
    token: str = ""
    assignments: list[tuple[int, bool]] = Field(default_factory=list)


@validated(config=CONFIG)
class Activity:
    """
    Display one rule edit, history run or reversal.
    """

    id: int
    kind: str
    at: str
    count: int


def record(c: DatabaseConnection, uid: int, kind: str, event: Event) -> int:
    """
    Commit the audit entry with the operation it describes.
    """
    cursor = c.execute(
        "INSERT INTO activity_events(user_id,kind,created_at,detail) VALUES(?,?,?,?)",
        (uid, kind, datetime.now(UTC).isoformat(), TypeAdapter(Event).dump_json(event).decode()),
    )
    return db_int(cursor.lastrowid, "event_id")


EVENTS = """
SELECT id,kind,created_at,detail FROM activity_events WHERE user_id=?
    AND kind IN ('rules.saved','rules.applied','rules.undone') ORDER BY id DESC
"""


@router.get("/activity")
def activity(user: User) -> list[Activity]:
    """
    List the latest rule operations without exposing undo data.
    """
    c = conn()
    try:
        return [
            Activity(
                row_int(r, "id"),
                row_str(r, "kind"),
                row_str(r, "created_at"),
                TypeAdapter(Event).validate_json(row_str(r, "detail")).count,
            )
            for r in c.execute(EVENTS + " LIMIT 50", (user.id,))
        ]
    finally:
        c.close()


@router.get("")
def read_rules(user: User) -> Rules:
    """
    Read the authenticated user's rule set.
    """
    c = conn()
    try:
        begin_ledger_read(c, user.id)
        return load_engine(c, user.id).document
    finally:
        c.close()


def check(engine: Engine, body: Rules) -> None:
    """
    Reject stale edits and inaccessible category targets.
    """
    if body.revision != engine.document.revision:
        raise HTTPException(409, "Rules changed. Reload and try again.")
    _check_accounts(engine, body)
    if any(
        term.op == "year" and term.value == "0000"
        for rule in body.rules
        for term in rule.when.conditions()
    ):
        raise HTTPException(422, "Choose a calendar year from 0001 to 9999.")
    existing = {(r.id, r.category) for r in engine.document.rules}
    if any(
        r.category not in engine.signs and (r.id, r.category) not in existing for r in body.rules
    ):
        raise HTTPException(422, "Choose an active category for every rule.")


def store(c: DatabaseConnection, uid: int, body: Rules) -> None:
    """
    Store a validated document and advance its revision inside the caller's lock.
    """
    body.revision += 1
    c.execute(
        "INSERT INTO transaction_rules(user_id,revision,document) VALUES(?,?,?)"
        " ON CONFLICT(user_id) DO UPDATE SET revision=excluded.revision,"
        " document=excluded.document",
        (uid, body.revision, TypeAdapter(Rules).dump_json(body).decode()),
    )
    record(c, uid, "rules.saved", Event(count=len(body.rules)))


@validated(config=CONFIG)
class Conversion:
    """
    The complete ordered keyword snapshot the caller agreed to move.
    """

    revision: int
    entries: list[tuple[int, list[str]]] = Field(min_length=1, max_length=200)


@router.post("/convert")
def convert(body: Conversion, user: User) -> Rules:
    """
    Move legacy keywords atomically, retaining order and sign compatibility.
    """
    c = conn()
    try:
        begin_write(c)
        engine = load_engine(c, user.id)
        if body.revision != engine.document.revision or body.entries != engine.keywords:
            raise HTTPException(409, "Keywords or rules changed. Reload before converting.")
        names = {
            row_int(r, "id"): row_str(r, "name")
            for r in c.execute(
                "SELECT c.id,c.name FROM categories c JOIN category_groups g ON g.id=c.group_id"
                " WHERE g.user_id=?",
                (user.id,),
            )
        }
        rules = engine.document.rules.copy()
        for cid, words in engine.keywords:
            conditions: list[Condition | Group] = [
                Condition(field="description", op="contains", value=w) for w in dict.fromkeys(words)
            ]
            width = 32
            if len(conditions) > width:
                conditions = [
                    Group(mode="any", nodes=conditions[i : i + width])
                    for i in range(0, len(conditions), width)
                ]
            rules.append(
                Rule(
                    id=str(uuid4()),
                    name=names[cid][:100],
                    category=cid,
                    enabled=True,
                    when=Group(mode="any", nodes=conditions),
                )
            )
        document = Rules(revision=body.revision, rules=rules)
        store(c, user.id, document)
        c.executemany(
            "UPDATE categories SET keywords='' WHERE id=?", [(cid,) for cid, _ in engine.keywords]
        )
        c.commit()
    except ValidationError as exc:
        raise HTTPException(422, "Keywords exceed rule limits. No changes were made.") from exc
    else:
        return document
    finally:
        c.close()


@router.put("")
def save_rules(body: Rules, user: User) -> Rules:
    """
    Commit edits and priority changes atomically.
    """
    c = conn()
    try:
        begin_write(c)
        engine = load_engine(c, user.id)
        check(engine, body)
        if body != engine.document:
            store(c, user.id, body)
        c.commit()
        return body
    finally:
        c.close()


@validated(config=CONFIG)
class Summary:
    """Small counters for the list, without transaction details."""

    total: int
    covered: int
    pending: int
    conflicts: int
    conflicting: list[str]
    counts: dict[str, int]
    suggestions: int


@router.get("/context")
def rules_context(user: User) -> LedgerCatalog:
    """Load only the editor choices on direct entry to Rules."""
    c = conn()
    try:
        begin_ledger_read(c, user.id)
        return ledger_catalog(c.cursor(), user.id)
    finally:
        c.close()


@router.get("/summary")
def summary(user: User) -> Summary:
    """Count matches for saved rules without generating a run token."""
    max_name = 100
    c = conn()
    try:
        begin_ledger_read(c, user.id)
        engine = load_engine(c, user.id)
        counts: Counter[str] = Counter()
        gaps: Counter[str] = Counter()
        conflicting: set[str] = set()
        total = covered = pending = conflicts = 0
        for _, _, assigned, facts in eligible_rows(c, user.id):
            hits = engine.hits(facts)
            category, _ = engine.action(facts, hits)
            total += 1
            counts.update(hit.id for hit in hits)
            if category is not None:
                covered += 1
                pending += int(assigned is None)
            else:
                name = facts.description.strip().lower()
                if 0 < len(name) <= max_name:
                    gaps[name] += 1
            if len({hit.category for hit in hits}) > 1:
                conflicts += 1
                conflicting.update(hit.id for hit in hits)
        return Summary(
            total=total,
            covered=covered,
            pending=pending,
            conflicts=conflicts,
            conflicting=sorted(conflicting),
            counts=dict(counts),
            suggestions=sum(n > 1 for n in gaps.values()),
        )
    finally:
        c.close()


def predict(
    c: DatabaseConnection,
    uid: int,
    engine: Engine,
    *,
    scope: Literal["all", "pending", "token"] = "all",
) -> Preview:
    """Bind confirmation to the eligible ledger and the stored rules."""
    rows = []
    digest = hashlib.sha256(history_seed(c, uid, engine))
    for row in eligible_rows(c, uid):
        digest.update(HISTORY_ROW.dump_json(row))
        _, tid, assigned, facts = row
        if scope == "token" or (scope == "pending" and assigned is not None):
            continue
        hits = engine.hits(facts)
        category, comment = engine.action(facts, hits)
        if scope == "pending" and category is None:
            continue
        item = Prediction(
            id=tid,
            category=category,
            hits=[x.id for x in hits],
            tx=PreviewTransaction(
                description=facts.description,
                date=facts.date,
                amount=facts.amount,
                currency=facts.currency,
                account_id=facts.account,
                category_id=assigned,
            ),
            comment=comment,
            pending=category is not None and assigned is None,
        )
        rows.append(item)
    return Preview(rows=rows, token=digest.hexdigest())


@router.post("/preview")
def preview(body: Rules, user: User, *, pending: bool = False) -> Preview:
    """
    Test a draft without persisting it.
    """
    c = conn()
    try:
        begin_ledger_read(c, user.id)
        engine = load_engine(c, user.id)
        check(engine, body)
        engine.document = body
        return predict(c, user.id, engine, scope="pending" if pending else "all")
    finally:
        c.close()


@router.post("/apply")
def apply_rules(body: Confirmation, user: User) -> dict[str, int]:
    """
    Re-evaluate inside the write lock and preserve assigned categories.
    """
    return {"updated": apply_with_receipt(body, user)["updated"]}


def _selected_updates(body: Confirmation, result: Preview) -> list[tuple[int | None, str, int]]:
    selected = None
    if body.ids is not None:
        selected = set(body.ids)
        if len(selected) != len(body.ids):
            raise HTTPException(422, "Duplicate transaction IDs.")
    updates = _pending_updates(result, selected)
    if selected is not None and selected != {tid for _, _, tid in updates}:
        raise HTTPException(409, "Selection includes unavailable transactions.")
    return updates


def apply_with_receipt(body: Confirmation, user: User) -> dict[str, int]:
    """
    Return the inserted event ID from the same transaction, never a later activity read.
    """
    c = conn()
    try:
        begin_write(c)
        engine = load_engine(c, user.id)
        result = predict(c, user.id, engine, scope="pending")
        if result.token != body.token:
            raise HTTPException(409, "Ledger or rules changed. Preview again.")
        updates = _selected_updates(body, result)
        receipt = {"updated": len(updates)}
        if updates:
            c.executemany(
                "UPDATE transactions SET category_id=?,comment=CASE WHEN comment='' THEN ?"
                " ELSE comment END WHERE id=? AND category_id IS NULL",
                updates,
            )
            receipt["event_id"] = record(
                c,
                user.id,
                "rules.applied",
                Event(
                    count=len(updates),
                    token=predict(c, user.id, engine, scope="token").token,
                    assignments=[(tid, bool(comment)) for _, comment, tid in updates],
                ),
            )
        c.commit()
        return receipt
    finally:
        c.close()


@router.post("/activity/{event_id}/undo")
def undo(event_id: int, user: User) -> dict[str, int]:
    """
    Undo the latest run only if its complete post-apply snapshot is still current.
    """
    c = conn()
    try:
        begin_write(c)
        last = c.execute(EVENTS + " LIMIT 1", (user.id,)).fetchone()
        if not last or row_int(last, "id") != event_id or row_str(last, "kind") != "rules.applied":
            raise HTTPException(409, "Only the latest run can be undone.")
        event = TypeAdapter(Event).validate_json(row_str(last, "detail"))
        if predict(c, user.id, load_engine(c, user.id), scope="token").token != event.token:
            raise HTTPException(409, "The ledger changed after this run. Nothing was undone.")
        c.executemany(
            "UPDATE transactions SET category_id=NULL,comment=CASE WHEN ?=1 THEN ''"
            " ELSE comment END WHERE id=? AND account_id IN"
            " (SELECT id FROM accounts WHERE user_id=?)",
            [(int(clear), tid, user.id) for tid, clear in event.assignments],
        )
        record(c, user.id, "rules.undone", Event(count=event.count))
        c.commit()
        return {"updated": event.count}
    finally:
        c.close()


def _check_accounts(engine: Engine, body: Rules) -> None:

    if not body.account_ids() <= engine.accounts and any(
        rule not in engine.document.rules
        and any(
            term.field == "account" and int(term.value) not in engine.accounts
            for term in rule.when.conditions()
        )
        for rule in body.rules
    ):
        raise HTTPException(422, "Choose an existing account for every account condition.")


def _pending_updates(
    result: Preview, selected: set[int] | None
) -> list[tuple[int | None, str, int]]:

    return [
        (x.category, x.comment, x.id)
        for x in result.rows
        if x.pending and (selected is None or x.id in selected)
    ]
