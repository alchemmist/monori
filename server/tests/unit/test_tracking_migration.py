# Copyright (c) 2026
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy.exc import IntegrityError

from monori.server.app.db import _alembic_config


def test_failed_account_copy_rolls_back_trigger_drops(tmp_path: Path) -> None:
    path = tmp_path / "broken.db"
    config = _alembic_config(path)
    command.upgrade(config, "0042")
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA ignore_check_constraints=ON")
        connection.execute("INSERT INTO accounts (name,type) VALUES ('Invalid','invalid')")
        triggers = connection.execute(
            "SELECT name,sql FROM sqlite_master WHERE type='trigger' ORDER BY name"
        ).fetchall()
    with pytest.raises(IntegrityError):
        command.upgrade(config, "0043")
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == ("0042",)
        assert (
            connection.execute(
                "SELECT name,sql FROM sqlite_master WHERE type='trigger' ORDER BY name"
            ).fetchall()
            == triggers
        )
        connection.execute("DELETE FROM accounts WHERE type='invalid'")
    command.upgrade(config, "0043")


def test_tracking_migration_preserves_accounts_transactions_and_triggers(tmp_path: Path) -> None:
    path = tmp_path / "tracking.db"
    config = _alembic_config(path)
    command.upgrade(config, "0042")
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO accounts (id,name,type,opening_balance)"
            " VALUES (42,'Vault','savings',10000)"
        )
        connection.execute(
            "INSERT INTO transactions (id,account_id,date,amount,hash)"
            " VALUES (42,42,'2026-01-01',100,'test')"
        )
        triggers = connection.execute(
            "SELECT name,sql FROM sqlite_master WHERE type='trigger' ORDER BY name"
        ).fetchall()
    command.upgrade(config, "head")
    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT name,type,opening_balance FROM accounts WHERE id=42"
        ).fetchone() == ("Vault", "savings", 10000)
        assert connection.execute(
            "SELECT account_id,amount FROM transactions WHERE id=42"
        ).fetchone() == (42, 100)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert (
            connection.execute(
                "SELECT name,sql FROM sqlite_master WHERE type='trigger' ORDER BY name"
            ).fetchall()
            == triggers
        )
        connection.execute("INSERT INTO accounts (id,name,type) VALUES (43,'Tracking','tracking')")
    with pytest.raises(RuntimeError, match="Remove tracking accounts"):
        command.downgrade(config, "0042")
    with sqlite3.connect(path) as connection:
        connection.execute("DELETE FROM accounts WHERE id=43")
    command.downgrade(config, "0042")
    with sqlite3.connect(path) as connection:
        assert (
            connection.execute(
                "SELECT name,sql FROM sqlite_master WHERE type='trigger' ORDER BY name"
            ).fetchall()
            == triggers
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("INSERT INTO accounts (name,type) VALUES ('Invalid','tracking')")
