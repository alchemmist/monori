# Copyright (c) 2026
from dataclasses import replace
from datetime import date, timedelta

import pytest

from monori.server.app import transfer_match
from monori.server.app.transfer_match import (
    TransferCandidate,
    TransferMatchRow,
    _transfer_buckets,
    day_number,
    find_pairs,
    has_hint,
    split_confident,
)

MAX_SCALE_DAY_NUMBER_CALLS = 50_000


def row(
    tx_id: int,
    day: int,
    amount: int,
    account: int,
    description: str = "",
) -> TransferMatchRow:
    return TransferMatchRow(
        id=tx_id,
        date=f"2026-03-{day:02d}T12:00:00",
        amount=amount,
        account_id=account,
        currency="RUB",
        description=description,
        transfer_id=None,
    )


def test_day_number_counts_calendar_days() -> None:
    assert day_number("2026-03-02T23:59:00") - day_number("2026-03-01T00:01:00") == 1
    assert day_number("2026-01-01") - day_number("2025-12-31") == 1

    assert day_number("2024-03-01") - day_number("2024-02-28") == 2


def test_day_number_is_days_since_the_unix_epoch() -> None:

    assert day_number("1970-01-01") == 0
    assert day_number("1970-01-02") == 1
    assert day_number("1969-12-31") == -1
    assert day_number("2000-01-01") == 10957

    assert day_number("0000-01-01") == -719528


def test_day_number_handles_the_1900_non_leap_century() -> None:
    assert day_number("1900-03-01") == (date(1900, 3, 1) - date(1970, 1, 1)).days
    assert day_number("1900-02-28") == (date(1900, 2, 28) - date(1970, 1, 1)).days
    assert day_number("2000-03-01") == (date(2000, 3, 1) - date(1970, 1, 1)).days


def test_pairs_opposite_amounts_on_different_accounts() -> None:
    pairs = find_pairs([row(1, 10, -5000, 1), row(2, 10, 5000, 2)])
    assert pairs == [TransferCandidate(1, 2, 5000, "RUB", 0, hint=False)]


def test_same_account_is_not_a_transfer() -> None:
    assert find_pairs([row(1, 10, -5000, 1), row(2, 10, 5000, 1)]) == []


def test_unequal_amounts_never_match() -> None:

    assert find_pairs([row(1, 10, -5000, 1), row(2, 10, 4950, 2)]) == []


def test_pairs_outside_the_window_are_dropped() -> None:
    rows = [row(1, 1, -5000, 1), row(2, 10, 5000, 2)]
    assert find_pairs(rows, max_days=5) == []
    assert len(find_pairs(rows, max_days=9)) == 1


def test_rows_already_in_a_transfer_are_skipped() -> None:
    linked_row = replace(row(1, 10, -5000, 1), transfer_id="abc")
    rows = [linked_row, row(2, 10, 5000, 2)]
    assert find_pairs(rows) == []


def test_rejected_pairs_are_not_offered_again() -> None:
    rows = [row(1, 10, -5000, 1), row(2, 10, 5000, 2)]
    assert find_pairs(rows, rejected=[(1, 2)]) == []


def test_each_transaction_is_used_at_most_once() -> None:

    rows = [row(1, 10, -5000, 1), row(2, 10, 5000, 2), row(3, 13, 5000, 3)]
    pairs = find_pairs(rows)
    assert [(p.out_tx_id, p.in_tx_id) for p in pairs] == [(1, 2)]


def test_repeated_amount_matching_is_bounded_by_the_date_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    start = date(2020, 1, 1)
    rows = []
    for index in range(2000):
        current = (start + timedelta(days=index)).isoformat()
        rows.append(TransferMatchRow(index * 2 + 1, current, -5000, 1, "RUB"))
        rows.append(TransferMatchRow(index * 2 + 2, current, 5000, 2, "RUB"))

    calls = 0
    original_day_number = transfer_match.day_number

    def counted_day_number(date_iso: str) -> int:
        nonlocal calls
        calls += 1
        return original_day_number(date_iso)

    monkeypatch.setattr(transfer_match, "day_number", counted_day_number)
    pairs = find_pairs(rows, max_days=5)

    assert len(pairs) == 2000
    assert len({pair.out_tx_id for pair in pairs}) == len(pairs)
    assert len({pair.in_tx_id for pair in pairs}) == len(pairs)
    assert calls <= MAX_SCALE_DAY_NUMBER_CALLS


