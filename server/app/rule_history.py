# Copyright (c) 2026
"""One eligibility and snapshot contract for both history writers."""

import json
from collections.abc import Iterator

from fastapi import HTTPException
from pydantic import TypeAdapter

from monori.server.app.db import DatabaseConnection
from monori.server.app.db_records import row_int, row_optional_int, row_str
from monori.server.app.rules import Engine, Facts, Rules

HistoryRow = tuple[str, int, int | None, Facts]


def eligible_rows(c: DatabaseConnection, uid: int) -> Iterator[HistoryRow]:
    """Evaluate eligible rows without building a confirmation or a client ledger."""
    for r in c.execute(
        """
SELECT t.id,t.description,t.amount,t.date,t.bank_category,t.mcc,
    t.account_id,a.currency,t.source,t.comment,t.category_id,CAST(t.uid AS TEXT) AS uid
    FROM transactions t JOIN accounts a ON a.id=t.account_id
    WHERE a.user_id=? AND t.hidden=0 AND t.transfer_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM splits s WHERE s.transaction_id=t.id)
    AND NOT EXISTS (SELECT 1 FROM refund_links f WHERE f.refund_tx_id=t.id OR f.original_tx_id=t.id)
    ORDER BY t.id
""",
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
            row_str(r, "currency"),
        )
        yield row_str(r, "uid"), row_int(r, "id"), row_optional_int(r, "category_id"), facts


def history_seed(c: DatabaseConnection, uid: int, engine: Engine) -> bytes:
    """Bind both history workflows to identities and the revision at this point in the run."""
    row = c.execute("SELECT ledger_revision FROM users WHERE id=?", (uid,)).fetchone()
    if row is None:
        raise HTTPException(401, "Session expired")
    categories = [
        (row_int(r, "id"), row_str(r, "uid"))
        for r in c.execute(
            "SELECT c.id, CAST(c.uid AS TEXT) AS uid FROM categories c"
            " JOIN category_groups g ON g.id=c.group_id WHERE g.user_id=? ORDER BY c.id",
            (uid,),
        )
    ]
    # Rules are not part of ledger_revision. Include the draft itself, not just its base revision.
    state = (
        "history:v1",
        uid,
        row_int(row, "ledger_revision"),
        categories,
        sorted(engine.signs.items()),
        engine.keywords,
    )
    return json.dumps(state).encode() + TypeAdapter(Rules).dump_json(engine.document)


HISTORY_ROW = TypeAdapter(HistoryRow)
