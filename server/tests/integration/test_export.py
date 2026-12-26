# Copyright (c) 2026
import json
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from monori.server.app.deps import conn
from monori.server.app.rates import store_rates
from monori.server.app.workbook.parser import parse_workbook
from monori.server.tests.conftest import AccountOptions, Api, TransactionOptions

pytestmark = pytest.mark.integration

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _export(client: TestClient) -> Workbook:
    r = client.get("/api/export/xlsx")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith(XLSX_MIME)
    assert "monori-export.xlsx" in r.headers["content-disposition"]
    return load_workbook(BytesIO(r.content))


def _setup(api: Api, client: TestClient) -> tuple[int, int]:
    g_out = api.group("Daily Expenses")
    g_in = api.group("Inflow", kind="income")
    cat = api.category("Groceries", g_out, keywords="lenta|okey")
    salary = api.category("Salary", g_in)
    acct = api.account("Card")
    api.tx(
        "2026-01-05T10:00:00",
        -12550,
        TransactionOptions(account_id=acct, category_id=cat, description="Lenta"),
    )
    api.tx(
        "2026-01-10T09:00:00",
        500000,
        TransactionOptions(account_id=acct, category_id=salary, description="Pay"),
    )
    client.put("/api/budgets", json={"categoryId": cat, "year": 2026, "month": 1, "amount": 20000})
    return cat, acct


def test_export_sheet_structure(api: Api, client: TestClient) -> None:
    _setup(api, client)
    wb = _export(client)
    assert wb.sheetnames == ["Categories", "Transactions", "2026", "DashData"]


def test_export_categories_sheet(api: Api, client: TestClient) -> None:
    _setup(api, client)
    ws = _export(client)["Categories"]
    assert [c.value for c in ws[1]] == ["Sort Order", "Category Group", "Category", "Keywords"]
    rows = [[c.value for c in row] for row in ws.iter_rows(min_row=2)]
    assert [1, "▼Daily Expenses", "Groceries", "lenta|okey"] in rows
    assert ["▼Daily Expenses", 1, "OUT"] in [r[:3] for r in rows]
    assert ["▲Inflow", 2, "IN"] in [r[:3] for r in rows]


def test_export_transactions_sheet(api: Api, client: TestClient) -> None:
    _setup(api, client)
    ws = _export(client)["Transactions"]
    headers = [c.value for c in ws[1]]
    assert headers[0] == "Дата операции"
    assert headers[-4:] == ["Monori Category Group", "Monori Category", "Account", "Comment"]
    row = [c.value for c in ws[2]]
    assert row[0] == "05.01.2026 10:00:00"
    assert row[1] == "05.01.2026"
    assert row[4] == "OK"
    assert row[5] == -125.50
    assert row[7] == "-125.50 ₽"
    assert row[12] == "Lenta"
    assert row[13] == "Daily Expenses"
    assert row[14] == "Groceries"
    assert row[15] == "Card"


def test_export_round_trip_preserves_duplicate_category_groups(
    api: Api,
    client: TestClient,
) -> None:
    account = api.default_account()
    home = api.group("Home")
    travel = api.group("Travel")
    home_other = api.category("Other", home)
    travel_other = api.category("Other", travel)
    api.tx(
        "2026-01-01T10:00:00",
        -100,
        TransactionOptions(account_id=account, category_id=home_other, description="home"),
    )
    api.tx(
        "2026-01-02T10:00:00",
        -200,
        TransactionOptions(account_id=account, category_id=travel_other, description="travel"),
    )
    client.put(
        "/api/budgets",
        json={"categoryId": home_other, "year": 2026, "month": 1, "amount": 1000},
    )
    client.put(
        "/api/budgets",
        json={"categoryId": travel_other, "year": 2026, "month": 1, "amount": 2000},
    )
    workbook = _export(client)
    buffer = BytesIO()
    workbook.save(buffer)

    parsed = parse_workbook(buffer.getvalue())

    assert {
        (transaction.description, transaction.monori_category_group, transaction.monori_category)
        for transaction in parsed.transactions
        if transaction.description in {"home", "travel"}
    } == {("home", "Home", "Other"), ("travel", "Travel", "Other")}
    assert {(budget.group, budget.category, budget.amount) for budget in parsed.budgets} == {
        ("Home", "Other", 1000),
        ("Travel", "Other", 2000),
    }


