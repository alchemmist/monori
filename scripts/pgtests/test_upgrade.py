"""Run only with the disposable cluster fixture in scripts/pgtests/run.sh."""

import sqlite3
from contextlib import closing
from pathlib import Path

import psycopg
import pytest
from alembic import command

from monori.server.app.auth import user_by_id
from monori.server.app.db import _alembic_config
from monori.server.app.deps import conn, snapshot
from monori.server.app.routers.transactions import RefundBody, link_refund
from monori.server.app.workbook.export import build_workbook
from monori.server.tests.refund_history import add_part_link, seed_refund_history


@pytest.fixture(params=["0036", "0037"])
def pg_source(tmp_path, request):
    path = tmp_path / "history.sqlite"
    target = seed_refund_history(path)
    if request.param == "0037":
        command.upgrade(_alembic_config(path), "0037")
        add_part_link(path, target)
    return path


def test_refund_upgrade(pg_target, pg_source):
    migration = Path(__file__).resolve().parents[2] / "server/postgres/0037_refund_parts.sql"
    with closing(sqlite3.connect(pg_source)) as src:
        target = src.execute("SELECT uid FROM splits WHERE id=6").fetchone()[0]
        version = src.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    with psycopg.connect(pg_target) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (version,)
        if version == "0036":
            db.execute(migration.read_text())
            db.commit()
            link_refund(4, RefundBody(originalId=3, partUid=target), user_by_id(1))
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == ("0037",)
        assert db.execute(
            "SELECT refund_tx_id,original_tx_id,part_uid::text,t.category_id,t.amount"
            " FROM refund_links JOIN transactions t ON t.id=refund_tx_id ORDER BY refund_tx_id"
        ).fetchall() == [(2, 1, None, 1, 200), (4, 3, target, 2, 300)]
        with pytest.raises(psycopg.errors.ForeignKeyViolation), db.transaction():
            db.execute("DELETE FROM splits WHERE id=6")
            db.execute("SET CONSTRAINTS ALL IMMEDIATE")
        assert db.execute("SELECT uid::text FROM splits WHERE id=6").fetchone() == (target,)
    with closing(conn()) as db:
        ledger = snapshot(db, 1)
    rows = {row.id: row for row in ledger.transactions}
    assert rows[2].refund_part_id is None
    assert rows[4].refund_part_id == rows[3].splits[1].uid == target
    workbook = build_workbook(ledger)
    assert workbook["DashData"].cell(row=2, column=3).value == 8
    activity = {row[0].value: row[2].value for row in workbook["2026"].iter_rows()}
    assert activity["Food"] == 7
    assert activity["Books"] == 4
