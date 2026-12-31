# Copyright (c) 2026
"""Exercise the PostgreSQL-only graph without a server or credentials."""

import hashlib
import shutil
from io import StringIO
from pathlib import Path

import pytest
from alembic import command

from monori.server.postgres.graph import runner


def test_amount_plan_has_one_version_writer() -> None:
    buffer = StringIO()
    command.upgrade(runner.configuration(buffer), "0048:0049", sql=True)
    sql = buffer.getvalue()
    assert hashlib.sha256(sql.encode()).hexdigest() == (
        "588546e86eaece574c4ab93caea759394656de737569a362ef21f5d33a90372f"
    )
    assert sql.count("UPDATE alembic_version") == 1
    assert sql.count("ALTER TABLE") == 2
    assert "DO $$" not in sql
    assert "ADD COLUMN base_amount BIGINT;" in sql
    assert "ADD COLUMN actual_account_amount BIGINT;" in sql
    with pytest.raises(RuntimeError, match="historical 0048"):
        command.upgrade(runner.configuration(), "0049", sql=True)


def test_onboarding_plan_has_one_writer_per_step() -> None:
    sql = runner.plan()
    assert sql == runner.plan()
    assert sql.count("UPDATE alembic_version") == 2
    assert sql.count("ALTER TABLE") == 2
    assert sql.count("CREATE TABLE public.onboarding_progress") == 1
    assert (
        sql.count("GRANT SELECT, INSERT, UPDATE ON public.onboarding_progress TO monori_app") == 1
    )
    assert "DO $$" not in sql
    assert "UPDATE alembic_version SET version_num='0049'" in sql
    assert "UPDATE alembic_version SET version_num='0050'" in sql
    remaining = runner.plan("0049")
    assert "ALTER TABLE" not in remaining
    assert remaining.count("UPDATE alembic_version") == 1
    assert (
        remaining.split("-- Running upgrade 0049 -> 0050")[1]
        == sql.split("-- Running upgrade 0049 -> 0050")[1]
    )


def test_unreviewed_heads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "graph"
    shutil.copytree(runner.ROOT, root)
    monkeypatch.setattr(runner, "ROOT", root)
    marker = tmp_path / "revision"
    marker.write_text("0049")
    with pytest.raises(ValueError, match="Unreviewed"):
        runner.plan()
    marker.write_text("0050")
    branch = root / "versions/0051_other.py"
    branch.write_text('revision = "0051"\ndown_revision = "0048"\n')
    with pytest.raises(ValueError, match="Unreviewed"):
        runner.plan()
    branch.write_text('revision = "0051"\ndown_revision = "0050"\n')
    marker.write_text("0051")
    with pytest.raises(ValueError, match="Unreviewed"):
        runner.plan()
    branch.unlink()
    marker.write_text("0049")
    (root / "versions/0050_onboarding.py").unlink()
    with pytest.raises(ValueError, match="Unreviewed"):
        runner.plan()