def test_export_uses_split_parts_for_rows_and_totals(api: Api, client: TestClient) -> None:
    expenses = api.group("Expenses")
    groceries = api.category("Groceries", expenses)
    household = api.category("Household", expenses)
    account = api.account("Card")
    tx = api.tx(
        "2026-01-05T10:00:00",
        -10000,
        TransactionOptions(
            account_id=account,
            description="Mixed receipt",
        ),
    )
    response = client.put(
        f"/api/transactions/{tx}/splits",
        json={
            "parts": [
                {"categoryId": groceries, "amount": -6000, "comment": "food"},
                {"categoryId": household, "amount": -4000, "comment": "soap"},
            ],
        },
    )
    assert response.status_code == 200

    wb = _export(client)
    rows = [[cell.value for cell in row] for row in wb["Transactions"].iter_rows(min_row=2)]
    assert [(row[5], row[14], row[16]) for row in rows] == [
        (-60, "Groceries", "food"),
        (-40, "Household", "soap"),
    ]
    dash = [cell.value for cell in wb["DashData"][2]]
    assert dash[2] == 100

    year = wb["2026"]
    activity = {
        year.cell(row=row, column=1).value: year.cell(row=row, column=3).value
        for row in range(1, year.max_row + 1)
    }
    assert activity["Groceries"] == 60
    assert activity["Household"] == 40


@pytest.mark.parametrize(
    ("rate", "count", "expected"),
    [(10 / 3, 3, [0.03, 0.04, 0.03]), (2 / 3, 6, [0.01, 0, 0.01, 0.01, 0, 0.01])],
)
def test_export_conserves_converted_split_total(
    api: Api, client: TestClient, rate: float, count: int, expected: list[float]
) -> None:
    expenses = api.group("Expenses")
    names = [f"Part {index}" for index in range(count)]
    categories = [api.category(name, expenses) for name in names]
    account = api.account("Dollar card", AccountOptions(currency="USD"))
    with conn() as connection:
        store_rates(connection, "2026-01-01", {"USD": rate})
    transaction = api.tx(
        "2026-01-05T10:00:00",
        -count,
        TransactionOptions(account_id=account, description="Split parts"),
    )
    response = client.put(
        f"/api/transactions/{transaction}/splits",
        json={"parts": [{"categoryId": category, "amount": -1} for category in categories]},
    )
    assert response.status_code == 200, response.text
    assert api.tx_by(transaction).base_amount == -round(count * rate)

    workbook = _export(client)
    assert workbook["DashData"].cell(row=2, column=3).value == pytest.approx(sum(expected))
    rows = [[cell.value for cell in row] for row in workbook["Transactions"].iter_rows(min_row=2)]
    assert [(row[5], row[6]) for row in rows] == [(-0.01, "USD")] * count
    yearly = workbook["2026"]
    activity = {
        yearly.cell(row=row, column=1).value: yearly.cell(row=row, column=3).value
        for row in range(1, yearly.max_row + 1)
    }
    assert [activity[name] for name in names] == expected


