# Copyright (c) 2026
"""
Pin workbook-export geometry that the value-only round-trip test leaves open.

The existing round-trip/export tests assert cell *values* but never the year-sheet
column geometry (per-month triple offsets, the Total/Average columns, merged month
bands), the frozen panes, the column widths, or several Transactions columns that
only ever hold a placeholder. Surviving mutants flip exactly those: they shift the
month stride, drop the last month, retarget Total/Average, blank a placeholder
column, widen the label column, or freeze at the wrong cell.
"""

from openpyxl.worksheet.worksheet import Worksheet

from monori.server.app.deps import (
    AccountResponse,
    BudgetResponse,
    CategoryResponse,
    GroupResponse,
    SnapshotResponse,
    SplitResponse,
    TransactionResponse,
)
from monori.server.app.domain_types import (
    AccountType,
    CategoryGroupKind,
    TransactionSource,
)
from monori.server.app.workbook import export, spec


def _account(record_id: int, name: str, currency: str) -> AccountResponse:
    return AccountResponse(
        id=record_id,
        name=name,
        type=AccountType.CARD,
        icon="i",
        color="#ffffff",
        currency=currency,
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


def _transaction(
    record_id: int,
    date: str,
    amount: int,
    category_id: int | None,
    account_id: int = 1,
) -> TransactionResponse:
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
        account_id=account_id,
        transfer_id=None,
        refund_of_id=None,
        refund_ids=[],
        refund_amounts={},
    )


def _snapshot() -> SnapshotResponse:
    split = TransactionResponse(
        id=7,
        date="2024-03-20",
        amount=60000,
        currency="RUB",
        base_amount=60000,
        account_amount=60000,
        description="split",
        mcc="5541",
        comment="contcmt",
        source=TransactionSource.MANUAL,
        hidden=False,
        splits=[
            SplitResponse(id=71, amount=20000, comment="pc1", category_id=20),
            SplitResponse(id=72, amount=10000, comment="pc2", category_id=10),
        ],
        bank_category="cat",
        category_id=None,
        account_id=1,
        transfer_id="TR-7",
        refund_of_id=None,
        refund_ids=[],
        refund_amounts={},
    )
    return SnapshotResponse(
        accounts=[_account(1, "Card", "RUB"), _account(99, "Unknown", "RUB")],
        groups=[
            _group(1, "Food", CategoryGroupKind.EXPENSE),
            _group(2, "Salary", CategoryGroupKind.INCOME),
            _group(3, "Savings", CategoryGroupKind.GOAL),
        ],
        categories=[
            _category(10, 1, "Groceries"),
            _category(20, 2, "Pay"),
            _category(30, 3, "Buffer"),
        ],
        transactions=[
            _transaction(1, "2024-03-05", -50000, 10),
            _transaction(2, "2024-03-06", -500000, 20),
            _transaction(3, "2024-04-02T08:30:00", 20000, 10),
            _transaction(4, "2024-03-07", 30000, 10),
            _transaction(6, "2024-03-10", 5000, 30),
            _transaction(9, "2024-05-01", 7777, None, account_id=99),
            split,
        ],
        transfers=[],
        budgets=[
            BudgetResponse(year=2024, month=3, amount=9900, category_id=10),
            BudgetResponse(year=2024, month=3, amount=5000, category_id=30),
        ],
        connections=[],
        base_currency="RUB",
        rates=[],
        transactions_total=7,
    )


def _widths(ws: Worksheet) -> dict[str, float]:
    return {letter: dim.width for letter, dim in ws.column_dimensions.items()}


def test_year_sheet_labels_all_twelve_months_at_the_three_column_stride() -> None:
    year = export.build_workbook(_snapshot())["2024"]
    for index, month in enumerate(spec.MONTHS):
        assert year.cell(row=1, column=2 + index * 3).value == month


def test_year_sheet_repeats_the_triple_column_labels_under_every_month() -> None:
    year = export.build_workbook(_snapshot())["2024"]
    for index in range(12):
        base = 2 + index * 3
        assert [year.cell(row=2, column=base + off).value for off in range(3)] == list(
            spec.MONTH_COLS
        )


