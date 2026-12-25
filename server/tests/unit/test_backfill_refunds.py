# Copyright (c) 2026
"""Exercise the backfill against real historical assignments upgraded from 0032."""

import json
import os
import runpy
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command

from monori.server.app.backfill_refunds import Operation, Statement, migrate, plan
from monori.server.app.db import _alembic_config
from monori.server.app.importer import tx_hash


@pytest.fixture
def history(tmp_path: Path) -> Iterator[tuple[sqlite3.Connection, Statement]]:
    path = tmp_path / "ledger.db"
    cfg = _alembic_config(path)
    command.upgrade(cfg, "0032")
    statement = Statement(user_id=1, account_id=10, operations=[])
    with closing(sqlite3.connect(path)) as c:
        c.executescript("""
        INSERT INTO users (id,email,email_canonical,password_hash,created_at)
            VALUES (1,'a@b.c','a@b.c','hash','today');
        INSERT INTO accounts (id,user_id,name) VALUES (10,1,'Checking');
        INSERT INTO category_groups (id,user_id,name,sort,type_id) VALUES (1,1,'Out',1,2);
        INSERT INTO categories (id,group_id,name) VALUES (1,1,'Food'),(2,1,'Other');
        """)
        for i, amount in enumerate([-100, 40, 60, 10, -100], 1):
            date = f"2026-01-0{i}"
            key = tx_hash(10, date, amount, "Shop")
            c.execute(
                "INSERT INTO transactions (id,date,amount,description,account_id,category_id,hash)"
                " VALUES (?,?,?,'Shop',10,1,?)",
                (i, date, amount, key),
            )
            statement.operations.append(
                Operation(
                    bank_id=str(i), ledger_hash=key, original_bank_id="1" if i in (2, 3) else None
                )
            )
        c.commit()
    command.upgrade(cfg, "head")
    with closing(sqlite3.connect(path)) as c:
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        yield c, statement


def test_backfill_preview_and_replay(history: tuple[sqlite3.Connection, Statement]) -> None:
    c, statement = history
    before = c.execute("SELECT * FROM transactions").fetchall()
    assert migrate(c, statement) == 2
    assert c.total_changes == 0
    assert migrate(c, statement, apply=True) == 2
    assert migrate(c, statement, apply=True) == 0
    assert c.execute("SELECT * FROM transactions").fetchall() == before
    assert [
        tuple(row) for row in c.execute("SELECT * FROM refund_links ORDER BY refund_tx_id")
    ] == [(2, 1, None), (3, 1, None)]


def test_skip_ambiguous_and_missing_references(
    history: tuple[sqlite3.Connection, Statement],
) -> None:
    c, statement = history
    purchase, first, second, _, other = statement.operations
    statement.user_id = 2
    assert plan(c, statement) == []
    statement.user_id = 1
    statement.operations.append(purchase)
    assert plan(c, statement) == []
    statement.operations.pop()
    first.original_bank_id = None
    second.original_bank_id = other.bank_id
    assert plan(c, statement) == []
    second.original_bank_id = purchase.bank_id
    assert plan(c, statement) == [(3, 1)]
    c.execute("UPDATE transactions SET hash=? WHERE id=5", (purchase.ledger_hash,))
    assert plan(c, statement) == []


def test_partial_refunds_cannot_overbook(
    history: tuple[sqlite3.Connection, Statement], capsys: pytest.CaptureFixture[str]
) -> None:
    c, statement = history
    statement.operations[3].original_bank_id = "1"
    assert migrate(c, statement, apply=True) == 0
    assert capsys.readouterr().err.splitlines() == ["Skipped refund group 1: insufficient_capacity"]
    c.execute("INSERT INTO refund_links (refund_tx_id,original_tx_id) VALUES (4,1)")
    c.commit()
    assert migrate(c, statement, apply=True) == 0
    statement.operations[2].original_bank_id = None
    assert plan(c, statement) == [(2, 1)]


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE transactions SET category_id=2 WHERE id=1",
        "UPDATE transactions SET transfer_id='linked' WHERE id=1",
        "UPDATE transactions SET description='edited' WHERE id=1",
        "INSERT INTO splits(transaction_id,category_id,amount) VALUES (1,1,-100)",
    ],
)
def test_skip_ineligible_purchases(history: tuple[sqlite3.Connection, Statement], sql: str) -> None:
    c, statement = history
    c.execute(sql)
    assert plan(c, statement) == []


def test_backfill_is_atomic(history: tuple[sqlite3.Connection, Statement]) -> None:
    c, statement = history
    c.execute("""
        CREATE TRIGGER reject_second BEFORE INSERT ON refund_links
        WHEN NEW.refund_tx_id=3 BEGIN SELECT RAISE(ABORT, 'second link'); END
    """)
    with pytest.raises(sqlite3.IntegrityError, match="second link"):
        migrate(c, statement, apply=True)
    assert c.execute("SELECT 1 FROM refund_links").fetchone() is None