def test_export_year_sheet_grid(api: Api, client: TestClient) -> None:
    _setup(api, client)
    ws = _export(client)["2026"]
    assert ws.cell(row=1, column=2).value == "January"
    assert [ws.cell(row=2, column=c).value for c in (2, 3, 4)] == [
        "Budgeted",
        "Outflows",
        "Balance",
    ]
    labels = {ws.cell(row=r, column=1).value for r in range(1, ws.max_row + 1)}
    assert "Month Summary" in labels
    assert "▼Daily Expenses" in labels
    assert "Groceries" in labels
    groceries_row = next(
        r for r in range(1, ws.max_row + 1) if ws.cell(row=r, column=1).value == "Groceries"
    )
    assert ws.cell(row=groceries_row, column=2).value == 200.0
    assert ws.cell(row=groceries_row, column=3).value == 125.5
    assert ws.cell(row=groceries_row, column=4).value == 74.5
    assert ws.cell(row=3, column=2).value == 200.0
    assert ws.cell(row=3, column=3).value == 125.5


def test_export_dashdata_sheet(api: Api, client: TestClient) -> None:
    _setup(api, client)
    ws = _export(client)["DashData"]
    assert [c.value for c in ws[1]] == ["Month", "Income", "Expense", "Ratio", "CumNet"]
    row = [c.value for c in ws[2]]
    assert row[0] == "2026-01"
    assert row[1] == 5000.0
    assert row[2] == 125.5
    assert row[3] == round(125.5 / 5000.0, 2)
    assert row[4] == 4874.5
    rows = [[c.value for c in r] for r in ws.iter_rows(min_row=3)]
    header_idx = next(i for i, r in enumerate(rows) if r[0] == "Category")
    assert rows[header_idx][1] == 2026
    by_cat = {r[0]: r[1] for r in rows[header_idx + 1 :]}
    assert by_cat["Groceries"] == -125.5
    assert by_cat["Salary"] == 5000.0


def test_export_excludes_transfers_from_dashdata(api: Api, client: TestClient) -> None:
    _setup(api, client)
    a2 = api.account("Second")
    api.transfer(api.snapshot().accounts[0].id, a2, 10000, date="2026-01-15T12:00:00")
    ws = _export(client)["DashData"]
    row = [c.value for c in ws[2]]
    assert row[1] == 5000.0
    assert row[2] == 125.5


def test_export_transactions_static_columns(api: Api, client: TestClient) -> None:
    _setup(api, client)
    ws = _export(client)["Transactions"]
    row = [c.value for c in ws[2]]
    assert row[2] == "05.01.2026"
    assert row[3] is None or row[3] == ""
    assert row[6] == "RUB"
    assert row[8] == "RUB"
    assert row[9] is None or row[9] == ""
    assert ws.cell(row=2, column=6).number_format == "0.00"


def test_export_categories_layout(api: Api, client: TestClient) -> None:
    _setup(api, client)
    ws = _export(client)["Categories"]
    assert ws.freeze_panes == "A2"
    assert all(c.font.bold for c in ws[1])
    assert [c.value for c in ws[2]] == [1, "▼Daily Expenses", "Groceries", "lenta|okey"]
    assert [c.value for c in ws[3]] == [2, "▲Inflow", "Salary", None]
    assert ws.cell(row=4, column=1).value is None
    assert [c.value for c in ws[5]][:3] == ["Category Group", "Sort Order", "Type"]
    assert ws.cell(row=5, column=1).font.bold


def test_export_year_sheet_layout(api: Api, client: TestClient) -> None:
    _setup(api, client)
    ws = _export(client)["2026"]
    assert ws.freeze_panes == "B3"
    months = [ws.cell(row=1, column=2 + m * 3).value for m in range(12)]
    assert months == [
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ]
    merged = {str(r) for r in ws.merged_cells.ranges}
    assert "B1:D1" in merged
    assert "AI1:AK1" in merged
    assert [ws.cell(row=2, column=c).value for c in (35, 36, 37)] == [
        "Budgeted",
        "Outflows",
        "Balance",
    ]
    assert ws.cell(row=1, column=38).value == "Total"
    assert ws.cell(row=1, column=39).value == "Average"
    assert ws.column_dimensions["A"].width == 24
    assert ws.column_dimensions["B"].width == 11
    assert ws.cell(row=1, column=2).font.bold
    assert ws.cell(row=3, column=1).font.bold


