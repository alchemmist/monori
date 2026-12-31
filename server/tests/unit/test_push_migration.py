# Copyright (c) 2026
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy.exc import IntegrityError

from monori.server.app.db import _alembic_config
from monori.server.tests.unit.test_migration import _revision


def test_push_schema_rollback(tmp_path: Path) -> None:
    path = tmp_path / "push.db"
    config = _alembic_config(path)
    command.upgrade(config, "0050")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TRIGGER fail_stamp BEFORE UPDATE ON alembic_version "
            "BEGIN SELECT RAISE(ABORT, 'stamp failed'); END"
        )
    with pytest.raises(IntegrityError, match="stamp failed"):
        command.downgrade(config, "0049")
    with closing(sqlite3.connect(path)) as db, db:
        assert _revision(db) == "0050"
        assert db.execute("SELECT registration FROM push_outbox").fetchall() == []
        assert db.execute("SELECT registration FROM push_devices").fetchall() == []
        db.execute("DROP TRIGGER fail_stamp")
    command.downgrade(config, "0049")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE push_devices (registration TEXT)")
    with pytest.raises(RuntimeError, match="Incompatible existing push schema"):
        command.upgrade(config, "0050")
