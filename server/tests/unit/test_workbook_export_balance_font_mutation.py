# Copyright (c) 2026
"""
Pin the workbook-export balance colour to the sign of the envelope, not a copy of it.

Each month's balance in the exported Year sheet is drawn in one of three fonts — green
for a surplus, red for an overspend, plain when the envelope is exactly full — chosen by
comparing the balance, a whole number of kopecks, against zero. The value and geometry
tests read the figures and the column offsets, so a widening of either comparison —
``kop > 0`` relaxed to ``>= 0``, or ``kop < 0`` to ``<= 0`` — keeps every figure and every
position and shows up only as a colour: an exactly-full envelope drawn green or red when
it should be plain. Two fixtures pin that boundary through the public builder. A budget
set aside and left unspent gives an exact zero (plain) beside a surplus (green), so only
the strict positive comparison keeps the zero uncoloured; an overspend against a budget
gives an exact zero (plain) beside a deficit (red), so only the strict negative comparison
keeps the zero uncoloured. The colours are asserted against the font objects themselves
rather than a re-typed copy, so a change to the palette changes the assertion's own source
of truth. Tightening the comparisons to ``kop > 1`` or ``kop < 1`` is provably equivalent
and left unkilled: the balance is a whole kopeck count, so the smallest reachable nonzero
balance already clears either tightened bound.
"""

from openpyxl.styles import Font
from openpyxl.worksheet.worksheet import Worksheet

from monori.server.app.deps import (
    AccountResponse,
    BudgetResponse,
    CategoryResponse,
    GroupResponse,
    SnapshotResponse,
    TransactionResponse,
)
from monori.server.app.domain_types import (
    AccountType,
    CategoryGroupKind,
    TransactionSource,
)
from monori.server.app.workbook import export


def _account(record_id: int) -> AccountResponse:
    return AccountResponse(
        id=record_id,
        name="Card",
        type=AccountType.CARD,
        icon="i",
        color="#ffffff",
        currency="RUB",
        sort=0,
        archived=False,
        icon_image=None,
        opening_balance=0,
        opening_base_amount=0,
        opening_date=None,
        connection_id=None,
        bank_ref="ref",
        card_tails=[],
    )


def _group(record_id: int, name: str, kind: CategoryGroupKind) -> GroupResponse:
    return GroupResponse(id=record_id, name=name, sort=1, kind=kind)


def _category(record_id: int, group_id: int, name: str) -> CategoryResponse:
    return CategoryResponse(
        id=record_id,
        name=name,
        keywords="k",
        sort=1,
        archived=False,
        group_id=group_id,
        goal_target=None,
        goal_status=None,
        goal_target_date=None,
    )


def _transaction(record_id: int, date: str, amount: int, category_id: int) -> TransactionResponse:
    return TransactionResponse(
        id=record_id,
        date=date,
        amount=amount,
        currency="RUB",
        base_amount=amount,
        account_amount=amount,
        description="desc",
        mcc="5541",
        comment="cmt",
        source=TransactionSource.MANUAL,
        hidden=False,
        splits=[],
        bank_category="cat",
        category_id=category_id,
        account_id=1,
        transfer_id=None,
        refund_of_id=None,
        refund_ids=[],
        refund_amounts={},
    )


def _snapshot(
    transactions: list[TransactionResponse], budgets: list[BudgetResponse]
) -> SnapshotResponse:
    return SnapshotResponse(
        accounts=[_account(1)],
        groups=[
            _group(1, "Food", CategoryGroupKind.EXPENSE),
            _group(2, "Salary", CategoryGroupKind.INCOME),
        ],
        categories=[_category(10, 1, "Groceries"), _category(20, 2, "Pay")],
        transactions=transactions,
        transfers=[],
        budgets=budgets,
        connections=[],
        base_currency="RUB",
        rates=[],
        transactions_total=len(transactions),
    )


def _summary_font(year: Worksheet, month: int) -> Font:
    return year.cell(row=3, column=4 + (month - 1) * 3).font


def test_surplus_and_full_envelope_are_green_and_plain() -> None:
    """
    Colour a full envelope plain and a budget left unspent green.

    January carries nothing, so its balance is exactly zero and stays plain; February is
    budgeted and left unspent, so the envelope is in surplus and turns green. Relaxing the
    positive comparison to ``kop >= 0`` colours the January zero balance green, which is
    the change this and the deficit fixture together hold at the strict sign.
    """
    year = export.build_workbook(
        _snapshot([], [BudgetResponse(year=2024, month=2, amount=50000, category_id=10)])
    )["2024"]
    assert _summary_font(year, 1) == export.NUMBER_FONT
    assert _summary_font(year, 2) == export.POSITIVE_FONT


def test_overspent_and_full_envelope_are_red_and_plain() -> None:
    """
    Colour a full envelope plain and one spent past its budget red.

    January again carries nothing and stays plain; February is overspent against its
    budget, so its balance is negative and turns red. Relaxing the negative comparison to
    ``kop <= 0`` colours the January zero balance red.
    """
    year = export.build_workbook(
        _snapshot(
            [_transaction(1, "2024-02-05", -50000, 10)],
            [BudgetResponse(year=2024, month=2, amount=10000, category_id=10)],
        )
    )["2024"]
    assert _summary_font(year, 1) == export.NUMBER_FONT
    assert _summary_font(year, 2) == export.NEGATIVE_FONT


def test_the_three_balance_fonts_are_distinct() -> None:
    """
    Guard the two colour tests against the fonts collapsing into one another.

    If a palette edit made every balance font equal, both colour assertions above would
    pass while pinning nothing, so the three fonts are pinned apart from each other.
    """
    assert len({export.NUMBER_FONT, export.NEGATIVE_FONT, export.POSITIVE_FONT}) == 3
