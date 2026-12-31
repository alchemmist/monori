# Copyright (c) 2026
"""Persist reviewed statement rows in the caller's write transaction."""

from datetime import UTC, datetime

from monori.server.app.db_records import db_int
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.domain_types import TransactionSource
from monori.server.app.importer import ImportRow
from monori.server.app.ingest import commit_rows


def commit_statement(c: DatabaseConnection, grouped: dict[int, list[ImportRow]]) -> tuple[int, int]:
    """Keep one batch per destination with new rows, counting all skips in the response."""
    created_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")
    inserted = skipped = 0
    for account_id, rows in grouped.items():
        cur = c.execute(
            "INSERT INTO import_batches (account_id, source, created_at) VALUES (?, 'import', ?)",
            (account_id, created_at),
        )
        batch_id = db_int(cur.lastrowid, "inserted import batch row id")
        added, ignored = commit_rows(
            c, account_id, rows, source=TransactionSource.IMPORT, batch_id=batch_id
        )
        if added:
            c.execute(
                "UPDATE import_batches SET inserted=?, skipped=? WHERE id=?",
                (added, ignored, batch_id),
            )
        else:
            c.execute("DELETE FROM import_batches WHERE id=?", (batch_id,))
        inserted += added
        skipped += ignored
    return inserted, skipped
