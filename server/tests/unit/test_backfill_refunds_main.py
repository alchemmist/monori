# Copyright (c) 2026
"""Exercise the database target and sqlite access mode decisions made by ``main``."""

import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import ClassVar

import pytest

from monori.server.app.backfill_refunds import main
from monori.server.app.importer import tx_hash


class RecordingConnection:
    opened: ClassVar[list[str]] = []
    closed: ClassVar[list["RecordingConnection"]] = []

    def __init__(self, url: str) -> None:
        RecordingConnection.opened.append(url)

    def close(self) -> None:
        RecordingConnection.closed.append(self)


def _write_statement(tmp_path: Path) -> Path:
    statement = tmp_path / "statement.json"
    statement.write_text('{"user_id": 1, "account_id": 10, "operations": []}')
    return statement


def _run_main(monkeypatch: pytest.MonkeyPatch, argv: list[str]) -> None:
    monkeypatch.setattr(sys, "argv", ["backfill_refunds", *argv])
    main()


def _seed_linked_pair(tmp_path: Path) -> tuple[Path, Path]:
    db_path = tmp_path / "ledger.db"
    purchase_hash = tx_hash(10, "2026-01-01", -100, "Shop")
    refund_hash = tx_hash(10, "2026-01-02", 40, "Shop")
    with sqlite3.connect(db_path) as bootstrap:
        bootstrap.executescript(
            """
            CREATE TABLE accounts (id INT PRIMARY KEY, user_id INT, name TEXT);
            CREATE TABLE category_group_types (id INT PRIMARY KEY, transaction_sign INT);
            CREATE TABLE category_groups (
                id INT PRIMARY KEY, user_id INT, name TEXT, sort INT, type_id INT
            );
            CREATE TABLE categories (id INT PRIMARY KEY, group_id INT, name TEXT);
            CREATE TABLE transactions (
                id INT PRIMARY KEY,
                date TEXT,
                amount INT,
                description TEXT,
                account_id INT,
                category_id INT,
                hash TEXT,
                transfer_id TEXT,
                source TEXT
            );
            CREATE TABLE splits (transaction_id INT, category_id INT, amount INT);
            CREATE TABLE refund_links (refund_tx_id INT, original_tx_id INT);
            """
        )
        bootstrap.executescript(
            """
            INSERT INTO accounts VALUES (10, 1, 'Checking');
            INSERT INTO category_group_types VALUES (2, -1);
            INSERT INTO category_groups VALUES (1, 1, 'Out', 1, 2);
            INSERT INTO categories VALUES (1, 1, 'Food');
            """
        )
        bootstrap.executemany(
            "INSERT INTO transactions VALUES"
            " (:id, :date, :amount, 'Shop', 10, 1, :hash, NULL, 'import')",
            [
                {"id": 1, "date": "2026-01-01", "amount": -100, "hash": purchase_hash},
                {"id": 2, "date": "2026-01-02", "amount": 40, "hash": refund_hash},
            ],
        )
    statement = tmp_path / "statement.json"
    statement.write_text(
        json.dumps(
            {
                "user_id": 1,
                "account_id": 10,
                "operations": [
                    {"bank_id": "1", "ledger_hash": purchase_hash},
                    {
                        "bank_id": "2",
                        "ledger_hash": refund_hash,
                        "original_bank_id": "1",
                    },
                ],
            }
        )
    )
    return db_path, statement


@pytest.fixture(autouse=True)
def _no_database_targets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MONORI_DATABASE_URL", raising=False)
    monkeypatch.delenv("MONORI_DB", raising=False)


def test_apply_opens_an_existing_database_as_writable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db_path = tmp_path / "ledger.db"
    _, statement = _seed_linked_pair(tmp_path)
    monkeypatch.setenv("MONORI_DB", str(db_path))
    _run_main(monkeypatch, [statement.as_posix(), "--apply"])
    assert capsys.readouterr().out.splitlines() == ["Linked: 1"]
    with closing(sqlite3.connect(db_path)) as c:
        assert c.execute("SELECT refund_tx_id, original_tx_id FROM refund_links").fetchall() == [
            (2, 1)
        ]


def test_preview_opens_the_database_without_writing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db_path, statement = _seed_linked_pair(tmp_path)
    before = db_path.read_bytes()
    monkeypatch.setenv("MONORI_DB", str(db_path))
    _run_main(monkeypatch, [statement.as_posix()])
    assert capsys.readouterr().out.splitlines() == ["Would link: 1"]
    assert db_path.read_bytes() == before


def test_preview_never_creates_a_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "missing.db"
    monkeypatch.setenv("MONORI_DB", str(db_path))
    with pytest.raises(sqlite3.OperationalError, match="unable to open database file"):
        _run_main(monkeypatch, [_write_statement(tmp_path).as_posix()])
    assert not db_path.exists()


def test_external_url_target_is_used_only_without_a_local_database(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    url = "postgresql://127.0.0.1:1/none"
    monkeypatch.setattr("monori.server.app.backfill_refunds.Connection", RecordingConnection)
    RecordingConnection.opened.clear()
    RecordingConnection.closed.clear()
    monkeypatch.setenv("MONORI_DATABASE_URL", url)
    _run_main(monkeypatch, [_write_statement(tmp_path).as_posix()])
    assert capsys.readouterr().out.splitlines() == ["Would link: 0"]
    assert RecordingConnection.opened == [url]
    assert len(RecordingConnection.closed) == 1
