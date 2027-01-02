# Copyright (c) 2026
"""Exercise the PostgreSQL-only graph without a server or credentials."""

import shutil
from pathlib import Path

import pytest
from alembic import command

from monori.server.postgres.graph import runner


def test_amount_plan_has_one_version_writer() -> None:
    sql = runner.plan("0049")
    assert sql == runner.plan("0049")
    assert sql.count("UPDATE alembic_version") == 1
    assert sql.count("ALTER TABLE") == 2
    assert "DO $$" not in sql
    assert "ADD COLUMN base_amount BIGINT;" in sql
    assert "ADD COLUMN actual_account_amount BIGINT;" in sql
    expanded = runner.plan()
    assert expanded.count("UPDATE alembic_version") == 4
    assert "CREATE TABLE public.financial_create_receipts" in expanded
    assert expanded.count("CREATE TABLE public.push_") == 2
    assert "CREATE INDEX idx_push_available" in expanded
    assert expanded.count("CREATE TABLE public.onboarding_progress") == 1
    assert "GRANT SELECT, INSERT, UPDATE ON public.onboarding_progress TO monori_app" in expanded
    assert "onboarding_progress" not in runner.plan("0051")
    assert expanded == runner.plan()
    with pytest.raises(RuntimeError, match="historical 0048"):
        command.upgrade(runner.configuration(), "0049", sql=True)


def test_unreviewed_heads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "graph"
    shutil.copytree(runner.ROOT, root)
    monkeypatch.setattr(runner, "ROOT", root)
    marker = tmp_path / "revision"
    marker.write_text("0053")
    with pytest.raises(ValueError, match="Unreviewed"):
        runner.plan()
    marker.write_text("0052")
    branch = root / "versions/0053_other.py"
    branch.write_text('revision = "0053"\ndown_revision = "0048"\n')
    with pytest.raises(ValueError, match="Unreviewed"):
        runner.plan()
    branch.write_text('revision = "0053"\ndown_revision = "0052"\n')
    marker.write_text("0053")
    with pytest.raises(ValueError, match="Unreviewed"):
        runner.plan()
    branch.unlink()
    (root / "versions/0052_onboarding.py").unlink()
    marker.write_text("0051")
    with pytest.raises(ValueError, match="Unreviewed"):
        runner.plan()
