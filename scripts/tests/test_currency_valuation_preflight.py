# Copyright (c) 2026
"""Exercise the read-only valuation preflight on SQLite and disposable PostgreSQL."""

import json
import os
import runpy
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, call

import monori_mfk
import psycopg
import pytest

from monori.server.app import db, rates
from monori.server.app.db_types import DatabaseRow
from scripts import currency_valuation_preflight as preflight
from scripts import legacy_currency_inventory


@pytest.fixture(autouse=True)
def _cli(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["currency_valuation_preflight"])
    monkeypatch.delenv("MONORI_DB", raising=False)
    monkeypatch.delenv("MONORI_DATABASE_URL", raising=False)


def _snapshot(path: Path | None) -> list[list[DatabaseRow]]:
    with closing(db.connect(path)) as connection:
        return [
            list(connection.execute("SELECT * FROM transactions ORDER BY id")),
            list(connection.execute("SELECT * FROM accounts ORDER BY id")),
            list(connection.execute("SELECT * FROM users ORDER BY id")),
            list(connection.execute("SELECT * FROM exchange_rates ORDER BY day, code")),
        ]


@pytest.fixture
def ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Path | None:
    path: Path | None = tmp_path / "ledger#?.sqlite"
    if "MONORI_TEST_CLUSTER" in os.environ:
        monkeypatch.setenv("MONORI_DATABASE_URL", request.getfixturevalue("pg_target"))
        path = None
    else:
        monkeypatch.setenv("MONORI_DB", str(path))
    with closing(db.connect(path)) as connection:
        connection.execute("""
            INSERT INTO users (id, email, email_canonical, password_hash, created_at, base_currency)
            VALUES (1, 'a@example.com', 'a@example.com', 'unused', '2026-01-01', ' eur '),
                   (2, 'b@example.com', 'b@example.com', 'unused', '2026-01-01', 'RUB')
        """)
        connection.execute("""
            INSERT INTO accounts (id, user_id, name, currency) VALUES
                (1, 1, 'Private name', 'USD'), (2, 2, 'Second', 'RUB'),
                (3, 1, 'Third', 'CHF'), (4, 1, 'Fourth', ' usd ')
        """)
        connection.execute("""
            INSERT INTO exchange_rates (day, code, numerator, denominator, source) VALUES
                ('2026-01-01', 'USD', 92, 1, 'cbr'), ('2026-01-02', 'EUR', 98, 1, 'cbr'),
                ('2026-01-02', 'RUB', 999, 1, 'cbr'),
                ('2026-01-03', 'TRY', 9007199254740993, 9007199254740992, 'manual'),
                ('2026-01-04', 'USD', 99, 1, 'cbr'), ('2026-01-06', 'CHF', 108, 1, 'cbr')
        """)
        connection.commit()
    return path


def _seed(path: Path | None) -> None:
    with closing(db.connect(path)) as connection:
        connection.executemany(
            """
            INSERT INTO transactions (date, amount, account_id, currency, actual_account_amount,
                                      base_amount, description, hash, hidden)
            VALUES (?, ?, ?, ?, ?, ?, 'Private purchase', 'original', 1)
            """,
            [
                ("2026-01-05", 12, 1, " try ", None, None),
                ("2026-01-01", -300000, 1, "TRY", -10000, -1),
                ("2026-01-02", 300000, 1, "TRY", 9700, 1),
                ("2026-01-02", 1, 1, "TRY", 0, 0),
                ("2026-01-01", 10, 1, "USD", None, None),
                ("2026-01-03T00:01:00+12:00", -200, 1, "TRY", None, None),
                ("2026-01-03", -1, 4, " \t", None, None),
                ("2026-01-02", 1, 3, "", None, None),
                ("2026-01-02", 0, 1, "CHF", None, None),
                ("2026-01-03", 1, 3, "RUB", None, None),
                ("2026-01-05", 2**63 - 1, 2, "USD", None, None),
                ("2026-01-02", 1, 1, "CHF", None, None),
                ("2026-01-01", 2, 3, "TRY", None, None),
                ("2026-01-03", 10, 2, "RUB", None, None),
                ("2026-01-03", 10, 2, "", None, None),
                ("2026-01-05", 2, 1, "EUR", None, None),
            ],
        )
        connection.commit()


