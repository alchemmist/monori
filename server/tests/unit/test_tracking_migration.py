# Copyright (c) 2026
import sqlite3
from pathlib import Path

import pytest
from alembic import command

from monori.server.app.db import _alembic_config


def test_budget_flag_preserves_existing_accounts_and_types(tmp_path: Path) -> None:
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
    command.upgrade(config, "0044")
    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT name,type,opening_balance,off_budget FROM accounts WHERE id=42"
        ).fetchone() == ("Vault", "savings", 10000, 0)
        assert connection.execute(
            "SELECT account_id,amount FROM transactions WHERE id=42"
        ).fetchone() == (42, 100)
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE accounts SET off_budget=2 WHERE id=42")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE accounts SET type='tracking' WHERE id=42")
        connection.execute(
            "INSERT INTO accounts (id,name,type,off_budget) VALUES (43,'Reserve','cash',1)"
        )
    with pytest.raises(RuntimeError, match="Remove tracking accounts"):
        command.downgrade(config, "0042")
    with sqlite3.connect(path) as connection:
        connection.execute("DELETE FROM accounts WHERE id=43")
    command.downgrade(config, "0042")
    with sqlite3.connect(path) as connection:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert "off_budget" not in {
            row[1] for row in connection.execute("PRAGMA table_info(accounts)")
        }
