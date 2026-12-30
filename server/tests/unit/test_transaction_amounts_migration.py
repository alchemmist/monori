# Copyright (c) 2026
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy.exc import IntegrityError

from monori.server.app.db import PACKAGE_DIR, _alembic_config, connect, schema_sql
from monori.server.tests.refund_history import seed_refund_history
from monori.server.tests.unit.test_migration import _int_scalar, _revision

AMOUNTS = "SELECT base_amount,actual_account_amount FROM transactions WHERE id=?"


@pytest.mark.parametrize("upgrade", [False, True])
def test_0049_nullable_minor_units(tmp_path: Path, *, upgrade: bool) -> None:
    path = tmp_path / "ledger.db"
    if upgrade:
        seed_refund_history(path)
        command.upgrade(_alembic_config(path), "0048")
    with closing(connect(path)) as db:
        assert _revision(db) == "0049"
        db.execute("INSERT INTO accounts (id,name,currency) VALUES (11,'Checking USD','USD')")
        db.execute(
            "INSERT INTO transactions (id,date,amount,account_id,currency,hash)"
            " VALUES (12,'2026-01-03',-300000,11,'TRY','purchase-usd'),"
            " (13,'2026-01-05',300000,11,'TRY','refund-usd')"
        )
        db.execute("UPDATE transactions SET comment='edited' WHERE id=12")
        assert (
            _int_scalar(
                db,
                "SELECT count(*) FROM transactions"
                " WHERE base_amount IS NOT NULL OR actual_account_amount IS NOT NULL",
            )
            == 0
        )
        db.execute("UPDATE transactions SET actual_account_amount=-10000 WHERE id=12")
        db.execute("UPDATE transactions SET actual_account_amount=9700 WHERE id=13")
        rows = db.execute(
            "SELECT amount,currency,base_amount,actual_account_amount FROM transactions"
            " WHERE id IN (12,13) ORDER BY id"
        )
        assert [tuple(row) for row in rows] == [
            (-300000, "TRY", None, -10000),
            (300000, "TRY", None, 9700),
        ]
        write = "UPDATE transactions SET base_amount=?,actual_account_amount=? WHERE id=?"
        for tx_id, values in (
            (12, (-(2**63), -(2**63))),
            (13, (2**63 - 1, 2**63 - 1)),
            (12, (None, 0)),
            (12, (0, None)),
        ):
            db.execute(write, (*values, tx_id))
            row = db.execute(AMOUNTS, (tx_id,)).fetchone()
            assert row is not None
            assert tuple(row) == values
        for invalid in (
            (1.5, None),
            (str(2**63), None),
            (None, 1.5),
            (None, str(-(2**63) - 1)),
            (None, "x"),
        ):
            with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
                db.execute(write, (*invalid, 12))


def test_0049_preserves_ledger_across_upgrade_and_downgrade(tmp_path: Path) -> None:
    path = tmp_path / "history.db"
    seed_refund_history(path)
    config = _alembic_config(path)
    command.upgrade(config, "0048")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE transactions SET currency='EUR',hash='edited',card='1234' WHERE id=1")
        db.execute("UPDATE transactions SET currency='  ' WHERE id=2")
        db.execute("UPDATE users SET base_currency='USD'")
        db.execute("INSERT INTO exchange_rates VALUES ('2026-01-01','USD',90,1,'manual')")
        history = db.execute("SELECT * FROM transactions ORDER BY id").fetchall()
        users = db.execute("SELECT * FROM users").fetchall()
    command.upgrade(config, "0049")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT * FROM transactions ORDER BY id").fetchall() == [
            (*row, None, None) for row in history
        ]
        assert db.execute("SELECT * FROM users").fetchall() == users
    command.downgrade(config, "0048")
    with closing(sqlite3.connect(path)) as db:
        assert _revision(db) == "0048"
        assert db.execute("SELECT * FROM transactions ORDER BY id").fetchall() == history
        assert db.execute("SELECT * FROM users").fetchall() == users
        assert db.execute("SELECT * FROM exchange_rates").fetchall() == [
            ("2026-01-01", "USD", 90, 1, "manual")
        ]


@pytest.mark.parametrize(
    ("tx_id", "amounts"), [(1, (0, None)), (1, (None, -10000)), (2, (None, 9700)), (1, (None, 0))]
)
def test_0049_refuses_lossy_downgrade(
    tmp_path: Path, tx_id: int, amounts: tuple[int | None, int | None]
) -> None:
    path = tmp_path / "history.db"
    seed_refund_history(path)
    config = _alembic_config(path)
    command.upgrade(config, "0049")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "UPDATE transactions SET currency='EUR',base_amount=?,actual_account_amount=?"
            " WHERE id=?",
            (*amounts, tx_id),
        )
    with pytest.raises(RuntimeError, match="before downgrading to 0048"):
        command.downgrade(config, "0048")
    with closing(sqlite3.connect(path)) as db:
        assert _revision(db) == "0049"
        assert db.execute(AMOUNTS, (tx_id,)).fetchone() == amounts


