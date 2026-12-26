# Copyright (c) 2026
"""Mutation-focused tests for the public workbook export builders."""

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
    """Build a fully populated account response."""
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
    """Build a category group response."""
    return GroupResponse(id=record_id, name=name, sort=1, kind=kind)


def _category(record_id: int, group_id: int, name: str) -> CategoryResponse:
    """Build a category response with no goal metadata."""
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
    """Build a plain transaction response for the given category and account."""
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


def _split_transaction() -> TransactionResponse:
    """Build a transfer-linked container split across an income and an expense category."""
    return TransactionResponse(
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


def _snapshot() -> SnapshotResponse:
    """Build a snapshot whose year sheet exercises positive, negative and zero balances."""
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
            _split_transaction(),
            _transaction(9, "2024-05-01", 7777, None, account_id=99),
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


def test_build_workbook_creates_expected_sheet_sequence() -> None:
    workbook = export.build_workbook(_snapshot())
    assert workbook.sheetnames == ["Categories", "Transactions", "2024", "DashData"]


def test_categories_sheet_labels_and_freezes_header() -> None:
    food = spec.group_display("Food", CategoryGroupKind.EXPENSE)
    salary = spec.group_display("Salary", CategoryGroupKind.INCOME)
    categories = export.build_workbook(_snapshot())["Categories"]
    assert [categories.cell(row=1, column=c).value for c in range(1, 5)] == spec.CATEGORY_HEADERS
    assert categories.cell(row=2, column=2).value == food
    assert categories.cell(row=2, column=3).value == "Groceries"
    assert categories.cell(row=2, column=4).value == "k"
    assert categories.cell(row=3, column=2).value == salary
    assert categories.freeze_panes == "A2"


def test_transactions_sheet_maps_date_amount_currency_and_identity() -> None:
    sheet = export.build_workbook(_snapshot())["Transactions"]
    assert [sheet.cell(row=1, column=c).value for c in range(1, 4)] == spec.TRANSACTION_HEADERS[:3]
    assert sheet.cell(row=2, column=1).value == "05.03.2024 00:00:00"
    assert sheet.cell(row=2, column=2).value == "05.03.2024"
    assert sheet.cell(row=2, column=3).value == "05.03.2024"
    assert sheet.cell(row=2, column=5).value == "OK"
    amount_cell = sheet.cell(row=2, column=6)
    assert amount_cell.value == -500.0
    assert amount_cell.number_format == spec.MONEY_FORMAT
    assert sheet.cell(row=2, column=7).value == "RUB"
    assert sheet.cell(row=2, column=8).value == "-500.00 \u20bd"
    assert sheet.cell(row=2, column=14).value == "Food"
    assert sheet.cell(row=2, column=15).value == "Groceries"
    assert sheet.cell(row=2, column=16).value == "Card"
    assert sheet.freeze_panes == "A2"


def test_transactions_sheet_formats_income_and_defaults_missing_identity() -> None:
    sheet = export.build_workbook(_snapshot())["Transactions"]
    assert sheet.cell(row=3, column=6).value == -5000.0
    assert sheet.cell(row=3, column=8).value == "-5000.00 \u20bd"
    assert sheet.cell(row=3, column=15).value == "Pay"
    assert sheet.cell(row=4, column=1).value == "02.04.2024 08:30:00"
    assert sheet.cell(row=4, column=2).value == "02.04.2024"
    assert sheet.cell(row=9, column=6).value == 77.77
    assert sheet.cell(row=9, column=16).value == "Unknown"
    assert sheet.cell(row=9, column=14).value == ""
    assert sheet.cell(row=9, column=15).value == ""


def test_transactions_sheet_splits_transfer_container_into_category_rows() -> None:
    sheet = export.build_workbook(_snapshot())["Transactions"]
    assert sheet.cell(row=7, column=6).value == 200.0
    assert sheet.cell(row=7, column=14).value == "Salary"
    assert sheet.cell(row=7, column=15).value == "Pay"
    assert sheet.cell(row=7, column=17).value == "pc1"
    assert sheet.cell(row=8, column=6).value == 100.0
    assert sheet.cell(row=8, column=14).value == "Food"
    assert sheet.cell(row=8, column=15).value == "Groceries"
    assert sheet.cell(row=8, column=17).value == "pc2"


def test_categories_sheet_group_section_lists_display_sort_and_type() -> None:
    food = spec.group_display("Food", CategoryGroupKind.EXPENSE)
    salary = spec.group_display("Salary", CategoryGroupKind.INCOME)
    categories = export.build_workbook(_snapshot())["Categories"]
    assert [categories.cell(row=6, column=c).value for c in range(1, 4)] == spec.GROUP_HEADERS
    assert categories.cell(row=7, column=1).value == food
    assert categories.cell(row=7, column=2).value == 1
    assert categories.cell(row=7, column=3).value == spec.group_type(CategoryGroupKind.EXPENSE)
    assert categories.cell(row=8, column=1).value == salary
    assert categories.cell(row=8, column=3).value == spec.group_type(CategoryGroupKind.INCOME)


def test_year_sheet_signs_activity_and_colors_running_balance() -> None:
    year = export.build_workbook(_snapshot())["2024"]
    grocery_row = next(r for r in range(4, 12) if year.cell(row=r, column=1).value == "Groceries")
    pay_row = next(r for r in range(4, 12) if year.cell(row=r, column=1).value == "Pay")
    buffer_row = next(r for r in range(4, 12) if year.cell(row=r, column=1).value == "Buffer")

    assert year.cell(row=grocery_row, column=8).value == 99.0
    assert year.cell(row=grocery_row, column=9).value == 100.0
    assert year.cell(row=grocery_row, column=10).value == -1.0
    assert year.cell(row=grocery_row, column=10).font.color.rgb == export.NEGATIVE_FONT.color.rgb

    assert year.cell(row=grocery_row, column=12).value == -200.0
    assert year.cell(row=grocery_row, column=13).value == 199.0
    assert year.cell(row=grocery_row, column=13).font.color.rgb == export.POSITIVE_FONT.color.rgb

    assert year.cell(row=pay_row, column=9).value == -4800.0
    assert year.cell(row=pay_row, column=10).value == 4800.0
    assert year.cell(row=pay_row, column=10).font.color.rgb == export.POSITIVE_FONT.color.rgb

    assert year.cell(row=buffer_row, column=8).value == 50.0
    assert year.cell(row=buffer_row, column=9).value == 50.0
    assert year.cell(row=buffer_row, column=10).value == 0.0
    assert year.cell(row=buffer_row, column=10).font.color.rgb == export.NUMBER_FONT.color.rgb

    assert year.freeze_panes == "B3"


def test_year_sheet_month_totals_and_average_use_accumulated_activity() -> None:
    year = export.build_workbook(_snapshot())["2024"]
    grocery_row = next(r for r in range(4, 12) if year.cell(row=r, column=1).value == "Groceries")
    pay_row = next(r for r in range(4, 12) if year.cell(row=r, column=1).value == "Pay")
    assert year.cell(row=grocery_row, column=38).value == -100.0
    assert year.cell(row=grocery_row, column=39).value == -8.33
    assert year.cell(row=pay_row, column=38).value == -4800.0
    assert year.cell(row=pay_row, column=39).value == -400.0


def test_year_summary_row_uses_month_totals_and_balances() -> None:
    year = export.build_workbook(_snapshot())["2024"]
    assert year.cell(row=3, column=1).value == "Month Summary"
    assert year.cell(row=3, column=8).value == 99.0
    assert year.cell(row=3, column=9).value == 100.0
    assert year.cell(row=3, column=10).value == -1.0
    assert year.cell(row=3, column=38).value == -100.0
    assert year.cell(row=3, column=39).value == -8.33


def test_dashdata_sheet_reports_income_expense_ratio_and_cumulative() -> None:
    sheet = export.build_workbook(_snapshot())["DashData"]
    assert [sheet.cell(row=1, column=c).value for c in range(1, 6)] == spec.DASH_HEADERS
    assert sheet.cell(row=2, column=1).value == "2024-03"
    assert sheet.cell(row=2, column=2).value == -5000.0
    assert sheet.cell(row=2, column=3).value == 150.0
    assert sheet.cell(row=2, column=4).value == -0.03
    assert sheet.cell(row=2, column=5).value == -5150.0
    assert sheet.cell(row=3, column=1).value == "2024-04"
    assert sheet.cell(row=3, column=2).value == 0.0
    assert sheet.cell(row=3, column=3).value == -200.0
    assert sheet.cell(row=3, column=4).value == ""
    assert sheet.cell(row=3, column=5).value == -4950.0


def test_dashdata_category_year_totals_use_split_activity() -> None:
    sheet = export.build_workbook(_snapshot())["DashData"]
    assert sheet.cell(row=5, column=1).value == "Category"
    assert sheet.cell(row=5, column=2).value == 2024
    assert sheet.cell(row=6, column=1).value == "Groceries"
    assert sheet.cell(row=6, column=2).value == 100.0
    assert sheet.cell(row=7, column=1).value == "Pay"
    assert sheet.cell(row=7, column=2).value == -4800.0
    assert sheet.cell(row=8, column=1).value == "Buffer"
    assert sheet.cell(row=8, column=2).value == 50.0


def test_workbook_bytes_returns_xlsx_container() -> None:
    payload = export.workbook_bytes(_snapshot())
    assert payload[:2] == b"PK"
    assert len(payload) > 1000


def test_transaction_currency_overrides_account_without_changing_report_units() -> None:
    snapshot = _snapshot()
    transaction = snapshot.transactions[0]
    transaction.currency = "USD"
    transaction.base_amount = -100000
    transaction.account_amount = -100000
    workbook = export.build_workbook(snapshot)
    ledger = workbook[spec.SHEET_TRANSACTIONS]
    assert [cell.value for cell in ledger[2][5:9]] == [-500, "USD", "-500.00 $", "USD"]
    assert workbook["2024"]["I5"].value == 600
