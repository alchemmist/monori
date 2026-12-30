# Copyright (c) 2026
"""
Exercise the operator command on SQLite and the disposable PostgreSQL cluster.
"""

import json
import os
import runpy
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock

import psycopg
import pytest

from monori.server.app import db
from monori.server.app.db_types import DatabaseRow
from scripts import legacy_currency_inventory


@pytest.fixture(autouse=True)
def _cli(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["legacy_currency_inventory"])
    monkeypatch.delenv("MONORI_DB", raising=False)
    monkeypatch.delenv("MONORI_DATABASE_URL", raising=False)


def test_help_explains_read_only_scope_without_a_database(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["legacy_currency_inventory", "--help"])
    with pytest.raises(SystemExit) as exit_info:
        legacy_currency_inventory.main()
    assert exit_info.value.code == 0
    output = capsys.readouterr()
    assert not output.err
    assert "without changing the ledger" in " ".join(output.out.split())


def _snapshot(path: Path | None) -> list[list[DatabaseRow]]:
    with closing(db.connect(path)) as connection:
        return [
            list(connection.execute("SELECT * FROM accounts ORDER BY id")),
            list(connection.execute("SELECT * FROM transactions ORDER BY id")),
        ]


def test_only_missing_currency_uses_the_linked_account_without_rewriting_history(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    request: pytest.FixtureRequest,
) -> None:
    path: Path | None = tmp_path / "ledger.sqlite"
    if "MONORI_TEST_CLUSTER" in os.environ:
        monkeypatch.setenv("MONORI_DATABASE_URL", request.getfixturevalue("pg_target"))
        path = None
    else:
        monkeypatch.setenv("MONORI_DB", str(path))
    with closing(db.connect(path)) as connection:
        connection.execute("""
            INSERT INTO users (id, email, email_canonical, password_hash, created_at, base_currency)
            VALUES (1, 'test@example.com', 'test@example.com', 'unused', '2026-01-01', 'EUR')
        """)
        connection.execute("""
            INSERT INTO accounts (id, user_id, name, currency) VALUES
                (1, 1, 'Private name', 'RUB'), (2, 1, 'Second', 'USD'), (3, 1, 'Third', 'CHF'),
                (4, 1, 'Fourth', 'private-label'), (5, 1, 'Fifth', ''), (6, 1, 'Sixth', ' RUB ')
        """)
        connection.executemany(
            """
            INSERT INTO transactions
                (date, amount, description, hash, import_hash, import_account_id,
                 account_id, currency, hidden)
            VALUES ('2026-01-02', -45678, 'Private purchase', 'edited', 'original', 1, ?, ?, ?)
            """,
            [
                (1, "RUB", 0),
                (1, "RUB", 1),
                (1, "", 0),
                (2, " \t", 0),
                (3, "", 1),
                (4, "", 0),
                (5, " \t", 0),
                (6, "", 0),
                (1, "USD", 0),
                (1, "CHF", 0),
                (2, "RUB", 0),
                (3, "CHF", 0),
                (3, "EUR", 0),
                (2, "CHF", 0),
                (1, "rub", 0),
                (6, "RUB", 0),
                (1, "private-label", 0),
                (4, "RUB", 0),
                (5, "RUB", 0),
                (4, "private-label", 0),
            ],
        )
        connection.commit()
    before = _snapshot(path)
    expected = {
        "transactions": 20,
        "resolution": {
            "explicit/rub": 6,
            "explicit/foreign": 5,
            "explicit/unknown": 2,
            "explicit/noncanonical": 1,
            "inferred/rub": 1,
            "inferred/foreign": 2,
            "inferred/noncanonical": 1,
            "unresolved": 2,
        },
        "pairs": {
            "rub/rub": 2,
            "blank/rub": 1,
            "blank/foreign": 2,
            "blank/unknown": 1,
            "blank/blank": 1,
            "blank/noncanonical": 1,
            "foreign/rub": 2,
            "rub/foreign": 1,
            "foreign/foreign": 3,
            "noncanonical/rub": 1,
            "rub/noncanonical": 1,
            "unknown/rub": 1,
            "rub/unknown": 1,
            "rub/blank": 1,
            "unknown/unknown": 1,
        },
        "conflicts": {
            "foreign/rub": 2,
            "rub/foreign": 1,
            "foreign/foreign": 2,
            "noncanonical/rub": 1,
            "rub/noncanonical": 1,
            "unknown/rub": 1,
            "rub/unknown": 1,
        },
    }
    for _ in range(2):
        legacy_currency_inventory.main()
        output = capsys.readouterr()
        assert output.err == ""
        assert output.out == json.dumps(expected, sort_keys=True) + "\n"
        assert _snapshot(path) == before


