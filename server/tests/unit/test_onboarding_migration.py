# Copyright (c) 2026
"""
Progress survives upgrades and cannot be silently discarded.
"""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command

from monori.server.app.db import _alembic_config, connect
from monori.server.tests.refund_history import seed_refund_history
from monori.server.tests.unit.test_migration import _revision


def test_0050_upgrade_and_downgrade(tmp_path: Path) -> None:
    path = tmp_path / "history.db"
    seed_refund_history(path)
    config = _alembic_config(path)
    command.upgrade(config, "0049")
    with closing(connect(path)) as db:
        assert _revision(db) == "0050"
        assert db.execute("SELECT * FROM onboarding_progress").fetchall() == []
        insert = "INSERT INTO onboarding_progress VALUES (1, ?, ?, ?, ?)"
        for invalid in ((0, 1, 0, 0), (1, 7, 1, 0), (1, 6, 0, 0), (1, 6, 1, 1), (1, 2.5, 0, 0)):
            with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
                db.execute(insert, invalid)
        db.execute(insert, (1, 2, 0, 1))
        db.commit()
    with pytest.raises(RuntimeError, match="before downgrading to 0049"):
        command.downgrade(config, "0049")
    with closing(sqlite3.connect(path)) as db, db:
        assert _revision(db) == "0050"
        assert db.execute("SELECT * FROM onboarding_progress").fetchall() == [(1, 1, 2, 0, 1)]
        db.execute("DELETE FROM onboarding_progress")
    command.downgrade(config, "0049")
    with closing(sqlite3.connect(path)) as db:
        assert _revision(db) == "0049"
        assert (
            db.execute("SELECT 1 FROM sqlite_schema WHERE name='onboarding_progress'").fetchone()
            is None
        )
