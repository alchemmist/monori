# Copyright (c) 2026
import pathlib
import sqlite3
from contextlib import closing

import pytest
from alembic import command

from monori.server.app.db import SCHEMA_PATH, _alembic_config, connect
from monori.server.tests.exchange_rates import INVALID_QUOTES
from monori.server.tests.refund_history import seed_refund_history
from monori.server.tests.unit.test_migration import _int_scalar, _revision, _row, _str_scalar


@pytest.mark.parametrize(
    "alteration",
    [
        "DROP INDEX idx_users_email_canonical",
        "DROP TABLE exchange_rates",
        "ALTER TABLE users DROP COLUMN base_currency",
        "DROP INDEX idx_rates_code; CREATE INDEX idx_rates_code ON exchange_rates(day,code)",
        (
            "DROP TABLE exchange_rates; ALTER TABLE users DROP COLUMN base_currency;"
            " DROP INDEX idx_users_email_canonical"
        ),
    ],
)
def test_bootstrap_rejects_incompatible_unstamped_schema(
    tmp_path: pathlib.Path, alteration: str
) -> None:
    db_path = tmp_path / "missing-index.db"
    raw = sqlite3.connect(db_path)
    raw.executescript(SCHEMA_PATH.read_text())
    raw.executescript(alteration)
    raw.commit()
    raw.close()

    with pytest.raises(RuntimeError, match="incompatible schema metadata"):
        connect(db_path)


@pytest.mark.parametrize("upgrade", [False, True])
def test_0047_currency_storage(tmp_path: pathlib.Path, *, upgrade: bool) -> None:
    path = tmp_path / "currency.db"
    revision = None
    if upgrade:
        seed_refund_history(path)
        command.upgrade(_alembic_config(path), "0046")
        with closing(sqlite3.connect(path)) as old:
            old.executescript("""
                UPDATE accounts SET currency=' usd ', off_budget=1 WHERE id=10;
                UPDATE transactions SET currency='EUR',hash='edited' WHERE id=1;
            """)
            revision = _int_scalar(old, "SELECT ledger_revision FROM users")
    with closing(connect(path)) as db:
        if revision is not None:
            assert _str_scalar(db, "SELECT base_currency FROM users WHERE id=1") == "RUB"
            assert _int_scalar(db, "SELECT ledger_revision FROM users") == revision
            assert tuple(_row(db, "SELECT currency,off_budget FROM accounts WHERE id=10")) == (
                " usd ",
                1,
            )
            assert tuple(
                _row(db, "SELECT currency,amount,hash,import_hash FROM transactions WHERE id=1")
            ) == ("EUR", -500, "edited", "purchase")
        db.execute(
            "INSERT INTO users (email,email_canonical,password_hash,created_at)"
            " VALUES ('new@example.org','new@example.org','hash','2026-01-01')"
        )
        assert (
            _str_scalar(db, "SELECT base_currency FROM users WHERE email='new@example.org'")
            == "RUB"
        )
        assert _int_scalar(db, "SELECT count(*) FROM exchange_rates") == 0
        insert = "INSERT INTO exchange_rates (day,code,numerator,denominator) VALUES (?,?,?,?)"
        db.executemany(
            insert,
            [
                ("2024-02-29", "XYZ", 2**63 - 1, 2**63 - 1),
                ("2024-02-29", "EUR", 95, 1),
                ("2024-03-01", "EUR", 193, 2),
            ],
        )
        assert tuple(
            _row(db, "SELECT numerator,denominator,source FROM exchange_rates WHERE code='XYZ'")
        ) == (2**63 - 1, 2**63 - 1, "cbr")
        assert [r[2] for r in db.execute("PRAGMA index_info(idx_rates_code)")] == ["code", "day"]
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            db.execute("INSERT INTO exchange_rates VALUES ('2024-02-29','EUR',75,1,'manual')")
        for quote in (
            *INVALID_QUOTES,
            ("2026-01-01", "USD\0X", 1, 1),
            ("2026-01-01", b"USD", 1, 1),
            ("now", "USD", 1, 1),
            ("2026-01-01", "USD", 1.5, 1),
            ("2026-01-01", "USD", 1, "text"),
            ("2026-01-01", "USD", str(2**63), 1),
            ("2026-01-01", "USD", 1, str(2**63)),
        ):
            with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
                db.execute(insert, quote)


@pytest.mark.parametrize(
    "write",
    [
        "UPDATE users SET base_currency='EUR'",
        "INSERT INTO exchange_rates VALUES ('2026-01-01','USD',75,1,'manual')",
    ],
)
def test_0047_downgrade_protects_currency_data(tmp_path: pathlib.Path, write: str) -> None:
    path = tmp_path / "currency.db"
    seed_refund_history(path)
    config = _alembic_config(path)
    command.upgrade(config, "0047")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(write)
    with pytest.raises(RuntimeError, match="before downgrading to 0046"):
        command.downgrade(config, "0046")
    with closing(sqlite3.connect(path)) as db, db:
        assert _revision(db) == "0047"
        assert (
            _int_scalar(db, "SELECT count(*) FROM exchange_rates")
            + _int_scalar(db, "SELECT count(*) FROM users WHERE base_currency <> 'RUB'")
            == 1
        )
        db.execute("DELETE FROM exchange_rates")
        db.execute("UPDATE users SET base_currency='RUB'")
    command.downgrade(config, "0046")
    with closing(sqlite3.connect(path)) as db:
        assert _revision(db) == "0046"
        assert not db.execute("PRAGMA table_info(exchange_rates)").fetchall()
        assert "base_currency" not in {r[1] for r in db.execute("PRAGMA table_info(users)")}
