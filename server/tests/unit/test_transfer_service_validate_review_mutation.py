# Copyright (c) 2026
"""Cover the review-time guard checks of transfer linking."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest

from monori.server.app import transfer_service as service


@pytest.fixture
def ledger() -> Iterator[sqlite3.Connection]:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    schema = Path(service.__file__).resolve().parent.parent / "schema.sql"
    c.executescript(schema.read_text())
    c.execute(
        "INSERT INTO users (id, email, email_canonical, password_hash, created_at)"
        " VALUES (1, 'one@example.com', 'one@example.com', 'hash', '2026-01-01')"
    )
    c.executemany(
        "INSERT INTO accounts (id, user_id, name, archived) VALUES (?, 1, ?, ?)",
        [(11, "Checking", 0), (12, "Savings", 0), (13, "Old name", 1)],
    )
    try:
        yield c
    finally:
        c.close()


def link(out_id: int = 101, in_id: int = 102, **overrides: object) -> service.LinkRequest:
    return service.LinkRequest(out_id, in_id, **overrides)  # type: ignore[arg-type]


def test_without_saved_review_a_unchanged_pair_passes(ledger: sqlite3.Connection) -> None:
    service._validate_review(ledger, 1, link(), current=(11, 12), targets=(11, 12))


def test_saved_review_with_matching_state_passes(ledger: sqlite3.Connection) -> None:
    service._validate_review(
        ledger,
        1,
        link(original_accounts=(11, 12), account_names=("Checking", "Savings")),
        current=(11, 12),
        targets=(11, 12),
    )


def test_saved_review_still_checks_names_when_accounts_are_unchanged(
    ledger: sqlite3.Connection,
) -> None:
    # original_accounts matches current, but the reviewed names do not: the
    # pair must be re-reviewed even though the account ids never moved.
    with pytest.raises(service.LinkError) as info:
        service._validate_review(
            ledger,
            1,
            link(original_accounts=(11, 12), account_names=("Checking", "Changed")),
            current=(11, 12),
            targets=(11, 12),
        )
    assert str(info.value) == "unknown, renamed or archived account; review the pair again"


def test_changed_accounts_require_review_even_for_the_same_names(
    ledger: sqlite3.Connection,
) -> None:
    # The legs moved accounts since the review; exact message tells the user
    # to review the pair again before the move is applied.
    with pytest.raises(service.LinkError) as info:
        service._validate_review(
            ledger,
            1,
            link(original_accounts=(11, 13), account_names=("Checking", "Savings")),
            current=(11, 12),
            targets=(11, 12),
        )
    assert str(info.value) == "transaction accounts changed; review the pair again"


def test_saved_names_without_original_accounts_require_review(
    ledger: sqlite3.Connection,
) -> None:
    with pytest.raises(service.LinkError) as info:
        service._validate_review(
            ledger,
            1,
            link(account_names=("Checking", "Savings")),
            current=(11, 12),
            targets=(11, 12),
        )
    assert str(info.value) == "transaction accounts changed; review the pair again"


def test_review_rejects_renamed_archived_accounts(ledger: sqlite3.Connection) -> None:
    # The archived account id is a valid previous owner, but its current name
    # no longer matches the reviewed name.
    with pytest.raises(service.LinkError):
        service._validate_review(
            ledger,
            1,
            link(original_accounts=(11, 13), account_names=("Checking", "Savings")),
            current=(11, 12),
            targets=(11, 13),
        )


def test_review_keeps_a_previously_archived_leg(ledger: sqlite3.Connection) -> None:
    # Keeping a leg on its own archived account is fine: id=? matches the
    # previous owner and the reviewed name still matches the account.
    service._validate_review(
        ledger,
        1,
        link(original_accounts=(12, 13), account_names=("Checking", "Old name")),
        current=(12, 13),
        targets=(11, 13),
    )


def test_review_names_must_come_in_pairs(ledger: sqlite3.Connection) -> None:
    with pytest.raises(ValueError, match="zip"):
        service._validate_review(
            ledger,
            1,
            link(original_accounts=(11, 12), account_names=("Checking",)),
            current=(11, 12),
            targets=(11, 12),
        )
    with pytest.raises(ValueError, match="zip"):
        service._validate_review(
            ledger,
            1,
            link(original_accounts=(11, 12), account_names=("Checking", "Savings", "Cash")),
            current=(11, 12),
            targets=(11, 12),
        )
