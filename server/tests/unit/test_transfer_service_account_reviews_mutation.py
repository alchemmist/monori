# Copyright (c) 2026
"""Pin down same-day hinted pair review detection in the transfer service."""

from monori.server.app import transfer_service as service
from monori.server.app.transfer_match import TransferCandidate, TransferMatchRow

HINT = "transfer between own accounts"
PLAIN_DAY = "2026-03-10"


def row(
    tx_id: int,
    amount: int,
    *,
    account_id: int = 11,
    date: str = "2026-03-10T09:00:00",
    description: str = HINT,
) -> TransferMatchRow:
    return TransferMatchRow(
        id=tx_id,
        date=date,
        amount=amount,
        account_id=account_id,
        description=description,
    )


def test_review_pairs_hinted_same_day_rows() -> None:
    reviews = service._account_reviews(
        [row(1, -5000, description=HINT), row(2, 5000, date="2026-03-10T18:30:00")],
        used=set(),
        rejected=set(),
    )
    assert reviews == [TransferCandidate(1, 2, 5000, 0, hint=True)]


def test_review_ignores_rows_without_hint_or_amount_or_unused() -> None:
    assert service._account_reviews(
        [row(1, -5000, description="groceries"), row(2, 5000)], used=set(), rejected=set()
    ) == []
    assert service._account_reviews(
        [row(1, 0), row(2, 0, date="2026-03-20")], used=set(), rejected=set()
    ) == []
    assert service._account_reviews([row(1, -5000), row(2, 5000)], used={1}, rejected=set()) == []


def test_review_requires_exactly_two_rows_per_group() -> None:
    three = [row(1, -5000), row(2, 5000, date="2026-03-10T12:00:00"), row(3, -5000, date="2026-03-10T15:00")]
    assert service._account_reviews(three, used=set(), rejected=set()) == []
    assert service._account_reviews([row(1, -5000)], used=set(), rejected=set()) == []


def test_review_keeps_scanning_after_an_odd_group() -> None:
    # An odd-sized group must not stop the scan: later groups still get reviewed.
    reviews = service._account_reviews(
        [
            row(7, 100),
            row(8, 100, date="2026-03-10T10:00:00"),
            row(9, 100, date="2026-03-10T11:00:00"),
            row(1, -5000),
            row(2, 5000, date="2026-03-10T12:00:00"),
        ],
        used=set(),
        rejected=set(),
    )
    assert reviews == [TransferCandidate(1, 2, 5000, 0, hint=True)]


def test_review_groups_by_day_only_for_plain_day_strings() -> None:
    # A plain day string and an ISO timestamp of the same calendar day are the
    # same deposit day, so the pair is grouped and reviewed.
    reviews = service._account_reviews(
        [row(1, -5000, date=PLAIN_DAY), row(2, 5000, date="2026-03-10T12:00:00")],
        used=set(),
        rejected=set(),
    )
    assert reviews == [TransferCandidate(1, 2, 5000, 0, hint=True)]
    # A different calendar day is never grouped with the pair above.
    assert service._account_reviews(
        [row(1, -5000, date=PLAIN_DAY), row(2, 5000, date="2026-03-11T00:01:00")],
        used=set(),
        rejected=set(),
    ) == []


def test_review_groups_split_by_account_and_amount() -> None:
    reviews = service._account_reviews(
        [
            row(1, -5000, account_id=11),
            row(2, 5000, account_id=11, date="2026-03-10T12:00:00"),
            row(3, -7000, account_id=12, description=HINT),
            row(4, 7000, account_id=12, date="2026-03-10T12:00:00"),
        ],
        used=set(),
        rejected=set(),
    )
    assert sorted(reviews, key=lambda c: c.out_tx_id) == [
        TransferCandidate(1, 2, 5000, 0, hint=True),
        TransferCandidate(3, 4, 7000, 0, hint=True),
    ]


def test_review_orders_legs_by_amount_sign() -> None:
    # The incoming leg is listed first in the ledger; sorting by amount must
    # still name the negative row as the outgoing leg.
    reviews = service._account_reviews(
        [row(5, 9000), row(6, -9000, date="2026-03-10T12:00:00")],
        used=set(),
        rejected=set(),
    )
    assert reviews == [TransferCandidate(6, 5, 9000, 0, hint=True)]


def test_review_skips_same_sign_pairs() -> None:
    assert (
        service._account_reviews(
            [row(1, -5000), row(2, -5000, date="2026-03-10T12:00:00")],
            used=set(),
            rejected=set(),
        )
        == []
    )


def test_review_skips_rejected_pairs() -> None:
    rows = [row(1, -5000), row(2, 5000)]
    assert service._account_reviews(rows, used=set(), rejected={(1, 2)}) == []
    assert service._account_reviews(rows, used=set(), rejected={(7, 8)}) == [
        TransferCandidate(1, 2, 5000, 0, hint=True)
    ]


def test_review_uses_only_unused_rows_even_when_partner_is_used() -> None:
    # If one leg was consumed by a confident match the leftover row cannot form
    # a review pair, no matter what the other leg looks like.
    assert (
        service._account_reviews(
            [row(1, -5000), row(2, 5000), row(3, -5000, date="2026-03-20")],
            used={2},
            rejected=set(),
        )
        == []
    )