def test_export_year_sheet_totals(api: Api, client: TestClient) -> None:
    _setup(api, client)
    ws = _export(client)["2026"]
    groceries_row = next(
        r for r in range(1, ws.max_row + 1) if ws.cell(row=r, column=1).value == "Groceries"
    )
    assert ws.cell(row=groceries_row, column=38).value == 125.5
    assert ws.cell(row=groceries_row, column=39).value == 10.46
    assert ws.cell(row=groceries_row, column=5).value == 0.0
    assert ws.cell(row=groceries_row, column=6).value == 0.0
    assert ws.cell(row=groceries_row, column=7).value == 74.5
    assert ws.cell(row=3, column=38).value == 125.5
    assert ws.cell(row=3, column=39).value == 10.46
    salary_row = next(
        r for r in range(1, ws.max_row + 1) if ws.cell(row=r, column=1).value == "Salary"
    )
    assert ws.cell(row=salary_row, column=3).value == 5000.0


def test_export_escapes_at_prefix(api: Api, client: TestClient) -> None:
    cat, acct = _setup(api, client)
    api.tx(
        "2026-03-01T10:00:00",
        -100,
        TransactionOptions(account_id=acct, category_id=cat, description="@cmd|test"),
    )
    ws = _export(client)["Transactions"]
    descriptions = {ws.cell(row=r, column=13).value for r in range(2, ws.max_row + 1)}
    assert "'@cmd|test" in descriptions


def test_export_dashdata_freeze_and_bold(api: Api, client: TestClient) -> None:
    _setup(api, client)
    ws = _export(client)["DashData"]
    assert ws.freeze_panes == "A2"
    assert all(c.font.bold for c in ws[1])


def test_export_keeps_original_amounts_and_reports_in_base_currency(
    api: Api, client: TestClient
) -> None:
    cat, _ = _setup(api, client)
    with conn() as connection:
        store_rates(connection, "2026-04-01", {"USD": 2, "EUR": 3, "CHF": 4})
    usd = api.account("Dollars", AccountOptions(currency="USD"))
    eur = api.account("Euros", AccountOptions(currency="EUR"))
    chf = api.account("Francs", AccountOptions(currency="CHF"))
    api.tx(
        "2026-04-01T10:00:00",
        -30000,
        TransactionOptions(account_id=usd, category_id=cat, description="Hotel"),
    )
    api.tx(
        "2026-04-02T10:00:00",
        -20000,
        TransactionOptions(account_id=eur, category_id=cat, description="Train"),
    )
    api.tx(
        "2026-04-03T10:00:00",
        -10000,
        TransactionOptions(account_id=chf, category_id=cat, description="Cheese"),
    )
    workbook = _export(client)
    assert workbook.sheetnames == ["Categories", "Transactions", "2026", "DashData"]
    assert workbook["2026"]["L3"].value == 1600
    assert workbook["DashData"]["C3"].value == 1600
    ws = workbook["Transactions"]
    amounts = {ws.cell(row=r, column=8).value for r in range(2, ws.max_row + 1)}
    assert "-125.50 ₽" in amounts
    assert "-300.00 $" in amounts
    assert "-200.00 €" in amounts
    assert "-100.00 CHF" in amounts


def test_export_dashdata_skips_uncategorized(api: Api, client: TestClient) -> None:
    _setup(api, client)
    api.tx("2026-01-25T10:00:00", -99900, TransactionOptions(description="Mystery"))
    ws = _export(client)["DashData"]
    row = [c.value for c in ws[2]]
    assert row[1] == 5000.0
    assert row[2] == 125.5


def test_export_requires_auth(anon: TestClient) -> None:
    r = anon.get("/api/export/xlsx")
    assert r.status_code == 401


