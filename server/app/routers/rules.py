# Copyright (c) 2026
"""Private rule sets and explicitly confirmed history runs."""

import hashlib
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, TypeAdapter
from pydantic.dataclasses import dataclass as validated

from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.db import DatabaseConnection, begin_write
from monori.server.app.db_records import row_int, row_str
from monori.server.app.deps import conn
from monori.server.app.rules import CONFIG, Engine, Facts, Rules, load_engine

router = APIRouter(prefix="/api/rules", tags=["rules"])
User = Annotated[AuthenticatedUser, Depends(current_user)]


@validated(config=CONFIG)
class Prediction:
    """One visible, unsplit, non-transfer, non-refund transaction."""

    id: int
    category: int | None
    hits: list[str]
    pending: bool
    comment: str


@validated(config=CONFIG)
class Preview:
    """Bind confirmation to the exact predictions and rule revision."""

    rows: list[Prediction]
    token: str


@validated(config=CONFIG)
class Confirmation:
    """A token returned by the saved rules preview."""

    token: str = Field(min_length=64, max_length=64)


@validated(config=CONFIG)
class Event:
    """Record only IDs and change flags, never descriptions or comment contents."""

    count: int
    token: str = ""
    assignments: list[tuple[int, bool]] = Field(default_factory=list)


@validated(config=CONFIG)
class Activity:
    """Display one rule edit, history run or reversal."""

    id: int
    kind: str
    at: str
    count: int


def record(c: DatabaseConnection, uid: int, kind: str, event: Event) -> None:
    """Commit the audit entry with the operation it describes."""
    c.execute(
        "INSERT INTO activity_events(user_id,kind,created_at,detail) VALUES(?,?,?,?)",
        (uid, kind, datetime.now(UTC).isoformat(), TypeAdapter(Event).dump_json(event).decode()),
    )


EVENTS = """SELECT id,kind,created_at,detail FROM activity_events WHERE user_id=?
    AND kind IN ('rules.saved','rules.applied','rules.undone') ORDER BY id DESC"""


@router.get("/activity")
def activity(user: User) -> list[Activity]:
    """List the latest rule operations without exposing undo data."""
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
    """Read the authenticated user's rule set."""
    c = conn()
    try:
        return load_engine(c, user.id).document
    finally:
        c.close()


def check(engine: Engine, body: Rules) -> None:
    """Reject stale edits and inaccessible category targets."""
    if body.revision != engine.document.revision:
        raise HTTPException(409, "Rules changed. Reload and try again.")
    existing = {(r.id, r.category) for r in engine.document.rules}
    if any(
        r.category not in engine.signs and (r.id, r.category) not in existing for r in body.rules
    ):
        raise HTTPException(422, "Choose an active category for every rule.")


@router.put("")
def save_rules(body: Rules, user: User) -> Rules:
    """Commit edits and priority changes atomically."""
    c = conn()
    try:
        begin_write(c)
        check(load_engine(c, user.id), body)
        body.revision += 1
        c.execute(
            "INSERT INTO transaction_rules(user_id,revision,document) VALUES(?,?,?)"
            " ON CONFLICT(user_id) DO UPDATE SET revision=excluded.revision,"
            " document=excluded.document",
            (user.id, body.revision, TypeAdapter(Rules).dump_json(body).decode()),
        )
        record(c, user.id, "rules.saved", Event(count=len(body.rules)))
        c.commit()
        return body
    finally:
        c.close()


def predict(c: DatabaseConnection, uid: int, engine: Engine) -> Preview:
    """Never include protected ledger structures in a category update."""
    rows = []
    digest = hashlib.sha256(TypeAdapter(Rules).dump_json(engine.document))
    for r in c.execute(
        """SELECT t.id,t.description,t.amount,t.date,t.bank_category,t.mcc,
    t.account_id,t.source,t.comment,t.category_id,CAST(t.uid AS TEXT) AS uid
    FROM transactions t JOIN accounts a ON a.id=t.account_id
    WHERE a.user_id=? AND t.hidden=0 AND t.transfer_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM splits s WHERE s.transaction_id=t.id)
    AND NOT EXISTS (SELECT 1 FROM refund_links f WHERE f.refund_tx_id=t.id OR f.original_tx_id=t.id)
    ORDER BY t.id""",
        (uid,),
    ):
        facts = Facts(
            row_str(r, "description"),
            row_int(r, "amount"),
            row_str(r, "date"),
            row_str(r, "bank_category"),
            row_str(r, "mcc"),
            row_int(r, "account_id"),
            row_str(r, "source"),
            row_str(r, "comment"),
        )
        hits = engine.hits(facts)
        category = hits[0].category if hits else engine.fallback(facts)
        item = Prediction(
            id=row_int(r, "id"),
            category=category,
            hits=[x.id for x in hits],
            comment=next((x.comment for x in hits if x.comment), "") if not facts.comment else "",
            pending=category is not None and r["category_id"] is None,
        )
        rows.append(item)
        digest.update(repr((row_str(r, "uid"), r["category_id"], facts, item)).encode())
    return Preview(rows=rows, token=digest.hexdigest())


@router.post("/preview")
def preview(body: Rules, user: User) -> Preview:
    """Test a draft without persisting it."""
    c = conn()
    try:
        engine = load_engine(c, user.id)
        check(engine, body)
        engine.document = body
        return predict(c, user.id, engine)
    finally:
        c.close()


@router.post("/apply")
def apply_rules(body: Confirmation, user: User) -> dict[str, int]:
    """Re-evaluate inside the write lock and preserve assigned categories."""
    c = conn()
    try:
        begin_write(c)
        engine = load_engine(c, user.id)
        result = predict(c, user.id, engine)
        if result.token != body.token:
            raise HTTPException(409, "Ledger or rules changed. Preview again.")
        updates = [(x.category, x.comment, x.id) for x in result.rows if x.pending]
        if updates:
            c.executemany(
                "UPDATE transactions SET category_id=?,comment=CASE WHEN comment='' THEN ?"
                " ELSE comment END WHERE id=? AND category_id IS NULL",
                updates,
            )
            record(
                c,
                user.id,
                "rules.applied",
                Event(
                    count=len(updates),
                    token=predict(c, user.id, engine).token,
                    assignments=[(tid, bool(comment)) for _, comment, tid in updates],
                ),
            )
        c.commit()
        return {"updated": len(updates)}
    finally:
        c.close()


@router.post("/activity/{event_id}/undo")
def undo(event_id: int, user: User) -> dict[str, int]:
    """Undo the latest run only if its complete post-apply snapshot is still current."""
    c = conn()
    try:
        begin_write(c)
        last = c.execute(EVENTS + " LIMIT 1", (user.id,)).fetchone()
        if not last or row_int(last, "id") != event_id or row_str(last, "kind") != "rules.applied":
            raise HTTPException(409, "Only the latest run can be undone.")
        event = TypeAdapter(Event).validate_json(row_str(last, "detail"))
        if predict(c, user.id, load_engine(c, user.id)).token != event.token:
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
