# Copyright (c) 2026
"""Write synthetic evidence through the normal importer and receipt matcher."""

from monori.server.app.db_records import db_int
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.domain_types import TransactionSource
from monori.server.app.importer import tx_hash
from monori.server.app.ingest import commit_rows
from monori.server.app.routers.fns_receipts import match_receipts
from monori.server.fixtures.provenance import (
    IMPORT_ACCOUNT,
    IMPORT_CATEGORY,
    IMPORT_KEYS,
    Evidence,
    parse_sample,
)


def import_purchases(db: DatabaseConnection, source: Evidence, ids: dict[str, int]) -> None:
    """Use statement paste semantics, not workbook batches or connected bank sync."""
    account = ids[IMPORT_ACCOUNT]
    rows = parse_sample(source.text)
    for row in rows:
        row.category_id = ids[IMPORT_CATEGORY]
    result = commit_rows(db, account, rows, source=TransactionSource.IMPORT)
    if result != (len(rows), 0):
        msg = "Expected a fresh statement import"
        raise ValueError(msg)
    for key, row in zip(IMPORT_KEYS, rows, strict=True):
        digest = tx_hash(account, row.date, row.amount, row.description)
        matches = db.execute(
            "SELECT id FROM transactions WHERE import_account_id=? AND import_hash=? "
            "AND source='import'",
            (account, digest),
        ).fetchall()
        if len(matches) != 1:
            msg = f"Invalid import identity for {key}"
            raise ValueError(msg)
        ids[key] = db_int(matches[0][0])


def link_receipts(db: DatabaseConnection, uid: int, source: Evidence, ids: dict[str, int]) -> None:
    """Auto-match against the complete ledger and reject missing or extra links."""
    report = match_receipts(db, uid, list(source.receipts), auto_link=True)
    first = source.receipts[0]
    linked = db.execute(
        "SELECT receipt_id,transaction_id FROM fns_receipts WHERE user_id=? "
        "AND transaction_id IS NOT NULL",
        (uid,),
    ).fetchall()
    counts = report.new, report.matched, report.ambiguous, report.cash_only
    if counts != (4, 1, 2, 1) or [tuple(row) for row in linked] != [
        (first.key, ids[IMPORT_KEYS[0]])
    ]:
        msg = "Unexpected receipt matches in the household ledger"
        raise ValueError(msg)