def test_export_empty_user(client: TestClient) -> None:
    wb = _export(client)
    assert wb.sheetnames == ["Categories", "Transactions", "DashData"]
    assert [c.value for c in wb["Categories"][1]] == [
        "Sort Order",
        "Category Group",
        "Category",
        "Keywords",
    ]
    assert wb["Transactions"].cell(row=1, column=1).value == "Дата операции"
    assert [c.value for c in wb["DashData"][1]] == ["Month", "Income", "Expense", "Ratio", "CumNet"]


def test_export_escapes_formula_prefixes(api: Api, client: TestClient) -> None:
    cat, acct = _setup(api, client)
    api.tx(
        "2026-02-01T10:00:00",
        -100,
        TransactionOptions(
            account_id=acct,
            category_id=cat,
            description="=HYPERLINK(evil)",
            comment="+SUM(A1)",
        ),
    )
    ws = _export(client)["Transactions"]
    descriptions = {ws.cell(row=r, column=13).value for r in range(2, ws.max_row + 1)}
    comments = {ws.cell(row=r, column=17).value for r in range(2, ws.max_row + 1)}
    assert "'=HYPERLINK(evil)" in descriptions
    assert "'+SUM(A1)" in comments


def test_export_header_band_is_slate(api: Api, client: TestClient) -> None:
    _setup(api, client)
    wb = _export(client)
    for name in ("Categories", "Transactions", "DashData", "2026"):
        head = wb[name].cell(row=1, column=1)
        assert head.fill.fgColor.rgb == "FF3C464D"
        assert head.font.color.rgb == "FFFFFFFF"
        assert head.font.bold


def test_export_year_sheet_bands(api: Api, client: TestClient) -> None:
    _setup(api, client)
    ws = _export(client)["2026"]
    assert ws.cell(row=1, column=2).fill.fgColor.rgb == "FF3C464D"
    assert ws.cell(row=2, column=2).fill.fgColor.rgb == "FF3C464D"
    assert ws.cell(row=3, column=2).fill.fgColor.rgb == "FFEEF5E7"
    group_row = next(
        r for r in range(1, ws.max_row + 1) if ws.cell(row=r, column=1).value == "▼Daily Expenses"
    )
    assert ws.cell(row=group_row, column=1).fill.fgColor.rgb == "FFE6F4FB"


def test_export_summary_balance_is_colored(api: Api, client: TestClient) -> None:
    _setup(api, client)
    ws = _export(client)["2026"]
    balance = ws.cell(row=3, column=4)
    assert balance.value == 74.5
    assert balance.fill.fgColor.rgb == "FFEEF5E7"
    assert balance.font.color.rgb == "FF4F7A00"


def test_export_money_cells_have_grid_border(api: Api, client: TestClient) -> None:
    _setup(api, client)
    ws = _export(client)["2026"]
    groceries_row = next(
        r for r in range(1, ws.max_row + 1) if ws.cell(row=r, column=1).value == "Groceries"
    )
    cell = ws.cell(row=groceries_row, column=2)
    assert cell.border.left.style == "thin"
    assert cell.border.bottom.style == "thin"


def test_export_positive_balance_is_green(api: Api, client: TestClient) -> None:
    _setup(api, client)
    ws = _export(client)["2026"]
    groceries_row = next(
        r for r in range(1, ws.max_row + 1) if ws.cell(row=r, column=1).value == "Groceries"
    )
    balance = ws.cell(row=groceries_row, column=4)
    assert balance.value == 74.5
    assert balance.font.color.rgb == "FF4F7A00"


def test_export_negative_balance_is_red(api: Api, client: TestClient) -> None:
    g_out = api.group("Overspend")
    cat = api.category("Splurge", g_out)
    acct = api.account("Card")
    api.tx(
        "2026-01-05T10:00:00",
        -20000,
        TransactionOptions(account_id=acct, category_id=cat, description="Big"),
    )
    client.put("/api/budgets", json={"categoryId": cat, "year": 2026, "month": 1, "amount": 10000})
    ws = _export(client)["2026"]
    splurge_row = next(
        r for r in range(1, ws.max_row + 1) if ws.cell(row=r, column=1).value == "Splurge"
    )
    balance = ws.cell(row=splurge_row, column=4)
    assert balance.value == -100.0
    assert balance.font.color.rgb == "FFC0392B"


