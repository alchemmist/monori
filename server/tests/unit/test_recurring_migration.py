# Copyright (c) 2026
import pathlib
import sqlite3
from contextlib import closing

import pytest
from alembic import command

from monori.server.app.db import SCHEMA_PATH, _alembic_config, connect
from monori.server.tests.refund_history import seed_refund_history
from monori.server.tests.unit.test_migration import _int_scalar, _revision, _str_scalar


def test_adopt_unstamped_0047(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "unstamped.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(SCHEMA_PATH.read_text())
        db.execute("DROP TABLE recurring_occurrences")
        db.execute("DROP TABLE recurring_transactions")
        db.execute("ALTER TABLE users DROP COLUMN time_zone")
    connect(path).close()
    with closing(sqlite3.connect(path)) as db:
        assert _revision(db) == "0048"


def _seed_recurring_history(path: pathlib.Path) -> None:
    seed_refund_history(path)
    command.upgrade(_alembic_config(path), "0048")
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            PRAGMA foreign_keys=ON;
            INSERT INTO recurring_transactions
                (id,user_id,account_id,amount,frequency,start_date,next_date,created_at)
                VALUES (1,1,10,300,'daily','2026-02-01','2026-02-04','2026-02-01');
            INSERT INTO recurring_occurrences (recurring_id,due_date,transaction_id)
                VALUES (1,'2026-02-01',4),(1,'2026-02-02',NULL),(1,'2026-02-03',NULL);
        """)


def test_0048_allows_only_one_occurrence_per_payment(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "occurrences.db"
    _seed_recurring_history(path)
    with closing(sqlite3.connect(path)) as db:
        assert _str_scalar(db, "SELECT time_zone FROM users WHERE id=1") == "UTC"
        assert _int_scalar(db, "SELECT count(reminder_snapshot) FROM recurring_occurrences") == 0
        db.execute("PRAGMA foreign_keys=ON")
        with pytest.raises(sqlite3.IntegrityError, match=r"recurring_occurrences\.transaction_id"):
            db.execute(
                "UPDATE recurring_occurrences SET transaction_id=4 WHERE due_date='2026-02-02'"
            )
        db.execute("DELETE FROM transactions WHERE id=4")
        unlinked = "SELECT COUNT(*) FROM recurring_occurrences WHERE transaction_id IS NULL"
        assert _int_scalar(db, unlinked) == 3


def test_0048_protects_recurring_history_on_downgrade(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "recurring.db"
    cfg = _alembic_config(path)
    _seed_recurring_history(path)
    with pytest.raises(RuntimeError, match="Archive and remove recurring transactions"):
        command.downgrade(cfg, "0047")
    with closing(sqlite3.connect(path)) as db:
        assert _revision(db) == "0048"
        assert _int_scalar(db, "SELECT COUNT(*) FROM recurring_occurrences") == 3
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("DELETE FROM recurring_transactions")
        assert _int_scalar(db, "SELECT COUNT(*) FROM recurring_occurrences") == 0
        db.execute("UPDATE users SET time_zone='Europe/Paris'")
        db.commit()
    with pytest.raises(RuntimeError, match="reset time zones"):
        command.downgrade(cfg, "0047")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE users SET time_zone='UTC'")
    command.downgrade(cfg, "0047")
    with closing(sqlite3.connect(path)) as db:
        assert _revision(db) == "0047"
        assert not db.execute(
            "SELECT 1 FROM sqlite_schema WHERE name GLOB 'recurring_*'"
        ).fetchone()
        assert _int_scalar(db, "SELECT amount FROM transactions WHERE id=4") == 300