def test_null_labels_use_known_accounts_and_missing_accounts_do_not_default_to_rub(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "legacy#?.db"
    monkeypatch.setenv("MONORI_DB", str(path))
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript("""
            CREATE TABLE accounts (id INTEGER PRIMARY KEY, currency TEXT);
            CREATE TABLE transactions (account_id INTEGER, currency TEXT);
            INSERT INTO accounts VALUES (1, NULL), (2, 'RUB'), (4, 'USD');
            INSERT INTO transactions VALUES
                (1, 'USD'), (2, NULL), (3, 'RUB'), (4, NULL), (1, NULL), (3, '');
        """)
    before = path.read_bytes()
    legacy_currency_inventory.main()
    assert json.loads(capsys.readouterr().out) == {
        "transactions": 6,
        "resolution": {
            "explicit/foreign": 1,
            "explicit/rub": 1,
            "inferred/rub": 1,
            "inferred/foreign": 1,
            "unresolved": 2,
        },
        "pairs": {
            "foreign/missing": 1,
            "missing/rub": 1,
            "rub/no_account": 1,
            "missing/foreign": 1,
            "missing/missing": 1,
            "blank/no_account": 1,
        },
        "conflicts": {},
    }
    assert path.read_bytes() == before


def test_module_redacts_sqlite_decode_errors_and_discards_partial_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "undecodable.db"
    monkeypatch.setenv("MONORI_DB", str(path))
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript("""
            CREATE TABLE accounts (id INTEGER PRIMARY KEY, currency TEXT);
            CREATE TABLE transactions (account_id INTEGER, currency TEXT);
            INSERT INTO accounts VALUES (1, 'RUB');
            INSERT INTO transactions VALUES (1, 'RUB'), (1, CAST('private-label' || X'FF' AS TEXT));
        """)
    with pytest.raises(SystemExit) as error:
        runpy.run_path(legacy_currency_inventory.__file__, run_name="__main__")
    assert error.value.code == 2
    output = capsys.readouterr()
    assert not output.out
    assert "Cannot read currency evidence" in output.err
    assert "private-label" not in output.err


@pytest.mark.parametrize("target", ["none", "both", "missing-file", "invalid-url"])
def test_rejects_unusable_targets_without_emitting_secrets(
    target: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "private.sqlite"
    if target in {"both", "missing-file"}:
        monkeypatch.setenv("MONORI_DB", str(path))
    if target in {"both", "invalid-url"}:
        monkeypatch.setenv("MONORI_DATABASE_URL", "private-url")
    if target in {"none", "both"}:
        monkeypatch.setattr(psycopg, "connect", MagicMock(side_effect=AssertionError))
        message = "Set exactly one of MONORI_DATABASE_URL and MONORI_DB"
    else:
        message = "Cannot read currency evidence; check database access and schema"
    with pytest.raises(SystemExit) as error:
        legacy_currency_inventory.main()
    assert error.value.code == 2
    output = capsys.readouterr()
    assert not output.out
    assert output.err.endswith(f"error: {message}\n")
    assert "private" not in output.err
    assert not path.exists()


def test_postgres_cursor_errors_do_not_expose_raw_labels(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    connect = MagicMock()
    monkeypatch.setattr(psycopg, "connect", connect)
    monkeypatch.setenv("MONORI_DATABASE_URL", "private-url")
    cursor = connect.return_value.cursor.return_value.__enter__.return_value
    cursor.__iter__.side_effect = psycopg.DataError("invalid currency: private-label")
    with pytest.raises(SystemExit) as error:
        legacy_currency_inventory.main()
    assert error.value.code == 2
    output = capsys.readouterr()
    assert not output.out
    assert "Cannot read currency evidence" in output.err
    assert "private" not in output.err
    connect.return_value.close.assert_called_once_with()


def test_postgres_streams_an_empty_ledger_in_read_only_mode(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    connect = MagicMock()
    monkeypatch.setattr(psycopg, "connect", connect)
    monkeypatch.setenv("MONORI_DATABASE_URL", "private-url")
    legacy_currency_inventory.main()
    connect.assert_called_once_with("private-url")
    connection = connect.return_value
    assert connection.read_only is True
    connection.cursor.assert_called_once_with(name="currency_inventory")
    cursor = connection.cursor.return_value.__enter__.return_value
    cursor.execute.assert_called_once_with(legacy_currency_inventory.EVIDENCE)
    connection.close.assert_called_once_with()
    assert json.loads(capsys.readouterr().out) == {
        "transactions": 0,
        "resolution": {},
        "pairs": {},
        "conflicts": {},
    }
