# Copyright (c) 2026
"""Rehearse normalized exact reservations against frozen SQLite and PostgreSQL ledgers."""

import argparse
import hashlib
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import UUID

import pytest

from monori.server.app import db
from monori.server.app.delivery_matches import reserve_exact_rows
from monori.server.app.importer import ImportRow, parse_statement, tx_hash
from scripts.import_identity_replay import ExactReplay
from scripts.legacy_currency_inventory import read_only_ledger

DAY = "2026-07-03T19:48:24"
ORIGINAL = tx_hash(1, DAY, -45000, "Sberbank")
EDITED = tx_hash(2, DAY, -900, "Edited | café")


@pytest.fixture
def ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Path | None:
    path: Path | None = tmp_path / "ledger.sqlite"
    monkeypatch.delenv("MONORI_DB", raising=False)
    monkeypatch.delenv("MONORI_DATABASE_URL", raising=False)
    if "MONORI_TEST_CLUSTER" in os.environ:
        monkeypatch.setenv("MONORI_DATABASE_URL", request.getfixturevalue("pg_target"))
        path = None
    else:
        monkeypatch.setenv("MONORI_DB", str(path))
    with closing(db.connect(path)) as connection:
        connection.execute("""
            INSERT INTO users (id, email, email_canonical, password_hash, created_at)
            VALUES (1, 'a@example.com', 'a@example.com', 'unused', '2026-01-01'),
                   (2, 'b@example.com', 'b@example.com', 'unused', '2026-01-01')
        """)
        connection.execute("""
            INSERT INTO accounts (id, user_id, name, currency) VALUES
                (1, 1, 'First', 'RUB'), (2, 1, 'Second', 'CHF'),
                (3, 2, 'Other owner', 'USD'), (4, 1, 'Unknown', 'XXX')
        """)
        connection.commit()
    return path


def _statement(*codes: str) -> list[ImportRow]:
    rows, errors = parse_statement(
        "\n".join(
            f"03.07.2026 19:48:24;;*2947;OK;-450,00;{code};-450,00;{code};;Shop;4111;Sberbank"
            for code in codes
        )
    )
    assert not errors
    for row in rows:
        row.account_id = 1
        row.hash = "untrusted"
    return rows


def _snapshot() -> list[tuple[int | str | UUID | None, ...]]:
    with read_only_ledger(argparse.ArgumentParser(), "read failed") as connection:
        return list(connection.execute("SELECT * FROM transactions ORDER BY id"))


def test_replay_matches_live_reservations_then_separates_codes_across_sparse_batches(
    ledger: Path | None,
) -> None:
    first = -(2**63)
    last = 2**63 - 1
    other = tx_hash(3, DAY, -45000, "Sberbank")
    with closing(db.connect(ledger)) as connection:
        connection.executemany(
            """
            INSERT INTO transactions
                (id, account_id, date, amount, description, hash, currency, source,
                 import_account_id, import_hash, hidden, base_amount, actual_account_amount)
            VALUES (?, ?, ?, -45000, 'Sberbank', ?, ?, ?, ?, ?, ?, -20, -12)
            """,
            [
                (first, 1, DAY, ORIGINAL, " usd ", "import", 1, ORIGINAL, 0),
                (0, 3, DAY, other, "USD", "import", 3, other, 0),
                (10, 1, DAY, ORIGINAL, "CHF", "manual", None, None, 1),
                (last, 1, DAY, ORIGINAL, "USD", "import", 1, ORIGINAL, 0),
            ],
        )
        connection.commit()
        assert reserve_exact_rows(connection, 1, [ORIGINAL] * 5 + [other]) == (
            {0, 1, 2},
            [str(first), "10", str(last)],
        )
    before = _snapshot()
    rows = _statement("RUB", "USD", "USD", "CHF", "USD", "USD")
    rows[5].account_id = 3
    replay = ExactReplay(1, rows)
    with read_only_ledger(argparse.ArgumentParser(), "read failed") as connection:
        (staged,) = replay.advance(connection, batch_size=1)
        assert staged.legacy_current == staged.legacy_original == ORIGINAL
        assert not staged.original_currency_unconfirmed
        assert staged.current == "0b83101c11b3415f25ffe9257d60cbc31af591d8588b5659e0ff2daf1f9b53ae"
        assert replay.after_id == first
    with read_only_ledger(argparse.ArgumentParser(), "read failed") as connection:
        (manual,) = replay.advance(connection, batch_size=1)
        assert manual.legacy_original is None
        assert manual.current != staged.current
        assert replay.after_id == 10
        assert len(replay.advance(connection, batch_size=1)) == 1
        assert replay.after_id == last
        assert not replay.advance(connection, batch_size=1)
        fresh = ExactReplay(1, rows)
        assert len(fresh.advance(connection, batch_size=100)) == 3
        assert not fresh.advance(connection, batch_size=100)
    assert replay.unconfirmed_originals == fresh.unconfirmed_originals == 0
    assert replay.legacy_matches == fresh.legacy_matches == {0: first, 1: 10, 2: last}
    assert replay.candidate_matches == fresh.candidate_matches == {1: first, 2: last, 3: 10}
    assert not replay.blockers
    assert _snapshot() == before