def test_backfill_reports_native_failure_without_writing(
    history: tuple[sqlite3.Connection, Statement],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    c, statement = history
    monkeypatch.setattr("monori_mfk.calculate", lambda _: '{"error":{"code":"invalid_amount"}}')
    assert migrate(c, statement, apply=True) == 0
    assert capsys.readouterr().err.splitlines() == ["Skipped refund group 1: invalid_amount"]
    assert c.total_changes == 0


def test_plan_is_empty_when_no_statement_row_is_a_refund(
    history: tuple[sqlite3.Connection, Statement],
) -> None:
    c, _ = history
    plain = Statement(
        user_id=1,
        account_id=10,
        operations=[
            Operation(bank_id="1", ledger_hash=tx_hash(10, "2026-01-01", -100, "Shop"))
        ],
    )
    assert plan(c, plain) == []


def _run_cli(monkeypatch: pytest.MonkeyPatch, argv: list[str]) -> None:
    monkeypatch.setattr(sys, "argv", ["backfill_refunds", *argv])
    runpy.run_module("monori.server.app.backfill_refunds", run_name="__main__", alter_sys=True)


def test_cli_previews_and_applies_against_a_real_database(
    history: tuple[sqlite3.Connection, Statement],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    c, _ = history
    del c
    db_path = tmp_path / "ledger.db"
    key = tx_hash(10, "2026-01-02", 40, "Shop")
    statement_file = tmp_path / "statement.json"
    statement_file.write_text(
        json.dumps(
            {
                "user_id": 1,
                "account_id": 10,
                "operations": [
                    {"bank_id": "2", "ledger_hash": key, "original_bank_id": "1"},
                    {
                        "bank_id": "1",
                        "ledger_hash": tx_hash(10, "2026-01-01", -100, "Shop"),
                    },
                ],
            }
        )
    )
    monkeypatch.delenv("MONORI_DATABASE_URL", raising=False)
    monkeypatch.setenv("MONORI_DB", str(db_path))
    _run_cli(monkeypatch, [str(statement_file)])
    assert "Would link: 1" in capsys.readouterr().out
    _run_cli(monkeypatch, [str(statement_file), "--apply"])
    assert "Linked: 1" in capsys.readouterr().out


def test_cli_rejects_a_malformed_statement_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    history: tuple[sqlite3.Connection, Statement],
) -> None:
    c, _ = history
    del c
    broken = tmp_path / "broken.json"
    broken.write_text(
        json.dumps({"user_id": 1, "account_id": 10, "operations": [{}]})
    )
    monkeypatch.delenv("MONORI_DATABASE_URL", raising=False)
    monkeypatch.setenv("MONORI_DB", str(tmp_path / "ledger.db"))
    with pytest.raises(SystemExit) as exit_info:
        _run_cli(monkeypatch, [str(broken)])
    assert exit_info.value.code == 2


def test_cli_requires_exactly_one_database_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    history: tuple[sqlite3.Connection, Statement],
) -> None:
    """Refuse to run when both database targets are set.

    The target-count check in ``main`` runs before any connection is opened,
    so ``MONORI_DATABASE_URL`` never points at a live host here; this is not
    a connectivity test.
    """
    c, _ = history
    del c
    statement_file = tmp_path / "statement.json"
    statement_file.write_text(
        json.dumps({"user_id": 1, "account_id": 10, "operations": []})
    )
    monkeypatch.setenv("MONORI_DB", str(tmp_path / "ledger.db"))
    monkeypatch.setenv("MONORI_DATABASE_URL", "postgresql://127.0.0.1:1/none")
    with pytest.raises(SystemExit) as exit_info:
        _run_cli(monkeypatch, [str(statement_file)])
    assert exit_info.value.code == 2


def test_cli_rejects_a_run_without_any_database_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    statement_file = tmp_path / "statement.json"
    statement_file.write_text(
        json.dumps({"user_id": 1, "account_id": 10, "operations": []})
    )
    monkeypatch.delenv("MONORI_DB", raising=False)
    monkeypatch.delenv("MONORI_DATABASE_URL", raising=False)
    with pytest.raises(SystemExit) as exit_info:
        _run_cli(monkeypatch, [str(statement_file)])
    assert exit_info.value.code == 2


@pytest.mark.skipif("MONORI_TEST_CLUSTER" not in os.environ, reason="Cluster-only CLI target")
def test_cli_reports_against_a_postgres_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from monori.server.app import backfill_refunds

    root = Path(os.environ["MONORI_TEST_CLUSTER"])
    statement = tmp_path / "statement.json"
    statement.write_text(
        json.dumps({"user_id": 1, "account_id": 10, "operations": []})
    )
    monkeypatch.setenv(
        "MONORI_DATABASE_URL", f"postgresql:///monori_test?host={root}&port=55442"
    )
    monkeypatch.delenv("MONORI_DB", raising=False)
    monkeypatch.setattr(sys, "argv", ["backfill_refunds", str(statement)])
    backfill_refunds.main()
    assert capsys.readouterr().out.splitlines() == ["Would link: 0"]
