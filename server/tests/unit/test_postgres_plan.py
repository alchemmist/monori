# Copyright (c) 2026
"""Exercise the PostgreSQL-only graph without a server or credentials."""

import shutil
from pathlib import Path

import pytest
from alembic import command

from monori.server.postgres.graph import runner


def test_amount_plan_has_one_version_writer() -> None:
    sql = runner.plan()
    assert sql == runner.plan()
    assert sql.count("UPDATE alembic_version") == 1
    assert sql.count("ALTER TABLE") == 2
    assert "DO $$" not in sql
    assert "ADD COLUMN base_amount BIGINT;" in sql
    assert "ADD COLUMN actual_account_amount BIGINT;" in sql
    with pytest.raises(RuntimeError, match="historical 0048"):
        command.upgrade(runner.configuration(), "0049", sql=True)


def test_unreviewed_heads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "graph"
    shutil.copytree(runner.ROOT, root)
    monkeypatch.setattr(runner, "ROOT", root)
    marker = tmp_path / "revision"
    marker.write_text("0050")
    with pytest.raises(ValueError, match="Unreviewed"):
        runner.plan()
    marker.write_text("0049")
    branch = root / "versions/0050_other.py"
    branch.write_text('revision = "0050"\ndown_revision = "0048"\n')
    with pytest.raises(ValueError, match="Unreviewed"):
        runner.plan()
    branch.unlink()
    (root / "versions/0049_amounts.py").unlink()
    with pytest.raises(ValueError, match="Unreviewed"):
        runner.plan()