@pytest.mark.parametrize("account_id", [1, 2], ids=["edited", "edited-and-moved"])
def test_edited_original_never_inherits_current_currency(
    ledger: Path | None,
    account_id: int,
) -> None:
    edited = tx_hash(account_id, DAY, -900, "Edited | café")
    with closing(db.connect(ledger)) as connection:
        connection.execute(
            """
            INSERT INTO transactions
                (id, account_id, date, amount, description, hash, currency, source,
                 import_account_id, import_hash)
            VALUES (7, ?, ?, -900, 'Edited | café', ?, 'USD', 'import', 1, ?)
            """,
            (account_id, DAY, edited, ORIGINAL),
        )
        connection.commit()
        assert reserve_exact_rows(connection, 1, [ORIGINAL, edited]) == ({1}, ["7"])
    before = _snapshot()
    rows = _statement("USD", "USD")
    rows[1].account_id = account_id
    rows[1].description = "Edited | café"
    rows[1].amount = -900
    replay = ExactReplay(1, rows)
    original_only = ExactReplay(1, rows[:1])
    with read_only_ledger(argparse.ArgumentParser(), "read failed") as connection:
        (staged,) = replay.advance(connection, batch_size=1)
        assert not replay.advance(connection, batch_size=1)
        assert original_only.advance(connection, batch_size=2) == [staged]
    assert staged.current == hashlib.sha256(f"{edited}|USD".encode()).hexdigest()
    assert staged.legacy_original == ORIGINAL
    assert replay.legacy_matches == replay.candidate_matches == {1: 7}
    assert original_only.legacy_matches == {0: 7}
    assert original_only.candidate_matches == {}
    assert staged.original_currency_unconfirmed
    assert original_only.unconfirmed_originals == replay.unconfirmed_originals == 1
    assert not replay.blockers
    assert _snapshot() == before


def test_uncertain_facts_stay_unstaged_but_legacy_replay_remains_observable(
    ledger: Path | None,
) -> None:
    unknown = tx_hash(4, DAY, -45000, "Sberbank")
    with closing(db.connect(ledger)) as connection:
        connection.executemany(
            """
            INSERT INTO transactions
                (id, account_id, date, amount, description, hash, currency, source,
                 import_account_id, import_hash)
            VALUES (?, ?, ?, ?, 'Sberbank', ?, ?, 'import', ?, ?)
            """,
            [
                (0, 1, DAY, -45000, ORIGINAL, " \t", 1, ORIGINAL),
                (5, 1, DAY, -45000, ORIGINAL, "XXX", 1, ORIGINAL),
                (6, 4, DAY, -45000, unknown, "", 4, unknown),
                (8, 1, DAY, -20000, ORIGINAL, "USD", 1, ORIGINAL),
                (10, 1, DAY, -45000, ORIGINAL, "USD", None, EDITED),
                (40, 1, DAY, -45000, ORIGINAL, "USD", 3, EDITED),
                (41, 1, DAY, -45000, ORIGINAL, "USD", 1, "bad digest"),
                (96, 1, DAY, -45000, ORIGINAL, "USD", 1, None),
                (101, 1, DAY, -45000, ORIGINAL, "USD", 2, ORIGINAL),
            ],
        )
        connection.commit()
    before = _snapshot()
    replay = ExactReplay(1, _statement("RUB", "USD"))
    with read_only_ledger(argparse.ArgumentParser(), "read failed") as connection:
        with pytest.raises(ValueError, match="positive"):
            replay.advance(connection, batch_size=-1)
        assert replay.after_id is None
        while batch := replay.advance(connection, batch_size=3):
            assert all(item.current is None for item in batch)
    assert replay.blockers == {
        "inferred_unconfirmed": 1,
        "unresolved_currency": 2,
        "stale_current": 1,
        "unscoped_original": 2,
        "invalid_original": 3,
    }
    assert replay.legacy_matches == {0: 0, 1: 5}
    assert replay.candidate_matches == {}
    assert _snapshot() == before


def test_failed_batch_does_not_consume_a_replay_occurrence(tmp_path: Path) -> None:
    with closing(sqlite3.connect(tmp_path / "old.db")) as connection:
        connection.executescript("""
            CREATE TABLE accounts (id INTEGER PRIMARY KEY, user_id INTEGER, currency TEXT);
            CREATE TABLE transactions (id INTEGER PRIMARY KEY, account_id INTEGER, date TEXT,
                amount INTEGER, description TEXT, hash TEXT, currency TEXT, source TEXT,
                import_account_id INTEGER, import_hash TEXT);
            INSERT INTO accounts VALUES (1, 1, 'USD');
        """)
        connection.executemany(
            "INSERT INTO transactions VALUES "
            "(?, 1, ?, -45000, 'Sberbank', ?, ?, 'manual', NULL, NULL)",
            [(2, DAY, ORIGINAL, "USD"), (7, DAY, ORIGINAL, None), (9, DAY, ORIGINAL, b"")],
        )
        replay = ExactReplay(1, _statement("USD"))
        with pytest.raises(ValueError, match="text currency"):
            replay.advance(connection, batch_size=3)
        assert replay.after_id is None
        assert not replay.blockers
        assert not replay.legacy_matches
        assert not replay.candidate_matches
        replay.advance(connection, batch_size=1)
        assert replay.candidate_matches == {0: 2}
        (blocked,) = replay.advance(connection, batch_size=1)
        assert blocked.current is None
        assert replay.blockers == {"inferred_unconfirmed": 1}


@pytest.mark.parametrize("code", ["", " \t", "XXX", None])
def test_invalid_statement_cannot_silently_replay_as_rubles(code: str | None) -> None:
    rows = _statement("USD")
    if code is None:
        rows[0].account_id = None
    else:
        rows[0].currency = code
    with pytest.raises(ValueError, match="account and known currency"):
        ExactReplay(1, rows)