def _reference_find_pairs(
    rows: list[TransferMatchRow],
    max_days: int,
) -> list[TransferCandidate]:
    candidates = []
    for out_row in rows:
        if out_row.amount >= 0 or out_row.transfer_id:
            continue
        for in_row in rows:
            if in_row.amount != -out_row.amount or in_row.transfer_id:
                continue
            if out_row.currency != in_row.currency:
                continue
            if out_row.account_id == in_row.account_id:
                continue
            days = abs(day_number(in_row.date) - day_number(out_row.date))
            if days > max_days:
                continue
            out_hint = has_hint(out_row.description)
            in_hint = has_hint(in_row.description)
            silent = in_row if out_hint else out_row
            candidates.append(
                TransferCandidate(
                    out_row.id,
                    in_row.id,
                    -out_row.amount,
                    out_row.currency,
                    days,
                    out_hint or in_hint,
                    out_hint != in_hint and bool(silent.description.strip()),
                )
            )
    candidates.sort(
        key=lambda candidate: (
            candidate.days,
            candidate.mismatch,
            not candidate.hint,
            candidate.out_tx_id,
            candidate.in_tx_id,
        )
    )
    used = set()
    result = []
    for candidate in candidates:
        if candidate.out_tx_id in used or candidate.in_tx_id in used:
            continue
        used.update((candidate.out_tx_id, candidate.in_tx_id))
        result.append(candidate)
    return result


def test_optimized_matching_matches_the_quadratic_reference() -> None:
    rows = [
        TransferMatchRow(
            id=index + 1,
            date=(date(2026, 1, 1) + timedelta(days=(index * 7) % 13)).isoformat(),
            amount=(-1 if index % 2 == 0 else 1) * (1000 + (index % 3) * 500),
            account_id=index % 4,
            currency="GEL" if index % 5 == 0 else "RUB",
            description="Transfer" if index % 5 == 0 else "",
        )
        for index in range(36)
    ]

    assert find_pairs(rows, max_days=3) == _reference_find_pairs(rows, max_days=3)


def test_a_transfer_sounding_description_breaks_the_tie() -> None:
    rows = [
        row(1, 10, -5000, 1),
        row(2, 10, 5000, 2),
        row(3, 10, 5000, 3, description="Transfer between own accounts"),
    ]
    pairs = find_pairs(rows)
    assert [(p.out_tx_id, p.in_tx_id) for p in pairs] == [(1, 3)]
    assert pairs[0].hint is True


def test_matching_does_not_depend_on_row_order() -> None:
    rows = [row(1, 10, -5000, 1), row(2, 11, 5000, 2), row(3, 10, 5000, 3)]
    assert find_pairs(rows) == find_pairs(list(reversed(rows)))


def test_has_hint_is_case_insensitive() -> None:
    assert has_hint("SBP TRANSFER")
    assert has_hint("Transfer to savings")
    assert not has_hint("Lenta groceries")


def test_split_confident_separates_by_distance() -> None:
    pairs = [
        TransferCandidate(1, 2, 1, "RUB", 0, hint=False),
        TransferCandidate(3, 4, 1, "RUB", 1, hint=False),
        TransferCandidate(5, 6, 1, "RUB", 4, hint=False),
    ]
    auto, suggested = split_confident(pairs, auto_days=1)
    assert auto == pairs[:2]
    assert suggested == pairs[2:]


def test_a_purchase_matching_a_transfer_leg_is_never_merged_on_its_own() -> None:
    """
    A transfer's inflow whose true outflow sits on the same account (and so can.

    never pair) must not swallow an unrelated purchase that happens to match the.
    amount — one leg saying "transfer" while the other names a merchant is a
    question for the user, not a merge.
    """
    rows = [
        row(1, 10, -100000, 1, description="IP Elyan A.Kh"),
        row(2, 10, 100000, 2, description="Between own accounts"),
    ]
    pairs = find_pairs(rows)
    assert len(pairs) == 1
    assert pairs[0].mismatch is True
    auto, suggested = split_confident(pairs)
    assert auto == []
    assert suggested == pairs


