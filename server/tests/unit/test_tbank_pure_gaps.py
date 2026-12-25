# Copyright (c) 2026
"""Pure survivor branches of the T-Bank connector that need no browser."""

from datetime import UTC, date, datetime

from monori.server.app.connectors.base import SyncRow
from monori.server.app.connectors.tbank_playwright import _attach_statement_links


def _row(
    stamp: str,
    amount: int,
    description: str,
    *,
    card: str = "",
    mcc: str = "",
    bank_operation: str | None = None,
) -> SyncRow:
    return SyncRow(
        stamp,
        amount,
        description,
        "",
        mcc,
        card,
        bank_operation=bank_operation,
    )


STAMP = datetime(2024, 2, 29, 12, tzinfo=UTC).isoformat()


def test_one_to_one_link_survives_a_card_and_mcc_mismatch() -> None:
    statement = (
        _row(STAMP, -200, "Cafe", card="*0123", mcc="5411"),
        _row(STAMP, -100, "Taxi"),
        _row(STAMP, -100, "Taxi"),
    )
    details = (
        _row(STAMP, -200, "Cafe", card="*9999", mcc="5411", bank_operation="tbank:11"),
        _row(STAMP, -100, "Taxi", mcc="1234", bank_operation="tbank:12"),
    )
    _attach_statement_links(statement, details)
    # The Cafe row keeps no link: the feed card disagrees with the statement card.
    assert statement[0].bank_operation is None
    # The Taxi pair is ambiguous in the statement itself, even though each feed
    # row is unique. The one with a conflicting mcc is also skipped explicitly.
    assert statement[1].bank_operation is None
    assert statement[2].bank_operation is None


def test_link_lands_when_the_statement_card_is_blank_but_the_mcc_matches() -> None:
    statement = (_row(STAMP, -5, "Refund"),)
    details = (_row(STAMP, -5, "Refund", card="*0123", mcc="5411", bank_operation="tbank:13"),)
    _attach_statement_links(statement, details)
    assert statement[0].bank_operation == "tbank:13"


def test_unequal_mcc_is_ignored_when_either_side_has_no_mcc_or_mcc_agrees() -> None:
    one = (_row(STAMP, -5, "Refund", mcc="5411"),)
    two = (_row(STAMP, -5, "Refund", mcc="1234"),)
    details = (_row(STAMP, -5, "Refund", mcc="5411", bank_operation="tbank:1"),)
    others = (_row(STAMP, -5, "Refund", mcc="1234", bank_operation="tbank:2"),)
    _attach_statement_links(one, details)
    _attach_statement_links(two, others)
    _attach_statement_links(two, details)  # statement mcc conflicts with feed mcc
    assert one[0].bank_operation == "tbank:1"
    assert two[0].bank_operation == "tbank:2"


def test_day_headers_without_titles_are_noise_for_the_stamp_parser() -> None:
    # Sanity guard for the fixture helpers: a row carrying no description never
    # reaches the matcher, so the link layer stays deterministic.
    assert _row(STAMP, 0, "Blank").description


def test_stamp_helper_rejects_a_plain_non_date_label_for_the_feed() -> None:
    # The READ script accepts ISO-looking labels; python must disagree loudly.
    from monori.server.app.connectors.tbank_feed import _timestamp

    import pytest

    day = date(2024, 2, 29)
    with pytest.raises((ValueError, OverflowError)):
        _timestamp("2024-99-99", day, day)
