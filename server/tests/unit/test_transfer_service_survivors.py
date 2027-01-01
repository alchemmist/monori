# Copyright (c) 2026
"""
Pin the transfer contracts the main suite grazes: visibility filtering, the.

matched-link date wall, rejection cleanup on merge and no-op account moves.
"""

import sqlite3
from collections.abc import Iterator

import pytest

from monori.server.app import transfer_service as service
from monori.server.app.db import schema_sql


@pytest.fixture
def ledger() -> Iterator[sqlite3.Connection]:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.executescript(schema_sql())
    c.execute(
        "INSERT INTO users (id, email, email_canonical, password_hash, created_at)"
        " VALUES (1, 'a@example.com', 'a@example.com', 'hash', '2026-01-01')"
    )
    c.execute("INSERT INTO accounts (id, user_id, name) VALUES (11, 1, 'A'), (12, 1, 'B')")
    try:
        yield c
    finally:
        c.close()


def add_tx(c: sqlite3.Connection, tx_id: int, amount: int, account: int, **details: object) -> int:
    c.execute(
        "INSERT INTO transactions (id, amount, account_id, date, description, hash)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            tx_id,
            amount,
            account,
            details.get("date", "2026-03-10T09:00:00"),
            details.get("description", ""),
            f"hash-{tx_id}",
        ),
    )
    return tx_id


def merge(c: sqlite3.Connection, out_tx: int, in_tx: int) -> str:
    request = service.LinkRequest(out_tx, in_tx)
    return service.link(c, 1, request)


def test_visible_only_hides_pairs_whose_whole_pair_is_hidden(ledger: sqlite3.Connection) -> None:
    add_tx(ledger, 101, -500, 11)
    add_tx(ledger, 102, 500, 12)
    add_tx(ledger, 103, -700, 11)
    add_tx(ledger, 104, 700, 12)
    first = merge(ledger, 101, 102)
    second = merge(ledger, 103, 104)
    ledger.execute("UPDATE transactions SET hidden=1 WHERE id IN (101, 102)")
    ledger.execute("UPDATE transactions SET hidden=1 WHERE id=103")

    visible_ids = {t.id for t in service.list_transfers(ledger, 1, visible_only=True)}
    assert visible_ids == set()
    assert {t.id for t in service.list_transfers(ledger, 1)} == {first, second}


def test_one_hidden_leg_hides_the_pair_from_visible_snapshots(ledger: sqlite3.Connection) -> None:
    add_tx(ledger, 101, -500, 11)
    add_tx(ledger, 102, 500, 12)
    merge(ledger, 101, 102)
    ledger.execute("UPDATE transactions SET hidden=1 WHERE id=101")

    visible = {t.id for t in service.list_transfers(ledger, 1, visible_only=True)}
    assert visible == set()
    assert len(service.list_transfers(ledger, 1)) == 1


def test_fully_hidden_pair_is_dropped_from_visible_snapshot(ledger: sqlite3.Connection) -> None:
    add_tx(ledger, 101, -500, 11)
    add_tx(ledger, 102, 500, 12)
    add_tx(ledger, 103, -700, 11)
    add_tx(ledger, 104, 700, 12)
    merge(ledger, 101, 102)
    shown = merge(ledger, 103, 104)
    ledger.execute("UPDATE transactions SET hidden=1 WHERE id IN (101, 102)")

    assert {t.id for t in service.list_transfers(ledger, 1, visible_only=True)} == {shown}


def test_matched_link_accepts_the_window_edge_but_not_one_day_beyond(
    ledger: sqlite3.Connection,
) -> None:
    add_tx(ledger, 101, -500, 11, date="2026-03-10T09:00:00")
    edge_in = add_tx(ledger, 102, 500, 12, date="2026-03-11T23:00:00")
    beyond_in = add_tx(ledger, 103, 500, 12, date="2026-03-12T00:00:00")

    request = service.LinkRequest(101, edge_in, origin="matched", auto_days=1)
    assert service.link(ledger, 1, request)

    late = service.LinkRequest(101, beyond_in, origin="matched", auto_days=1)
    with pytest.raises(service.LinkError, match="amount or date no longer matches"):
        service.link(ledger, 1, late)


def test_link_success_clears_the_pair_rejection(ledger: sqlite3.Connection) -> None:
    out_tx = add_tx(ledger, 101, -500, 11)
    in_tx = add_tx(ledger, 102, 500, 12)
    service.reject(ledger, 1, out_tx, in_tx)
    assert (out_tx, in_tx) in service.rejections(ledger, 1)

    merge(ledger, out_tx, in_tx)

    assert (out_tx, in_tx) not in service.rejections(ledger, 1)


def test_same_account_review_target_is_a_no_op_move(ledger: sqlite3.Connection) -> None:
    out_tx = add_tx(ledger, 101, -500, 11)
    in_tx = add_tx(ledger, 102, 500, 12)
    source_hash, target_hash = (
        ledger.execute("SELECT hash FROM transactions WHERE id=?", (tx_id,)).fetchone()["hash"]
        for tx_id in (out_tx, in_tx)
    )

    request = service.LinkRequest(
        out_tx,
        in_tx,
        from_account_id=11,
        to_account_id=12,
        original_accounts=(11, 12),
        account_names=("A", "B"),
    )
    service.link(ledger, 1, request)

    hashes = [r["hash"] for r in ledger.execute("SELECT hash FROM transactions ORDER BY id")]
    assert hashes == [source_hash, target_hash]


def test_moved_leg_recomputes_its_hash_and_clears_base_amount(
    ledger: sqlite3.Connection,
) -> None:
    ledger.execute("INSERT INTO accounts (id, user_id, name) VALUES (13, 1, 'C')")
    out_tx = add_tx(ledger, 101, -500, 11)
    in_tx = add_tx(ledger, 102, 500, 12)
    ledger.execute("UPDATE transactions SET base_amount=123 WHERE id=?", (out_tx,))

    request = service.LinkRequest(
        out_tx,
        in_tx,
        from_account_id=13,
        to_account_id=12,
        original_accounts=(11, 12),
        account_names=("C", "B"),
    )
    service.link(ledger, 1, request)

    row = ledger.execute(
        "SELECT account_id, base_amount, hash FROM transactions WHERE id=?", (out_tx,)
    ).fetchone()
    assert row["account_id"] == 13
    assert row["base_amount"] is None
    assert row["hash"] not in ("hash-101", "")
    still = ledger.execute(
        "SELECT account_id, hash FROM transactions WHERE id=?", (in_tx,)
    ).fetchone()
    assert still["account_id"] == 12
    assert still["hash"] == "hash-102"