def test_export_zero_balance_is_grey(api: Api, client: TestClient) -> None:
    g_out = api.group("OnBudget")
    cat = api.category("Exact", g_out)
    acct = api.account("Card")
    api.tx(
        "2026-01-05T10:00:00",
        -10000,
        TransactionOptions(account_id=acct, category_id=cat, description="Spend"),
    )
    client.put("/api/budgets", json={"categoryId": cat, "year": 2026, "month": 1, "amount": 10000})
    ws = _export(client)["2026"]
    exact_row = next(
        r for r in range(1, ws.max_row + 1) if ws.cell(row=r, column=1).value == "Exact"
    )
    balance = ws.cell(row=exact_row, column=4)
    assert balance.value == 0.0
    assert balance.font.color.rgb == "FF434343"


def test_export_dashdata_refund_reduces_expense(api: Api, client: TestClient) -> None:
    """Only a linked inflow reduces the purchase's category spend."""
    cat, acct = _setup(api, client)
    purchase = next(t for t in api.snapshot().transactions if t.category_id == cat)
    refund = api.tx("2026-01-20T10:00:00", 2550, TransactionOptions(account_id=acct))
    response = client.put(f"/api/transactions/{refund}/refund", json={"originalId": purchase.id})
    assert response.status_code == 200
    ws = _export(client)["DashData"]
    row = [c.value for c in ws[2]]
    assert row[1] == 5000.0
    assert row[2] == 100.0


def test_export_later_refund_restates_budget_and_dashdata(api: Api, client: TestClient) -> None:
    cat, acct = _setup(api, client)
    purchase = next(t for t in api.snapshot().transactions if t.category_id == cat)
    refund = api.tx("2026-02-20T10:00:00", 2550, TransactionOptions(account_id=acct))
    response = client.put(f"/api/transactions/{refund}/refund", json={"originalId": purchase.id})
    assert response.status_code == 200
    wb = _export(client)
    assert wb["2026"]["C3"].value == 100
    assert wb["2026"]["F3"].value == 0
    assert wb["DashData"]["C2"].value == 100
    assert wb["DashData"]["A3"].value is None
    assert wb["Transactions"].max_row == 4


def test_split_refunds_restate_only_the_targeted_parts(api: Api, client: TestClient) -> None:
    group = api.group("Shopping")
    food = api.category("Food", group)
    books = api.category("Books", group)
    purchase = api.tx("2026-01-01", -10000)
    parts = client.put(
        f"/api/transactions/{purchase}/splits",
        json={
            "parts": [{"categoryId": food, "amount": -6000}, {"categoryId": books, "amount": -4000}]
        },
    ).json()["splits"]
    for date, amount, part in [("2026-01-02", 1500, 0), ("2026-02-02", 2500, 1)]:
        credit = api.tx(date, amount)
        link = client.put(
            f"/api/transactions/{credit}/refund",
            json={"originalId": purchase, "partUid": parts[part]["uid"]},
        )
        assert link.status_code == 200
    workbook = _export(client)
    assert workbook["2026"]["C3"].value == 60
    assert workbook["2026"]["F3"].value == 0
    assert workbook["DashData"]["C2"].value == 60
    totals = {row[0].value: row[1].value for row in workbook["DashData"].iter_rows(min_row=5)}
    assert totals["Food"] == -45
    assert totals["Books"] == -15


