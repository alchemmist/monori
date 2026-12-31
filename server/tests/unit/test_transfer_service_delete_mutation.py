# Copyright (c) 2026
"""Cover owned bulk transaction deletion and its transfer detaching."""

import sqlite3
from collections.abc import Iterator

import pytest

from monori.server.app import transfer_service as service
from monori.server.app.db_records import TransactionRecord
from monori.server.app.importer import tx_hash
from monori.server.app.sqlite_schema import schema_sql
from monori.server.app.transfer_service import (
    LinkRequest,
    _move_leg,
    delete_transactions,
    link,
)


@pytest.fixture
def ledger() -> Iterator[sqlite3.Connection]:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.executescript(schema_sql())
    c.executemany(
        "INSERT INTO users (id, email, email_canonical, password_hash, created_at)"
        " VALUES (?, ?, ?, 'hash', '2026-01-01')",
        [(1, "one@example.com", "one@example.com"), (2, "two@example.com", "two@example.com")],
    )
    c.executemany(
        "INSERT INTO accounts (id, user_id, name) VALUES (?, ?, ?)",
        [(11, 1, "Checking"), (12, 1, "Savings"), (21, 2, "Checking")],
    )
    try:
        yield c
    finally:
        c.close()


def add_tx(
    c: sqlite3.Connection, tx_id: int, uid: int = 1, amount: int = -100, account: int | None = None
) -> int:
    c.execute(
        "INSERT INTO transactions (id, amount, account_id, date, description, hash)"
        " VALUES (?, ?, ?, '2026-03-10', '', ?)",
        (tx_id, amount, account or (11 if uid == 1 else 21), f"hash-{uid}-{tx_id}"),
    )
    return tx_id


def test_delete_transactions_only_removes_owned_rows(ledger: sqlite3.Connection) -> None:
    add_tx(ledger, 1)
    add_tx(ledger, 2, uid=2)
    assert delete_transactions(ledger, 1, [1, 2]) == 1
    assert [row["id"] for row in ledger.execute("SELECT id FROM transactions")] == [2]


def test_delete_transactions_counts_each_chunk(
    ledger: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    for tx_id in range(1, 6):
        add_tx(ledger, tx_id)
    monkeypatch.setattr(service, "SQL_CHUNK", 2)
    assert delete_transactions(ledger, 1, [1, 2, 3, 4, 5]) == 5
    assert ledger.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0


def test_delete_transactions_detaches_transfer_legs_first(ledger: sqlite3.Connection) -> None:
    add_tx(ledger, 10, amount=-5000)
    add_tx(ledger, 11, amount=5000, account=12)
    request = LinkRequest(10, 11)
    link(ledger, 1, request)
    assert delete_transactions(ledger, 1, [10]) == 1
    survived = ledger.execute("SELECT transfer_id FROM transactions WHERE id=11").fetchone()
    assert survived is not None
    assert survived[0] is None


def test_move_leg_recomputes_the_hash_for_every_field(ledger: sqlite3.Connection) -> None:

    add_tx(ledger, 20, amount=-5000)
    ledger.execute("UPDATE transactions SET description='rent',base_amount=-5000 WHERE id=20")
    record = TransactionRecord.from_row(
        ledger.execute("SELECT * FROM transactions WHERE id=20").fetchone()
    )
    _move_leg(ledger, record, 12)

    stored = ledger.execute(
        "SELECT hash, account_id, base_amount FROM transactions WHERE id=20"
    ).fetchone()
    assert stored["base_amount"] is None
    assert stored["account_id"] == 12
    assert stored["hash"] == tx_hash(12, "2026-03-10", -5000, "rent")


def test_move_leg_keeps_the_hash_when_account_does_not_change(ledger: sqlite3.Connection) -> None:

    add_tx(ledger, 21, amount=5000, account=12)
    record = TransactionRecord.from_row(
        ledger.execute("SELECT * FROM transactions WHERE id=21").fetchone()
    )
    before = ledger.total_changes
    _move_leg(ledger, record, 12)
    assert ledger.total_changes == before
    stored = ledger.execute("SELECT hash FROM transactions WHERE id=21").fetchone()
    assert stored["hash"] == "hash-1-21"