def test_0049_failed_upgrade_leaves_no_partial_column(tmp_path: Path) -> None:
    path = tmp_path / "collision.db"
    config = _alembic_config(path)
    command.upgrade(config, "0048")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TRIGGER fail_stamp BEFORE UPDATE ON alembic_version "
            "BEGIN SELECT RAISE(ABORT, 'stamp failed'); END"
        )
    with pytest.raises(IntegrityError, match="stamp failed"):
        command.upgrade(config, "0049")
    with closing(sqlite3.connect(path)) as db:
        assert _revision(db) == "0048"
        columns = {row[1] for row in db.execute("PRAGMA table_info(transactions)")}
        assert columns.isdisjoint({"base_amount", "actual_account_amount"})


@pytest.mark.parametrize(
    "alteration",
    [
        "ALTER TABLE transactions DROP COLUMN base_amount",
        "ALTER TABLE transactions DROP COLUMN actual_account_amount",
        (
            "ALTER TABLE transactions DROP COLUMN actual_account_amount;"
            " ALTER TABLE transactions ADD COLUMN actual_account_amount INTEGER DEFAULT 0"
        ),
        "DROP TABLE exchange_rates; ALTER TABLE users DROP COLUMN base_currency",
    ],
)
def test_0049_rejects_incompatible_unstamped_schema(tmp_path: Path, alteration: str) -> None:
    path = tmp_path / "unstamped.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(schema_sql())
        db.executescript(alteration)
    with pytest.raises(RuntimeError, match="incompatible schema metadata"):
        connect(path)


def test_0049_rejects_stamped_columns_with_zero_defaults(tmp_path: Path) -> None:
    path = tmp_path / "defaults.db"
    config = _alembic_config(path)
    command.upgrade(config, "0048")
    with closing(sqlite3.connect(path)) as db:
        fragment = PACKAGE_DIR / "schema/transaction_amounts.sql"
        db.executescript(fragment.read_text().replace(");", ") DEFAULT 0;"))
        assert [row[4] for row in db.execute("PRAGMA table_info(transactions)")][-2:] == ["0", "0"]
    with pytest.raises(RuntimeError, match="incompatible transaction amount columns"):
        command.upgrade(config, "0049")
    with closing(sqlite3.connect(path)) as db:
        assert _revision(db) == "0048"


@pytest.mark.parametrize(
    ("check", "weakened"),
    [
        ("typeof(base_amount) = 'integer'", "base_amount IS NOT NULL"),
        ("typeof(actual_account_amount) = 'integer'", "actual_account_amount IS NOT NULL"),
    ],
)
def test_0049_rejects_weakened_checks_with_matching_metadata(
    tmp_path: Path, check: str, weakened: str
) -> None:
    path = tmp_path / "weakened.db"
    config = _alembic_config(path)
    command.upgrade(config, "0048")
    with closing(sqlite3.connect(path)) as db:
        fragment = PACKAGE_DIR / "schema/transaction_amounts.sql"
        db.executescript(fragment.read_text().replace(check, weakened))
        assert [row[1:] for row in db.execute("PRAGMA table_xinfo(transactions)")][-2:] == [
            ("base_amount", "INTEGER", 0, None, 0, 0),
            ("actual_account_amount", "INTEGER", 0, None, 0, 0),
        ]
    with pytest.raises(RuntimeError, match="incompatible transaction amount columns"):
        command.upgrade(config, "0049")
    with closing(sqlite3.connect(path)) as db:
        assert _revision(db) == "0048"


def test_0049_bootstrap_recovers_after_interruption_between_amounts(tmp_path: Path) -> None:
    path = tmp_path / "interrupted.db"
    prefix, boundary, _ = schema_sql().partition(
        "ALTER TABLE transactions ADD COLUMN actual_account_amount"
    )
    assert boundary
    with closing(sqlite3.connect(path)) as db:
        db.executescript(prefix)
        assert "base_amount" in {row[1] for row in db.execute("PRAGMA table_info(transactions)")}
    with closing(connect(path)) as db:
        assert _revision(db) == "0049"
        columns = {row[1] for row in db.execute("PRAGMA table_info(transactions)")}
        assert {"base_amount", "actual_account_amount"} <= columns
