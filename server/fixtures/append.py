# Copyright (c) 2026
"""Append the financial story to an existing account without replacing personal settings."""

from contextlib import closing
from typing import Annotated

from fastapi import Depends, HTTPException

from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.db import begin_write
from monori.server.app.db_records import row_str
from monori.server.app.deps import conn
from monori.server.app.routers.fns_receipts import receipt_json
from monori.server.fixtures.postgres import _catalog, _goals, _ledger
from monori.server.fixtures.provenance import IMPORT_KEYS
from monori.server.fixtures.story import generate

_PREFIX = "Demo · "


def append(user: Annotated[AuthenticatedUser, Depends(current_user)]) -> dict[str, int]:
    """Lock before checking completion; never guess how to merge partial legacy imports."""
    story = generate()
    marker = f"monori-demo:v{story.version}:{story.fingerprint()}:complete"
    uid = user.id
    with closing(conn()) as db:
        begin_write(db)
        accounts = db.execute(
            "SELECT name,bank_ref FROM accounts WHERE user_id=?", (uid,)
        ).fetchall()
        refs = {row_str(row, "bank_ref") for row in accounts}
        if marker in refs:
            return {"imported": 0, "transfers": 0, "skipped": 0}
        if any(ref.startswith("monori-demo:") for ref in refs):
            raise HTTPException(409, "An older or partial demo import is present.")
        groups = {c.group for c in story.categories} | {"Savings"}
        existing = db.execute("SELECT name FROM category_groups WHERE user_id=?", (uid,)).fetchall()
        if {_PREFIX + name for name in groups} & {row_str(row, "name") for row in existing}:
            raise HTTPException(409, "A demo group name is already in use.")
        ids = _catalog(
            db, story, uid, prefix=_PREFIX, names={row_str(row, "name") for row in accounts}
        )
        _goals(db, story, uid, ids, prefix=_PREFIX)
        _ledger(db, story, uid, ids)
        # Never run automatic receipt matching across the user's original ledger.
        for index, receipt in enumerate(story.evidence.receipts):
            if db.execute(
                "SELECT 1 FROM fns_receipts WHERE user_id=? AND receipt_id=?", (uid, receipt.key)
            ).fetchone():
                raise HTTPException(409, "A demo receipt already exists.")
            db.execute(
                "INSERT INTO fns_receipts(user_id,receipt_id,metadata,transaction_id) "
                "VALUES (?,?,?,?)",
                (
                    uid,
                    receipt.key,
                    receipt_json.dump_json(receipt).decode(),
                    ids[IMPORT_KEYS[0]] if index == 0 else None,
                ),
            )
        for account in story.accounts:
            db.execute(
                "UPDATE accounts SET bank_ref=? WHERE user_id=? AND id=?",
                (marker, uid, ids[account.key]),
            )
        db.commit()
    transfers = sum(entry.incoming_from is not None for entry in story.entries)
    return {"imported": len(story.entries) - 2 * transfers, "transfers": transfers, "skipped": 0}