def test_a_hinted_leg_with_a_silent_partner_still_merges() -> None:

    rows = [
        row(1, 10, -100000, 1, description=""),
        row(2, 10, 100000, 2, description="Transfer between own accounts"),
    ]
    pairs = find_pairs(rows)
    assert pairs[0].mismatch is False
    auto, suggested = split_confident(pairs)
    assert auto == pairs
    assert suggested == []


def test_both_legs_hinted_beat_a_mismatched_pair_at_the_same_distance() -> None:
    rows = [
        row(1, 10, -100000, 1, description="Transfer SBP"),
        row(2, 10, -100000, 2, description="Restaurant U Luky"),
        row(3, 10, 100000, 3, description="Top up. Transfer between own accounts"),
    ]
    pairs = find_pairs(rows)
    assert [(p.out_tx_id, p.in_tx_id) for p in pairs] == [(1, 3)]
    assert pairs[0].mismatch is False


def test_two_silent_legs_still_merge_by_amount_and_day() -> None:
    rows = [row(1, 10, -5000, 1), row(2, 10, 5000, 2)]
    auto, suggested = split_confident(find_pairs(rows))
    assert len(auto) == 1
    assert suggested == []


def test_equal_amounts_in_different_currencies_do_not_match() -> None:
    outgoing = replace(row(1, 10, -5000, 1), currency="USD")
    incoming = replace(row(2, 10, 5000, 2), currency="GEL")
    assert find_pairs([outgoing, incoming]) == []


def test_day_number_handles_year_zero_after_the_march_shift() -> None:
    year_one = (date(1, 1, 1) - date(1970, 1, 1)).days
    assert day_number("0001-01-01") == year_one
    assert day_number("0000-12-31") == year_one - 1
    assert day_number("0001-01-01") - day_number("0000-12-31") == 1


def test_bucket_keeps_the_nonzero_amount_and_drops_the_zero_amount() -> None:
    outs, ins = _transfer_buckets([row(1, 10, 1, 1)])
    assert outs == {}
    assert {amount: [r.id for r in rows] for amount, rows in ins.items()} == {("RUB", 1): [1]}

    outs, ins = _transfer_buckets([row(1, 10, 0, 1)])
    assert (outs, ins) == ({}, {})


def test_each_amount_sign_lands_in_its_own_bucket() -> None:
    """
    A lone debit must sit in `outs` and a lone credit in `ins`, not either way round.

    The cases above pair a debit with a credit, where swapping the two buckets still finds a
    match, and the zero-amount row is dropped by the guard above the split, so it cannot show
    which side an amount belongs to. Only an unpaired row says that: filed into the wrong
    bucket it has no counterparty to meet, and the pairing comes back empty.
    """
    outs, ins = _transfer_buckets([row(7, 10, -5000, 1), row(8, 11, 7000, 2)])
    assert {amount: [r.id for r in rows] for amount, rows in outs.items()} == {("RUB", 5000): [7]}
    assert {amount: [r.id for r in rows] for amount, rows in ins.items()} == {("RUB", 7000): [8]}


def test_a_zero_amount_row_does_not_stop_later_rows_from_pairing() -> None:
    rows = [row(1, 10, -5000, 1), row(2, 10, 0, 3), row(3, 11, 5000, 2)]
    pairs = find_pairs(rows)
    assert [(p.out_tx_id, p.in_tx_id) for p in pairs] == [(1, 3)]


def test_mismatch_only_reads_the_leg_without_a_transfer_hint() -> None:
    rows = [
        row(1, 10, -100000, 1, description="Transfer between own accounts"),
        row(2, 10, 100000, 2, description="   "),
    ]
    pairs = find_pairs(rows)
    assert len(pairs) == 1
    assert pairs[0].hint is True
    assert pairs[0].mismatch is False
