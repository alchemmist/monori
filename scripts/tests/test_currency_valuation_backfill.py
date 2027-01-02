# Copyright (c) 2026
"""Exercise offline reporting-amount rehearsals on disposable SQLite and PostgreSQL clones."""

import json
import os
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import psycopg
import pytest
from alembic import command

from monori.server.app import db
from monori.server.app.account_currencies import to_base
from monori.server.app.db import _alembic_config
from monori.server.app.db_records import db_int, db_optional_int
from monori.server.app.db_types import DatabaseConnection, DatabaseRow
from monori.server.app.pg_runtime import Connection as PostgresConnection
from monori.server.app.rates import stored_rate
from scripts import currency_valuation_backfill as backfill
from scripts import currency_valuation_preflight as preflight

APPLY = "--apply-to-fenced-clone"
INSERT = """
    INSERT INTO transactions (id, date, amount, account_id, currency, base_amount,
        actual_account_amount, description, hash, import_account_id, import_hash, hidden)
    VALUES (?, ?, ?, ?, ?, ?, ?, 'private-description', 'current', 2, 'original', 1)
"""


@pytest.fixture(autouse=True)
def _targets(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("MONORI_DB", "MONORI_DATABASE_URL", "MONORI_CLONE_DB", "MONORI_CLONE_DATABASE_URL"):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def clone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Iterator[DatabaseConnection]:
    connection: DatabaseConnection
    if "MONORI_TEST_CLUSTER" in os.environ:
        url = request.getfixturevalue("pg_target")
        monkeypatch.delenv("MONORI_DATABASE_URL", raising=False)
        monkeypatch.setenv("MONORI_CLONE_DATABASE_URL", url)
        connection = PostgresConnection(url)
    else:
        path = tmp_path / "private#.sqlite"
        monkeypatch.setenv("MONORI_CLONE_DB", str(path))
        connection = db.connect(path)
    with closing(connection):
        connection.execute("""
            INSERT INTO users (id, email, email_canonical, password_hash, created_at, base_currency)
            VALUES (1, 'a@example.com', 'a@example.com', 'unused', '2026-01-01', 'RUB'),
                   (2, 'b@example.com', 'b@example.com', 'unused', '2026-01-01', ' eur ')
        """)
        connection.execute("""
            INSERT INTO accounts (id, user_id, name, currency) VALUES
                (1, 1, 'First', 'CHF'), (2, 1, 'Second', 'RUB'), (3, 2, 'Third', 'USD'),
                (4, NULL, 'Unowned', 'USD'), (5, 1, 'Unknown', 'ZZZ')
        """)
        connection.execute("""
            INSERT INTO exchange_rates (day, code, numerator, denominator, source) VALUES
                ('2026-01-01', 'USD', 3, 2, 'manual'), ('2026-01-02', 'EUR', 3, 1, 'cbr'),
                ('2026-01-02', 'TRY', 9007199254740993, 9007199254740992, 'manual'),
                ('2026-01-03', 'USD', 99, 1, 'cbr'), ('2026-01-03', 'CHF', 21, 1, 'cbr'),
                ('2026-01-01', 'RUB', 999, 1, 'manual')
        """)
        connection.commit()
        yield connection


def _run(capsys: pytest.CaptureFixture[str], *args: str) -> backfill.BatchReport:
    with patch.object(sys, "argv", ["backfill", *args]):
        backfill.main()
    output = capsys.readouterr()
    assert not output.err
    assert "private" not in output.out
    result: backfill.BatchReport = json.loads(output.out)
    return result


def _reject(capsys: pytest.CaptureFixture[str], *args: str) -> None:
    with patch.object(sys, "argv", ["backfill", *args]), pytest.raises(SystemExit) as failure:
        backfill.main()
    assert failure.value.code == 2
    output = capsys.readouterr()
    assert not output.out
    assert "private" not in output.err


def _snapshot(connection: DatabaseConnection) -> list[DatabaseRow]:
    return list(
        connection.execute("""
            SELECT id, date, amount, account_id, currency, actual_account_amount, hash,
                   import_account_id, import_hash, source, hidden, uid, description
            FROM transactions ORDER BY id
        """)
    )


def _revisions(connection: DatabaseConnection) -> list[int]:
    return [
        db_int(row[0])
        for row in connection.execute("SELECT ledger_revision FROM users ORDER BY id")
    ]


def _amounts(connection: DatabaseConnection) -> list[int | None]:
    return [
        db_optional_int(row[0])
        for row in connection.execute("SELECT base_amount FROM transactions ORDER BY id")
    ]


def test_sparse_restart_including_unresolved_page_and_lost_acknowledgement(
    clone: DatabaseConnection, capsys: pytest.CaptureFixture[str]
) -> None:
    day = "2026-01-02"
    high = 2**63 - 1
    clone.executemany(
        INSERT,
        [
            (-(2**63), day, -3, 1, " usd ", None, -97),
            (-4, day, 0, 1, "CHF", None, 0),
            (0, day, 11, 1, "", None, None),
            (9, day, 5, 2, "\t \u2003", 42, None),
            (123, day, 1, 3, "USD", None, 97),
            (high, day, -11, 2, "RUB", None, None),
        ],
    )
    clone.commit()
    before = _snapshot(clone)
    revisions = _revisions(clone)
    start = ("--limit", "2")
    preview = _run(capsys, *start)
    assert preview == {
        "applied": False,
        "scanned": 2,
        "outcomes": {"would_fill": 2},
        "resume": f"-4:{high}",
    }
    assert _amounts(clone) == [None, None, None, 42, None, None]
    assert _revisions(clone) == revisions
    first = _run(capsys, APPLY, *start)
    assert first == {**preview, "applied": True, "outcomes": {"filled": 2}}
    assert _amounts(clone) == [-4, 0, None, 42, None, None]
    revisions = _revisions(clone)
    assert _run(capsys, APPLY, *start) == {**first, "outcomes": {"matches": 2}}
    assert _revisions(clone) == revisions
    second = _run(capsys, APPLY, *start, f"--resume={first['resume']}")
    assert second == {
        **first,
        "outcomes": {"inferred_unconfirmed": 1, "unverified/inferred_unconfirmed": 1},
        "resume": f"9:{high}",
    }
    last = _run(capsys, APPLY, *start, "--resume", str(second["resume"]))
    assert last == {**first, "resume": None}
    assert _amounts(clone) == [-4, 0, None, 42, 0, -11]
    assert _snapshot(clone) == before
    revisions = _revisions(clone)
    replay = _run(capsys, APPLY)
    assert replay["outcomes"] == {
        "matches": 4,
        "inferred_unconfirmed": 1,
        "unverified/inferred_unconfirmed": 1,
    }
    assert _revisions(clone) == revisions


def test_explicit_only_latest_local_quotes_no_overwrite_or_override_substitution(
    clone: DatabaseConnection, capsys: pytest.CaptureFixture[str]
) -> None:
    day = "2026-01-02T00:01:00+12:00"
    clone.executemany(
        INSERT,
        [
            (1, day, 2**53, 1, "TRY", None, 11),
            (2, day, -3, 3, "USD", None, -1),
            (3, day, 10, 3, "EUR", 0, 0),
            (4, day, 7, 1, "CHF", 90, 99),
            (5, day, 7, 2, "CHF", None, None),
            (6, day, 0, 2, "ZZZ", None, None),
            (7, day, 9, 4, "USD", None, None),
            (8, day, 3, 5, "USD", None, None),
            (9, "2026-02-29", 0, 1, "RUB", None, None),
            (10, "2026-01-03", 2**63 - 1, 2, "USD", None, None),
            (11, "2026-01-01", 1, 3, "RUB", None, None),
            (12, "2026-01-04", 2, 1, "USD", None, None),
        ],
    )
    clone.commit()
    before = _snapshot(clone)
    assert _run(capsys, APPLY) == {
        "applied": True,
        "scanned": 12,
        "resume": None,
        "outcomes": {
            "filled": 3,
            "mismatch": 1,
            "unverified/missing_source_rate": 1,
            "missing_source_rate": 1,
            "unknown_currency": 1,
            "missing_owner": 1,
            "unknown_account_currency": 1,
            "invalid_date": 1,
            "overflow": 1,
            "missing_target_rate": 1,
        },
    }
    assert _amounts(clone) == [2**53 + 1, -2, 0, 90, None, None, None, None, None, None, None, 198]
    assert _snapshot(clone) == before


def test_failure_rolls_back_whole_batch_and_emits_no_checkpoint(
    clone: DatabaseConnection, capsys: pytest.CaptureFixture[str]
) -> None:
    day = "2026-01-02"
    clone.executemany(INSERT, [(i, day, i, 2, "RUB", None, None) for i in (1, 2, 3)])
    clone.commit()
    if isinstance(clone, sqlite3.Connection):
        clone.execute("""
            CREATE TRIGGER reject_third BEFORE UPDATE OF base_amount ON transactions
            WHEN NEW.id=3 BEGIN SELECT RAISE(IGNORE); END
        """)
    else:
        clone.execute("""
            ALTER TABLE transactions ADD CONSTRAINT private_failure
            CHECK (id<>3 OR base_amount IS NULL)
        """)
    clone.commit()
    page = _run(capsys, APPLY, "--limit=1")
    revisions = _revisions(clone)
    _reject(capsys, APPLY, "--resume", str(page["resume"]))
    assert _amounts(clone) == [1, None, None]
    assert _revisions(clone) == revisions


@pytest.mark.parametrize("revision", ["0049", "0050", "0051", "0052"])
def test_compatible_valuation_revisions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    revision: str,
) -> None:
    path = tmp_path / "valuation.sqlite"
    monkeypatch.setenv("MONORI_CLONE_DB", str(path))
    command.upgrade(_alembic_config(path), revision)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript("""
            INSERT INTO users (id, email, email_canonical, password_hash, created_at, base_currency)
            VALUES (1, 'a@example.com', 'a@example.com', 'unused', '2026-01-01', 'RUB');
            INSERT INTO accounts (id, user_id, name, currency) VALUES (2, 1, 'Card', 'USD');
            INSERT INTO exchange_rates (day, code, numerator, denominator, source)
            VALUES ('2026-01-01', 'USD', 3, 2, 'manual');
        """)
        connection.execute(INSERT, (5, "2026-01-01", -10, 2, "USD", None, None))
        connection.commit()
        assert _run(capsys, APPLY)["outcomes"] == {"filled": 1}
        assert _amounts(connection) == [-15]
        assert _run(capsys, APPLY)["outcomes"] == {"matches": 1}