def test_year_sheet_places_total_and_average_after_the_twelfth_month() -> None:
    year = export.build_workbook(_snapshot())["2024"]
    assert year.cell(row=1, column=38).value == "Total"
    assert year.cell(row=1, column=39).value == "Average"
    assert year.cell(row=1, column=40).value is None
    assert year.cell(row=1, column=37).value is None


def test_year_sheet_merges_one_band_per_month_and_none_over_the_totals() -> None:
    year = export.build_workbook(_snapshot())["2024"]
    merged = {str(rng) for rng in year.merged_cells.ranges}
    expected = {
        f"{start}1:{end}1"
        for start, end in (
            ("B", "D"),
            ("E", "G"),
            ("H", "J"),
            ("K", "M"),
            ("N", "P"),
            ("Q", "S"),
            ("T", "V"),
            ("W", "Y"),
            ("Z", "AB"),
            ("AC", "AE"),
            ("AF", "AH"),
            ("AI", "AK"),
        )
    }
    assert merged == expected
    assert "AL1:AN1" not in merged


def test_year_sheet_freezes_below_both_header_rows_and_left_of_the_months() -> None:
    year = export.build_workbook(_snapshot())["2024"]
    assert year.freeze_panes == "B3"


def test_year_sheet_column_widths_cover_label_and_every_month_column() -> None:
    year = export.build_workbook(_snapshot())["2024"]
    widths = _widths(year)
    expected = {"A", *"BCDEFGHIJKLMNOPQRSTUVWXYZ", "AA", "AB", "AC", "AD"}
    expected |= {"AE", "AF", "AG", "AH", "AI", "AJ", "AK", "AL", "AM"}
    assert set(widths) == expected
    assert widths["A"] == 24.0
    assert all(widths[letter] == 11.0 for letter in widths if letter != "A")


def test_category_rows_fill_every_month_cell_including_zero_budgets() -> None:
    year = export.build_workbook(_snapshot())["2024"]
    assert year.cell(row=5, column=1).value == "Groceries"
    for column in range(2, 40):
        assert year.cell(row=5, column=column).value is not None
    assert year.cell(row=5, column=2).value == 0.0


def test_month_summary_balance_carry_forward_across_spend_free_months() -> None:
    year = export.build_workbook(_snapshot())["2024"]
    assert year.cell(row=3, column=10).value == -1.0
    assert year.cell(row=3, column=13).value == 199.0
    assert year.cell(row=3, column=16).value == 199.0
    assert year.cell(row=3, column=19).value == 199.0


def test_transactions_rows_pin_the_placeholder_and_identity_columns() -> None:
    sheet = export.build_workbook(_snapshot())["Transactions"]
    for row in range(2, sheet.max_row + 1):
        assert sheet.cell(row=row, column=4).value == ""
        assert sheet.cell(row=row, column=9).value == "RUB"
        assert sheet.cell(row=row, column=10).value == ""
        assert sheet.cell(row=row, column=11).value == "cat"
        assert sheet.cell(row=row, column=12).value == "5541"
    assert sheet.cell(row=2, column=13).value == "desc"
    assert sheet.cell(row=8, column=13).value == "split"
    assert sheet.cell(row=8, column=16).value == "Card"


def test_dashdata_sheet_freezes_below_its_header() -> None:
    dash = export.build_workbook(_snapshot())["DashData"]
    assert dash.freeze_panes == "A2"


def test_year_sheet_group_bands_carry_the_kind_glyph_and_name() -> None:
    year = export.build_workbook(_snapshot())["2024"]
    assert year.cell(row=4, column=1).value == spec.GLYPH_OUT + "Food"
    assert year.cell(row=7, column=1).value == spec.GLYPH_IN + "Salary"
    assert year.cell(row=10, column=1).value == spec.GLYPH_OUT + "Savings"


def test_month_summary_row_carries_per_month_balance_across_the_full_year() -> None:
    year = export.build_workbook(_snapshot())["2024"]
    assert year.cell(row=3, column=1).value == "Month Summary"
    assert year.cell(row=3, column=2).value is not None
    assert year.cell(row=3, column=38).value == -100.0
    assert year.cell(row=3, column=39).value == -8.33