def test_valuation_preflight_preserves_history_and_uses_exact_local_day_quotes(
    ledger: Path | None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = ledger
    _seed(path)
    before = _snapshot(path)
    legacy_currency_inventory.main()
    inventory = json.loads(capsys.readouterr().out)
    convert = MagicMock(wraps=monori_mfk.convert_minor)
    monkeypatch.setattr(monori_mfk, "convert_minor", convert)
    signed = {"null": 13, "negative": 1, "positive": 1, "zero": 1}
    expected = {
        "transactions": 16,
        "resolution": inventory["resolution"],
        "base_amount": signed,
        "actual_account_amount": signed,
        "reporting": {
            "explicit/convertible": 3,
            "explicit/missing_both_rates": 2,
            "explicit/missing_source_rate": 3,
            "explicit/missing_target_rate": 1,
            "explicit/no_quote_needed": 3,
            "explicit/overflow": 1,
            "inferred_unconfirmed/convertible": 1,
            "inferred_unconfirmed/no_quote_needed": 1,
            "inferred_unconfirmed/missing_source_rate": 1,
        },
        "account": {
            "explicit/actual": 3,
            "explicit/convertible": 3,
            "explicit/missing_both_rates": 1,
            "explicit/missing_source_rate": 1,
            "explicit/missing_target_rate": 1,
            "explicit/no_quote_needed": 3,
            "explicit/overflow": 1,
            "inferred_unconfirmed/no_quote_needed": 3,
        },
    }
    for _ in range(2):
        preflight.main()
        output = capsys.readouterr()
        assert not output.err
        assert output.out == json.dumps(expected, sort_keys=True) + "\n"
        assert _snapshot(path) == before
    exact = (9007199254740993, 9007199254740992)
    convert.assert_any_call(-200, *exact, 98, 1)
    convert.assert_any_call(-200, *exact, 92, 1)
    convert.assert_any_call(12, *exact, 99, 1)
    convert.assert_any_call(1, 1, 1, 98, 1)
    convert.assert_any_call(-1, 92, 1, 98, 1)


def test_streamed_quotes_match_rates_convert_across_publications(
    ledger: Path | None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    convert = MagicMock(wraps=monori_mfk.convert_minor)
    monkeypatch.setattr(monori_mfk, "convert_minor", convert)
    rows = [("2026-01-02", 1), ("2026-01-02", 0), ("2026-01-03", -200), ("2026-01-05", 12)]
    with closing(db.connect(ledger)) as connection:
        connection.executemany(
            "INSERT INTO transactions (date, amount, account_id, currency, hash)"
            " VALUES (?, ?, 1, 'TRY', 'test')",
            rows,
        )
        connection.commit()
        for day, amount in rows:
            for target in ("EUR", "USD"):
                if day == "2026-01-02":
                    with pytest.raises(rates.RateUnavailableError):
                        rates.convert(connection, amount, "TRY", target, day)
                else:
                    rates.convert(connection, amount, "TRY", target, day)
    expected = convert.call_args_list.copy()
    convert.reset_mock()
    preflight.main()
    report = json.loads(capsys.readouterr().out)
    assert (
        report["reporting"]
        == report["account"]
        == {
            "explicit/missing_source_rate": 1,
            "explicit/no_quote_needed": 1,
            "explicit/convertible": 2,
        }
    )
    assert len(expected) == 4
    assert convert.call_args_list == expected


@pytest.fixture
def legacy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "private.sqlite"
    monkeypatch.setenv("MONORI_DB", str(path))
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript("""
            CREATE TABLE users (id INTEGER PRIMARY KEY, base_currency TEXT);
            CREATE TABLE accounts (id INTEGER PRIMARY KEY, user_id INTEGER, currency TEXT);
            CREATE TABLE exchange_rates (day TEXT, code TEXT,
                numerator INTEGER, denominator INTEGER);
            CREATE TABLE transactions (date TEXT, amount INTEGER, account_id INTEGER,
                currency TEXT, actual_account_amount INTEGER, base_amount INTEGER);
            INSERT INTO users VALUES (1, 'RUB'), (2, NULL), (3, 'private-code');
            INSERT INTO accounts VALUES (1, 1, 'RUB'), (2, 1, NULL), (3, 1, 'private-code'),
                (4, 2, 'RUB'), (5, 3, 'RUB'), (6, 99, 'RUB');
        """)
    return path


def test_missing_or_invalid_inputs_never_default_or_bypass_validation(
    legacy: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with closing(sqlite3.connect(legacy)) as connection:
        connection.executescript("""
            INSERT INTO exchange_rates VALUES
                ('2025-01-01', 'USD', 90, 1), ('2026-01-01', 'USD', 90, 0);
            INSERT INTO transactions VALUES
                ('2026-01-01', NULL, 1, 'RUB', 0, NULL),
                ('2026-01-01', 1.5, 1, 'RUB', NULL, NULL),
                ('2026-02-29', 0, 1, 'RUB', 0, NULL),
                ('2026-01-01T10:00:00+03:60', 1, 1, 'RUB', NULL, NULL),
                (NULL, 0, 1, 'RUB', NULL, NULL),
                ('2026-01-01', 1, 99, 'RUB', 5, NULL),
                ('2026-01-01', 1, 99, NULL, 0, NULL),
                ('2026-01-01', 1, 6, 'RUB', 5, NULL),
                ('2026-01-01', 0, 1, 'private-code', 0, NULL),
                ('2026-01-01', 1, 2, 'RUB', 0, NULL),
                ('2026-01-01', 1, 3, ' ', NULL, NULL),
                ('2026-01-01', 1, 4, 'RUB', NULL, NULL),
                ('2026-01-01', 1, 5, 'RUB', NULL, NULL),
                ('2026-01-01', 1, 1, NULL, NULL, NULL),
                ('2026-01-01', 1, 1, 'USD', NULL, NULL),
                ('2026-01-01', 1, 1, 'RUB', 'private', 1.5);
        """)
    before = legacy.read_bytes()
    runpy.run_path(preflight.__file__, run_name="__main__")
    assert legacy.read_bytes() == before
    output = capsys.readouterr()
    assert not output.err
    assert "private" not in output.out
    report = json.loads(output.out)
    common = {
        "explicit/missing_amount": 1,
        "explicit/invalid_amount": 1,
        "explicit/invalid_date": 3,
        "explicit/missing_account": 1,
        "unresolved/missing_account": 1,
        "explicit/missing_owner": 1,
        "explicit/unknown_currency": 1,
        "explicit/missing_account_currency": 1,
        "unresolved/unknown_account_currency": 1,
        "explicit/invalid_rate": 1,
        "inferred_unconfirmed/no_quote_needed": 1,
    }
    assert report["transactions"] == 16
    assert report["reporting"] == common | {
        "explicit/missing_base_currency": 1,
        "explicit/unknown_base_currency": 1,
        "explicit/no_quote_needed": 1,
    }
    assert report["account"] == common | {
        "explicit/no_quote_needed": 2,
        "explicit/invalid_actual": 1,
    }
    assert report["actual_account_amount"]["invalid"] == report["base_amount"]["invalid"] == 1


@pytest.mark.usefixtures("legacy")
def test_empty_ledger_returns_only_empty_counts(capsys: pytest.CaptureFixture[str]) -> None:
    preflight.main()
    assert json.loads(capsys.readouterr().out) == {
        "transactions": 0,
        "resolution": {},
        "reporting": {},
        "account": {},
        "base_amount": {},
        "actual_account_amount": {},
    }


@pytest.mark.parametrize("corrupt", ["label", "publication"])
def test_corrupt_storage_discards_partial_output(
    corrupt: str, legacy: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with closing(sqlite3.connect(legacy)) as connection:
        connection.execute("INSERT INTO transactions VALUES ('2026-01-01', 1, 1, 'RUB', 0, 0)")
        if corrupt == "label":
            connection.execute("""
                INSERT INTO transactions VALUES
                    ('2026-01-02', 1, 1, CAST('private' AS BLOB), 0, 0)
            """)
        else:
            connection.execute("INSERT INTO exchange_rates VALUES ('private', 'USD', 1, 1)")
        connection.commit()
    with pytest.raises(SystemExit) as error:
        preflight.main()
    assert error.value.code == 2
    output = capsys.readouterr()
    assert not output.out
    assert "Cannot read valuation evidence" in output.err
    assert "private" not in output.err


def test_many_days_use_two_ordered_reads_in_one_read_only_snapshot(
    legacy: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with closing(sqlite3.connect(legacy)) as connection:
        connection.executemany(
            "INSERT INTO transactions VALUES (date('2020-01-01', ?), -1, 1, 'USD', NULL, NULL)",
            [(f"+{i} days",) for i in range(5000)],
        )
        connection.execute("INSERT INTO exchange_rates VALUES ('2020-01-01', 'USD', 1, 2)")
        connection.commit()
    statements: list[str] = []
    connect = sqlite3.connect

    def traced(uri_path: str, *, uri: bool) -> sqlite3.Connection:
        assert uri
        assert uri_path.endswith("?mode=ro")
        reader = connect(uri_path, uri=uri)
        reader.set_trace_callback(statements.append)
        return reader

    monkeypatch.setattr(sqlite3, "connect", traced)
    preflight.main()
    assert statements == ["BEGIN", preflight.LEDGER, preflight.QUOTES]
    assert json.loads(capsys.readouterr().out)["reporting"] == {"explicit/convertible": 5000}


def test_postgres_uses_named_cursors_and_sanitizes_late_read_errors(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MONORI_DATABASE_URL", "private-url")
    connection = MagicMock()
    monkeypatch.setattr(psycopg, "connect", MagicMock(return_value=connection))
    ledger, quotes = MagicMock(), MagicMock()
    connection.cursor.side_effect = [ledger, quotes]
    ledger.__enter__.return_value.__iter__.side_effect = psycopg.DataError("private-label")
    with pytest.raises(SystemExit) as error:
        preflight.main()
    assert error.value.code == 2
    assert connection.read_only is True
    assert connection.isolation_level == psycopg.IsolationLevel.REPEATABLE_READ
    assert connection.cursor.call_args_list == [
        call(name="valuation_ledger"),
        call(name="valuation_quotes"),
    ]
    connection.close.assert_called_once_with()
    output = capsys.readouterr()
    assert not output.out
    assert "Cannot read valuation evidence" in output.err
    assert "private" not in output.err


@pytest.mark.parametrize("target", ["none", "both", "missing", "schema", "url", "argument"])
def test_rejects_bad_targets_without_disclosing_secrets_or_creating_files(
    target: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "private.sqlite"
    if target in {"both", "missing", "schema"}:
        monkeypatch.setenv("MONORI_DB", str(path))
    if target in {"both", "url"}:
        monkeypatch.setenv("MONORI_DATABASE_URL", "private-url")
    if target == "schema":
        path.touch()
    if target == "argument":
        monkeypatch.setattr(sys, "argv", ["preflight", "private-url"])
    with pytest.raises(SystemExit) as error:
        preflight.main()
    assert error.value.code == 2
    output = capsys.readouterr()
    assert not output.out
    assert "private" not in output.err
    assert path.exists() == (target == "schema")