def test_backfill_accepts_only_one_reviewed_revision(
    clone: DatabaseConnection, capsys: pytest.CaptureFixture[str]
) -> None:
    clone.execute(INSERT, (1, "2026-01-01", 5, 2, "RUB", None, None))
    clone.execute("INSERT INTO onboarding_progress VALUES (1, 2, 4, 0, 1)")
    clone.commit()
    assert _run(capsys)["outcomes"] == {"would_fill": 1}
    assert _run(capsys, APPLY)["outcomes"] == {"filled": 1}
    progress = clone.execute("SELECT * FROM onboarding_progress").fetchall()
    assert [tuple(row) for row in progress] == [(1, 2, 4, 0, 1)]

    clone.execute(INSERT, (2, "2026-01-02", 7, 2, "RUB", None, None))
    for revisions in ((), ("0053",), ("0051", "0052")):
        clone.execute("DELETE FROM alembic_version")
        for revision in revisions:
            clone.execute("INSERT INTO alembic_version VALUES (?)", (revision,))
        clone.commit()
        _reject(capsys)
        _reject(capsys, APPLY)
        assert _amounts(clone) == [5, None]


def test_frozen_high_water_and_schema_guard(
    clone: DatabaseConnection, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(capsys) == {"applied": False, "outcomes": {}, "resume": None, "scanned": 0}
    clone.executemany(INSERT, [(i, "2026-01-01", i, 2, "RUB", None, None) for i in (5, 8)])
    clone.commit()
    first = _run(capsys, APPLY, "--limit=1")
    assert first["resume"] == "5:8"
    clone.execute(INSERT, (20, "2026-01-01", 20, 2, "RUB", None, None))
    clone.commit()
    assert _run(capsys, APPLY, "--resume", "5:8")["scanned"] == 1
    assert _amounts(clone) == [5, 8, None]
    clone.execute("UPDATE alembic_version SET version_num='0048'")
    clone.commit()
    _reject(capsys, APPLY)
    assert _amounts(clone) == [5, 8, None]


@pytest.mark.parametrize(
    "argument",
    [
        "--limit=0",
        "--limit=501",
        "--limit=private",
        "--resume=4:4",
        "--resume=private",
        "--apply",
        "--apply-to-fenced-clone=private",
    ],
)
def test_reject_invalid_bounds_and_abbreviations(
    argument: str, clone: DatabaseConnection, capsys: pytest.CaptureFixture[str]
) -> None:
    clone.execute(INSERT, (1, "2026-01-02", 1, 2, "RUB", None, None))
    clone.commit()
    _reject(capsys, argument)
    assert _amounts(clone) == [None]


def test_no_app_fallback_or_implicit_creation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "private.sqlite"
    _reject(capsys, APPLY)
    monkeypatch.setenv("MONORI_CLONE_DB", str(missing))
    _reject(capsys, APPLY)
    assert not missing.exists()
    monkeypatch.setenv("MONORI_CLONE_DATABASE_URL", "dbname=private")
    _reject(capsys, APPLY)
    monkeypatch.delenv("MONORI_CLONE_DB")
    _reject(capsys, APPLY)
    monkeypatch.delenv("MONORI_CLONE_DATABASE_URL")
    monkeypatch.setenv("MONORI_DB", str(missing))
    _reject(capsys, APPLY)
    assert not missing.exists()


def test_writer_lock_held_during_quote_selection_but_not_preview(
    clone: DatabaseConnection, capsys: pytest.CaptureFixture[str]
) -> None:
    clone.execute(INSERT, (1, "2026-01-02", 3, 2, "USD", None, None))
    clone.commit()
    observed: list[bool] = []

    def observe(connection: DatabaseConnection, code: str, day: str) -> DatabaseRow | None:
        if isinstance(clone, sqlite3.Connection):
            clone.execute("PRAGMA busy_timeout=0")
        else:
            clone.execute("SET LOCAL lock_timeout='100ms'")
        try:
            db.begin_write(clone)
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                raise
            observed.append(True)
        except psycopg.errors.LockNotAvailable:
            observed.append(True)
        else:
            observed.append(False)
        finally:
            clone.rollback()
        return stored_rate(connection, code, day)

    with patch.object(backfill, "stored_rate", observe):
        _run(capsys)
        _run(capsys, APPLY)
    assert observed == [False, True]
    assert _amounts(clone) == [4]


def test_reject_ordinary_target_even_with_a_valid_clone(
    clone: DatabaseConnection, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    clone.execute(INSERT, (1, "2026-01-02", 1, 2, "RUB", None, None))
    clone.commit()
    monkeypatch.setenv("MONORI_DATABASE_URL", "private-url")
    _reject(capsys, APPLY)
    assert _amounts(clone) == [None]


def test_backfill_matches_preflight_and_dated_reporting_values(
    clone: DatabaseConnection, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = [
        ("2026-01-03T00:01:00+12:00", -3, " usd "),
        ("2026-01-02T23:59:59-05:00", -3, "USD"),
        ("2026-01-02", 2**53, "TRY"),
        ("2026-01-01", 0, "CHF"),
        ("2026-01-01", 9, "EUR"),
    ]
    clone.executemany(
        INSERT,
        [(i, date, amount, 3, code, None, 7) for i, (date, amount, code) in enumerate(rows)],
    )
    clone.execute(INSERT, (8, "2026-01-01", 10, 3, "CHF", None, 100))
    clone.execute(INSERT, (10, "2026-01-01", 3, 5, " ", None, None))
    clone.commit()
    name = "DB" if isinstance(clone, sqlite3.Connection) else "DATABASE_URL"
    with (
        patch.dict(os.environ, {f"MONORI_{name}": os.environ[f"MONORI_CLONE_{name}"]}),
        patch.object(sys, "argv", ["preflight"]),
    ):
        preflight.main()
    assert json.loads(capsys.readouterr().out)["reporting"] == {
        "explicit/convertible": 3,
        "explicit/no_quote_needed": 2,
        "explicit/missing_both_rates": 1,
        "unresolved/unknown_account_currency": 1,
    }
    expected = [to_base(clone, amount, code, "EUR", date) for date, amount, code in rows]
    clone.rollback()
    assert _run(capsys, APPLY)["outcomes"] == {
        "filled": 5,
        "missing_both_rates": 1,
        "unresolved": 1,
    }
    assert _amounts(clone) == [*expected, None, None]


@pytest.mark.parametrize(
    "corrupt",
    [
        "UPDATE transactions SET currency=X'' WHERE id=2",
        "UPDATE accounts SET currency=X'' WHERE id=2",
        "UPDATE users SET base_currency=CAST('private' AS BLOB) WHERE id=2",
    ],
)
def test_corrupt_sqlite_labels_roll_back_even_blank_or_zero_rows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    corrupt: str,
) -> None:
    path = tmp_path / "private.sqlite"
    monkeypatch.setenv("MONORI_CLONE_DB", str(path))
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript("""
            CREATE TABLE alembic_version(version_num TEXT);
            INSERT INTO alembic_version VALUES ('0049');
            CREATE TABLE users (id INTEGER PRIMARY KEY, base_currency TEXT);
            CREATE TABLE accounts (id INTEGER PRIMARY KEY, user_id INTEGER, currency TEXT);
            CREATE TABLE transactions (id INTEGER PRIMARY KEY, date TEXT, amount INTEGER,
                account_id INTEGER, currency TEXT, actual_account_amount INTEGER,
                base_amount INTEGER);
            INSERT INTO users VALUES (1, 'RUB'), (2, 'RUB');
            INSERT INTO accounts VALUES (1, 1, 'RUB'), (2, 2, 'RUB');
            INSERT INTO transactions VALUES (1, '2026-01-01', 5, 1, 'RUB', NULL, NULL),
                (2, '2026-01-02', 0, 2, NULL, 0, NULL);
        """)
        assert _run(capsys)["outcomes"] == {"would_fill": 1, "inferred_unconfirmed": 1}
        connection.execute(corrupt)
        connection.commit()
        _reject(capsys, APPLY)
        assert _amounts(connection) == [None, None]
