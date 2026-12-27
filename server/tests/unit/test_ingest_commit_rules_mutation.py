# Copyright (c) 2026
"""commit_rows must keep honoring the saved rules engine on sync."""

import json
import sqlite3
from pathlib import Path

import monori.server.app.db as dbmod
from monori.server.app.connectors.base import SyncRow
from monori.server.app.domain_types import TransactionSource
from monori.server.app.importer import ImportRow
from monori.server.app.ingest import commit_rows


def _db(tmp_path: Path) -> tuple[sqlite3.Connection, int, int, int]:
    c = dbmod.connect(str(tmp_path / "t.db"))
    c.execute(
        "INSERT INTO users (email, email_canonical, password_hash, created_at)"
        " VALUES ('u@e.co', 'u@e.co', 'h', 't')",
    )
    uid = c.execute("SELECT id FROM users").fetchone()[0]
    c.execute(
        "INSERT INTO accounts (user_id, name, type, currency, sort)"
        " VALUES (?, 'Card', 'card', 'RUB', 1)",
        (uid,),
    )
    acct = c.execute("SELECT id FROM accounts").fetchone()[0]
    c.execute(
        "INSERT INTO category_groups (user_id, name, sort, type_id)"
        " VALUES (?, 'Exp', 1, (SELECT id FROM category_group_types WHERE type='expense'))",
        (uid,),
    )
    group = c.execute("SELECT id FROM category_groups").fetchone()[0]
    c.execute(
        "INSERT INTO categories (group_id, name, keywords, sort) VALUES (?, 'Food', '', 1)",
        (group,),
    )
    cat = c.execute("SELECT id FROM categories").fetchone()[0]
    c.execute(
        "INSERT INTO transaction_rules (user_id, revision, document) VALUES (?, 1, ?)",
        (
            uid,
            json.dumps(
                {
                    "version": 1,
                    "revision": 1,
                    "rules": [
                        {
                            "id": "r1",
                            "name": "groceries",
                            "enabled": True,
                            "when": {
                                "mode": "all",
                                "nodes": [
                                    {"field": "description", "op": "contains", "value": "lenta"}
                                ],
                            },
                            "category": cat,
                        }
                    ],
                }
            ),
        ),
    )
    c.commit()
    return c, uid, acct, cat


def test_commit_rows_applies_saved_rules_to_sync(tmp_path: Path) -> None:
    c, _uid, acct, cat = _db(tmp_path)
    row = SyncRow("2026-01-01T00:00:00", -5000, "LENTA Market", "", "", "")
    inserted, skipped = commit_rows(c, acct, [row], source=TransactionSource.SYNC)
    c.commit()
    assert (inserted, skipped) == (1, 0)
    stored = c.execute("SELECT category_id, comment FROM transactions").fetchone()
    assert stored["category_id"] == cat


def test_import_commit_preserves_the_reviewed_category(tmp_path: Path) -> None:
    c, _uid, acct, _cat = _db(tmp_path)
    row = ImportRow("2026-01-01T00:00:00", -5000, "LENTA Market", "", "", "")
    assert commit_rows(c, acct, [row], source=TransactionSource.IMPORT) == (1, 0)
    assert c.execute("SELECT category_id FROM transactions").fetchone()[0] is None


def test_commit_rows_leaves_uncategorized_rows_without_comment(tmp_path: Path) -> None:
    c, _uid, acct, _cat = _db(tmp_path)
    row = SyncRow("2026-01-01T00:00:00", -5000, "Perekrestok", "", "", "")
    commit_rows(c, acct, [row], source=TransactionSource.SYNC)
    c.commit()
    stored = c.execute("SELECT category_id, comment FROM transactions").fetchone()
    assert stored["category_id"] is None
    assert stored["comment"] == ""


def test_import_rows_dedupe_against_the_account_history(tmp_path: Path) -> None:
    c, _uid, acct, _cat = _db(tmp_path)
    first = ImportRow("2026-01-01T00:00:00", -5000, "Cash payment", "", "", "")
    inserted, skipped = commit_rows(c, acct, [first], source=TransactionSource.IMPORT)
    c.commit()
    assert (inserted, skipped) == (1, 0)
    replay = ImportRow("2026-01-01T00:00:00", -5000, "Cash payment", "", "", "")
    assert commit_rows(c, acct, [replay], source=TransactionSource.IMPORT) == (0, 1)
    row = c.execute("SELECT COUNT(*) AS n, MAX(import_hash) AS h FROM transactions").fetchone()
    assert row["n"] == 1
    assert row["h"] is not None