def test_binary_budget_basis(api: Api, client: TestClient) -> None:
    _setup(api, client)
    url = "/api/budgets/basis?floor=2026-01"
    response = client.get(url)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/vnd.monori.mfk"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.content.startswith(b"MFKB\x01\x02")
    assert b"Lenta" not in response.content
    assert client.get(url).content == response.content
    assert client.get("/api/budgets/basis?floor=2026-13").status_code == 422
    api.account("Other", AccountOptions(currency="USD"))
    assert client.get(url).content.startswith(b"MFKB\x01\x02")
    client.headers.clear()
    assert client.get(url).status_code == 401


def test_budget_view_uses_an_atomic_private_projection(api: Api, client: TestClient) -> None:
    """The slim financial input must compile into the same packet as the full ledger."""
    cat, account = _setup(api, client)
    other = api.category("Books", api.group("Shopping"))
    purchase = api.tx("2018-12-30", -10000, TransactionOptions(account_id=account))
    parts = client.put(
        f"/api/transactions/{purchase}/splits",
        json={
            "parts": [{"categoryId": cat, "amount": -6000}, {"categoryId": other, "amount": -4000}]
        },
    ).json()["splits"]
    refund = api.tx("2027-01-03", 1500, TransactionOptions(account_id=account))
    assert client.put(
        f"/api/transactions/{refund}/refund",
        json={"originalId": purchase, "partUid": parts[1]["uid"]},
    ).is_success
    url = "/api/budgets/view?floor=2020"
    result = client.get(url)
    assert result.status_code == 200
    assert result.headers["cache-control"] == "private, no-store"
    assert result.headers["content-type"] == "application/vnd.monori.budget"
    assert (
        result.headers["x-monori-cursor"] == client.get("/api/snapshot").headers["x-monori-cursor"]
    )
    data = result.content
    assert data[:4] == b"MBV1"
    end = 8 + int.from_bytes(data[4:8], "little")
    info = json.loads(data[8:end])
    assert (info["start"], info["first"], info["last"]) == (2018, 2018, 2027)
    assert info["counts"][str(cat)] == 2
    assert info["transactionsTotal"] == 4
    assert "transactions" not in info
    assert "transfers" not in info
    assert b"Lenta" not in data
    assert data[end:] == client.get("/api/budgets/basis?floor=2018-01").content
    client.headers.clear()
    assert client.get(url).status_code == 401


def test_budget_view_rejects_an_invalid_legacy_date(api: Api, client: TestClient) -> None:
    tx = api.tx("2026-03-01", -200)
    c = conn()
    try:
        c.execute("UPDATE transactions SET date=? WHERE id=?", ("not-a-date", tx))
        c.commit()
    finally:
        c.close()
    response = client.get("/api/budgets/view?floor=2020")
    assert response.status_code == 422
    assert response.json() == {"detail": "invalid_date"}


def test_view_reuse_requires_identical_facts(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("monori.server.app.routers.budgets._VIEWS", {})
    monkeypatch.setattr("monori.server.app.routers.budgets._VIEW_LIMIT", 1)
    cat, account = _setup(api, client)
    tx = api.tx("2026-03-01", -200, TransactionOptions(account_id=account, category_id=cat))
    url = "/api/budgets/view?floor=2019"
    first = client.get(url)
    second = client.get(url)
    assert first.is_success
    assert second.content == first.content
    assert "cache;desc=hit" in second.headers["server-timing"]
    c = conn()
    try:
        c.execute("UPDATE transactions SET amount=?, base_amount=? WHERE id=?", (-201, -201, tx))
        c.commit()
    finally:
        c.close()
    changed = client.get(url)
    assert changed.is_success
    assert changed.content != first.content
    assert "cache;desc=miss" in changed.headers["server-timing"]
    assert client.get(url).content == changed.content
    client.put("/api/budgets", json={"categoryId": cat, "year": 2026, "month": 1, "amount": 35})
    assert client.get(url).content != changed.content
    alternate = client.get("/api/budgets/view?floor=2017")
    assert "cache;desc=miss" in alternate.headers["server-timing"]
    assert "cache;desc=miss" in client.get(url).headers["server-timing"]
