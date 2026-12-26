# Copyright (c) 2026
import sqlite3
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from pydantic import TypeAdapter

from monori.server.app import ingest
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.deps import IdResponse, conn
from monori.server.app.routers import imports
from monori.server.app.routers.imports import (
    MAX_STATEMENT_TEXT,
    DuplicatesResponse,
    ImportCommitResponse,
    ImportPreviewResponse,
    ImportRowResponse,
)
from monori.server.app.routers.transactions import TransactionListResponse
from monori.server.tests.conftest import AccountOptions, Api, TransactionOptions

pytestmark = pytest.mark.integration


def counts(response: Response) -> dict[str, int]:
    body = TypeAdapter(ImportCommitResponse).validate_python(response.json())
    return {"inserted": body.inserted, "skipped": body.skipped}


def commit(client: TestClient, api: Api, rows: Sequence[ImportRowResponse]) -> dict[str, int]:
    payload = TypeAdapter(list[ImportRowResponse]).dump_python(list(rows), mode="json")
    return counts(
        client.post(
            "/api/import/commit",
            json={"accountId": api.default_account(), "rows": payload},
        ),
    )


def test_import_preview_categorizes_and_flags_errors(api: Api, client: TestClient) -> None:
    g = api.group("Expenses")
    api.category("Groceries", g, "Lenta")
    text = api.statement + "garbage line without enough columns\n"
    prev = TypeAdapter(ImportPreviewResponse).validate_python(
        client.post("/api/import/preview", json={"text": text}).json(),
    )
    assert len(prev.rows) == 2
    assert prev.rows[0].category_id is not None
    assert prev.rows[1].category_id is None
    assert len(prev.errors) == 1


def test_header_currency_survives_preview_and_commit(api: Api, client: TestClient) -> None:
    header = (
        "Operation date;Payment date;Card number;Status;Operation amount;"
        "Transaction currency;Payment amount;Payment currency;Cashback;Category;"
        "MCC;Description;Bonuses;Rounding;Rounded operation amount\n"
    )
    row = "05.07.2026;05.07.2026;*1;OK;-10,00;EUR;-20,00;USD;;Transport;4111;Metro;0;0;-20,00\n"

    preview = TypeAdapter(ImportPreviewResponse).validate_python(
        client.post("/api/import/preview", json={"text": header + row}).json(),
    )

    assert preview.rows[0].currency == "USD"
    assert preview.rows[0].amount == -2000
    assert commit(client, api, preview.rows) == {"inserted": 1, "skipped": 0}
    transaction = api.snapshot().transactions[0]
    assert transaction.currency == "USD"
    assert transaction.amount == -2000
    assert transaction.base_amount == transaction.account_amount != transaction.amount


def test_statement_without_currency_uses_selected_account(api: Api, client: TestClient) -> None:
    account = api.account("Dollar", AccountOptions(currency="USD"))
    text = (
        "Operation date;Payment date;Card number;Status;Operation amount;Payment amount;"
        "Cashback;Category;MCC;Description;Bonuses;Rounding\n"
        "05.07.2026;05.07.2026;*1;OK;-10,00;-20,00;;Transport;4111;Metro;0;0\n"
    )
    row = api.preview(text, account)[0]
    assert row.currency == "USD"
    payload = {"date": row.date, "amount": row.amount, "description": row.description}
    response = client.post("/api/import/commit", json={"accountId": account, "rows": [payload]})
    assert counts(response) == {"inserted": 1, "skipped": 0}
    assert api.snapshot().transactions[0].currency == "USD"
    assert api.preview(text, account)[0].duplicate


def test_preview_rejects_blank_currency_cell_before_account_fallback(
    api: Api, client: TestClient
) -> None:
    text = api.statement.splitlines()[0].replace("RUB", "")
    preview = client.post(
        "/api/import/preview", json={"text": text, "accountId": api.default_account()}
    ).json()
    assert preview["rows"] == []
    assert preview["errors"][0]["line"] == 1


def test_preview_rejects_unsupported_currency_before_account_selection(
    api: Api, client: TestClient
) -> None:
    text = api.statement.replace("RUB", "XYZ")
    response = client.post("/api/import/preview", json={"text": text})
    assert response.status_code == 400
    assert "unknown currency" in response.json()["detail"]


def test_import_preview_rejects_excess_precision_without_rounding(client: TestClient) -> None:
    line = "05.07.2026;05.07.2026;*1;OK;-2,675;RUB;-2,675;RUB;;Transport;4111;Metro"
    text = line + "\n" + line.replace("2,675", "2,67")
    preview = TypeAdapter(ImportPreviewResponse).validate_python(
        client.post("/api/import/preview", json={"text": text}).json(),
    )
    assert [row.amount for row in preview.rows] == [-267]
    assert [(error.line, error.raw) for error in preview.errors] == [(1, line)]


def test_import_preview_drops_income_category_from_expense(api: Api) -> None:
    income = api.group("Income", "income")
    api.category("Wrong direction", income, "Lenta")

    rows = api.preview(api.statement)

    assert rows[0].amount < 0
    assert rows[0].category_id is None


def test_preview_routes_each_card_and_commit_accepts_mixed_accounts(
    api: Api,
    client: TestClient,
) -> None:
    first = api.default_account()
    second = api.account("Second card", AccountOptions(card_tails=["2947"]))
    client.patch(f"/api/accounts/{first}", json={"cardTails": ["1111"]})

    def row(card: str, amount: str, description: str, day: int) -> str:
        return (
            "\t".join(
                [
                    f"0{day}.01.2026 10:00:00",
                    f"0{day}.01.2026",
                    card,
                    "OK",
                    amount,
                    "RUB",
                    amount,
                    "RUB",
                    "",
                    "Super",
                    "5411",
                    description,
                    "0",
                    "0",
                    amount,
                ],
            )
            + "\n"
        )

    text = (
        row("*1111", "-100,00", "First", 5)
        + row("*2947", "-200,00", "Second", 6)
        + row("*9999", "-300,00", "Unknown", 7)
    )
    preview = TypeAdapter(ImportPreviewResponse).validate_python(
        client.post("/api/import/preview", json={"text": text}).json(),
    )
    rows = preview.rows
    assert [row.account_id for row in rows] == [first, second, None]

    rows[2].account_id = first
    payload = TypeAdapter(list[ImportRowResponse]).dump_python(rows, mode="json")
    r = client.post("/api/import/commit", json={"rows": payload})
    assert counts(r) == {"inserted": 3, "skipped": 0}
    tx = (
        TypeAdapter(TransactionListResponse)
        .validate_python(client.get("/api/transactions?limit=10").json())
        .rows
    )
    assert {row.description: row.account_id for row in tx} == {
        "First": first,
        "Second": second,
        "Unknown": first,
    }


def test_duplicate_check_uses_the_account_selected_for_each_row(
    api: Api,
    client: TestClient,
) -> None:
    other = api.account("Other")
    rows = api.preview(api.statement)
    api.tx(
        rows[0].date,
        rows[0].amount,
        TransactionOptions(account_id=other, description=rows[0].description),
    )
    rows[0].account_id = other

    payload = TypeAdapter(list[ImportRowResponse]).dump_python(rows, mode="json")
    payload.insert(0, {**payload[0], "currency": "USD"})
    checked = TypeAdapter(DuplicatesResponse).validate_python(
        client.post("/api/import/duplicates", json={"rows": payload}).json(),
    )
    assert checked.duplicates == [False, True, False]


def test_import_commit_double_submit_is_idempotent(api: Api, client: TestClient) -> None:
    rows = api.preview(api.statement)
    assert commit(client, api, rows) == {"inserted": 2, "skipped": 0}
    assert commit(client, api, rows) == {"inserted": 0, "skipped": 2}
    transactions = TypeAdapter(TransactionListResponse).validate_python(
        client.get("/api/transactions").json(),
    )
    assert transactions.total == 2


def test_import_commit_skips_only_the_first_n_already_stored(api: Api, client: TestClient) -> None:
    """
    Skip as many identical rows as already exist in the DB, insert the rest —.

    a fresh statement's own repeats are legitimate, only re-imports are skipped.
    """
    r0 = api.preview(api.statement)[0]

    assert commit(client, api, [r0, r0, r0]) == {"inserted": 3, "skipped": 0}
    transactions = TypeAdapter(TransactionListResponse).validate_python(
        client.get("/api/transactions").json(),
    )
    assert transactions.total == 3

    assert commit(client, api, [r0, r0, r0]) == {"inserted": 0, "skipped": 3}

    assert commit(client, api, [r0] * 5) == {"inserted": 2, "skipped": 3}
    assert client.get("/api/transactions").json()["total"] == 5


def test_import_commit_keeps_category(api: Api, client: TestClient) -> None:
    g = api.group("Expenses")
    cat = api.category("Groceries", g)
    rows = api.preview(api.statement)
    rows[0].category_id = cat
    payload = TypeAdapter(list[ImportRowResponse]).dump_python(rows, mode="json")
    client.post("/api/import/commit", json={"accountId": api.default_account(), "rows": payload})
    imported = TypeAdapter(TransactionListResponse).validate_python(
        client.get(f"/api/transactions?categoryId={cat}").json(),
    )
    assert imported.total == 1
    assert imported.rows[0].source == "import"


def test_import_commit_accepts_goal_category(api: Api, client: TestClient) -> None:
    goals = api.group("Goals", kind="goal")
    created = client.post(
        "/api/categories",
        json={"name": "Camera", "groupId": goals, "goalTarget": 100_000},
    )
    created_category = TypeAdapter(IdResponse).validate_python(created.json())
    assert created_category.id is not None
    goal = created_category.id
    rows = api.preview(api.statement)
    rows[0].category_id = goal

    response = client.post(
        "/api/import/commit",
        json={
            "accountId": api.default_account(),
            "rows": TypeAdapter(list[ImportRowResponse]).dump_python(rows, mode="json"),
        },
    )

    assert response.status_code == 200, response.text
    imported = TypeAdapter(TransactionListResponse).validate_python(
        client.get(f"/api/transactions?categoryId={goal}").json(),
    )
    assert imported.total == 1


def test_import_commit_rejects_expense_category_for_inflow(
    api: Api,
    client: TestClient,
) -> None:
    expenses = api.group("Expenses")
    income = api.group("Income", "income")
    food = api.category("Groceries", expenses)
    salary = api.category("Salary", income)
    rows = api.preview(api.statement)

    rows[0].category_id = salary
    payload = TypeAdapter(list[ImportRowResponse]).dump_python(rows, mode="json")
    bad_expense = client.post(
        "/api/import/commit",
        json={"accountId": api.default_account(), "rows": payload},
    )
    assert bad_expense.status_code == 400

    rows = api.preview(api.statement)
    rows[1].amount = 100
    rows[1].category_id = food
    payload = TypeAdapter(list[ImportRowResponse]).dump_python(rows, mode="json")
    refund = client.post(
        "/api/import/commit",
        json={"accountId": api.default_account(), "rows": payload},
    )
    assert refund.status_code == 400


def test_commit_rejects_unknown_account(client: TestClient) -> None:
    r = client.post("/api/import/commit", json={"accountId": 999, "rows": []})
    assert r.status_code == 400
    assert r.json()["detail"] == "unknown account"


def test_preview_rejects_oversized_statement(api: Api, client: TestClient) -> None:
    big = "x" * (MAX_STATEMENT_TEXT + 1)
    r = client.post("/api/import/preview", json={"text": big, "accountId": api.default_account()})
    assert r.status_code == 413
    assert r.json()["detail"] == "statement is too large"


def test_import_preview_does_not_infer_a_refund(api: Api) -> None:
    expenses = api.group("Expenses")
    api.category("Groceries", expenses, keywords="lenta")
    refund = api.statement.splitlines()[0].replace("-100,00", "100,00") + "\n"
    rows = api.preview(refund)
    assert rows[0].amount > 0
    assert rows[0].category_id is None


def test_csv_metadata_survives_browser_commit(api: Api, client: TestClient) -> None:
    text = (
        "Дата операции;Дата платежа;Номер карты;Статус;Сумма операции;Валюта операции;"
        "Сумма платежа;Валюта платежа;Кэшбэк;Категория;MCC;Описание\n"
        "05.07.2026;;123456******0021;OK;-10;USD;-800;RUB;;Transport;4111;Metro"
    )
    row = client.post("/api/import/preview", json={"text": text}).json()["rows"][0]
    assert row["card"] == "*0021"
    row["bankCategory"] = row.pop("bank_category")
    row["categoryId"] = api.category("Transport", api.group("Expenses"))
    payload = {"accountId": api.default_account(), "rows": [row]}
    assert counts(client.post("/api/import/commit", json=payload))["inserted"] == 1
    saved = client.get("/api/transactions").json()["rows"][0]
    assert saved["bankCategory"] == "Transport"
    assert (saved["amount"], saved["currency"], saved["card"]) == (-80000, "RUB", "*0021")
    balance = client.post(
        f"/api/accounts/{api.default_account()}/reconcile", json={"actualBalance": -80000}
    )
    assert balance.json() == {"delta": 0}


def test_ambiguous_suffix_and_incompatible_card_need_an_account(
    api: Api, client: TestClient
) -> None:
    api.account("A", AccountOptions(card_tails=["11222947"]))
    api.account("B", AccountOptions(card_tails=["33442947"]))
    usd = api.account("USD", AccountOptions(card_tails=["1111"], currency="USD"))
    text = api.statement.replace("*1", "*2947", 1).replace("*1\t", "*1111\t")
    rows = client.post("/api/import/preview", json={"text": text}).json()["rows"]
    assert [r["accountId"] for r in rows] == [None, None]
    result = client.post("/api/import/commit", json={"rows": rows, "accountId": usd})
    assert result.status_code == 200, result.text
    assert result.json()["inserted"] == len(rows)
    assert {(t.account_id, t.currency) for t in api.snapshot().transactions} == {(usd, "RUB")}


def test_account_change_requires_review_and_preserves_overrides(
    api: Api, client: TestClient
) -> None:
    a = api.account("A", AccountOptions(card_tails=["2947"]))
    b = api.account("B")
    group = api.group("Expenses")
    food = api.category("Food", group)
    travel = api.category("Travel", group)
    rules = [
        {
            "id": name,
            "name": name,
            "enabled": True,
            "category": category,
            "comment": comment,
            "when": {
                "mode": "all",
                "nodes": [{"field": "account", "op": "equals", "value": str(account)}],
            },
        }
        for name, account, category, comment in [
            ("a", a, food, ""),
            ("loser", a, travel, "losing comment"),
            ("b", b, travel, "on B"),
        ]
    ]
    assert client.put("/api/rules", json={"revision": 0, "rules": rules}).status_code == 200
    text = api.statement.replace("*1", "*2947", 1).replace("*1\t", "*0000\t")
    rows = client.post("/api/import/preview", json={"text": text}).json()["rows"]
    assert [(r["accountId"], r["categoryId"], r["comment"]) for r in rows] == [
        (a, food, ""),
        (None, None, ""),
    ]
    for row in rows:
        row["accountId"] = b
    assert client.post("/api/import/commit", json={"rows": rows}).status_code == 409
    assert not api.snapshot().transactions
    checked = client.post("/api/import/duplicates", json={"rows": rows}).json()
    assert checked["predictions"] == [{"categoryId": travel, "comment": "on B"}] * 2
    for row, prediction in zip(rows, checked["predictions"], strict=True):
        row.update(prediction, predictedCategoryId=prediction["categoryId"])
    overrides = [
        dict(rows[0], categoryManual=True, categoryId=choice) for choice in (food, None, travel)
    ]
    result = client.post("/api/import/commit", json={"rows": rows + overrides})
    assert counts(result) == {"inserted": 5, "skipped": 0}
    saved = api.snapshot().transactions
    assert all(t.account_id == b for t in saved)
    assert sorted((t.category_id or 0, t.comment) for t in saved) == sorted(
        [(travel, "on B")] * 2 + [(food, ""), (0, ""), (travel, "")]
    )


def test_comment_change_requires_new_preview(api: Api, client: TestClient) -> None:
    food = api.category("Food", api.group("Expenses"))
    rule = {
        "id": "a",
        "name": "A",
        "enabled": True,
        "category": food,
        "comment": "reviewed",
        "when": {
            "mode": "all",
            "nodes": [{"field": "description", "op": "contains", "value": "lenta"}],
        },
    }
    assert client.put("/api/rules", json={"revision": 0, "rules": [rule]}).status_code == 200
    body = {"text": api.statement, "accountId": api.default_account()}
    rows = client.post("/api/import/preview", json=body).json()["rows"]
    assert rows[0]["comment"] == "reviewed"
    rule["comment"] = "changed"
    assert client.put("/api/rules", json={"revision": 1, "rules": [rule]}).status_code == 200
    assert client.post("/api/import/commit", json={"rows": rows}).status_code == 409
    assert not api.snapshot().transactions
    rows = client.post("/api/import/preview", json=body).json()["rows"]
    assert client.post("/api/import/commit", json={"rows": rows}).status_code == 200
    assert {t.comment for t in api.snapshot().transactions} == {"changed", ""}


def test_concurrent_commits_discount_the_same_occurrences_once(
    api: Api, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    category = api.category("Shop", api.group("Expenses"), "lenta")
    row = api.preview(api.statement)[0]
    gate = Barrier(2, timeout=5)
    original_counts = ingest.existing_hash_counts

    def connect_together() -> DatabaseConnection:
        connection = conn()
        gate.wait()
        return connection

    def locked_counts(
        c: DatabaseConnection, account_id: int, candidates: set[str] | None = None
    ) -> dict[str, int]:
        assert c.in_transaction if isinstance(c, sqlite3.Connection) else c.locked
        return original_counts(c, account_id, candidates)

    monkeypatch.setattr(imports, "_connection", connect_together)
    monkeypatch.setattr(ingest, "existing_hash_counts", locked_counts)
    with ThreadPoolExecutor(max_workers=2) as pool:
        submissions = [pool.submit(commit, client, api, [row, row]) for _ in range(2)]
        results = [submission.result() for submission in submissions]
    assert sorted(result["inserted"] for result in results) == [0, 2]
    assert sorted(result["skipped"] for result in results) == [0, 2]
    assert [tx.category_id for tx in api.snapshot().transactions] == [category, category]


@pytest.mark.parametrize("link", [False, True])
def test_reimport_after_account_correction(api: Api, client: TestClient, *, link: bool) -> None:
    destination = api.account("Destination")
    text = api.statement.replace("-200,00", "100,00" if link else "150,00")
    assert commit(client, api, api.preview(text)) == {"inserted": 2, "skipped": 0}
    outgoing, incoming = sorted(api.snapshot().transactions, key=lambda tx: tx.amount)
    client.patch(
        f"/api/transactions/{incoming.id}", json={"accountId": destination}
    ).raise_for_status()
    if link:
        client.post(
            "/api/transfers/link", json={"outTxId": outgoing.id, "inTxId": incoming.id}
        ).raise_for_status()
    before = api.snapshot().transactions
    assert any(tx.id == incoming.id and tx.account_id == destination for tx in before)
    assert all(bool(tx.transfer_id) == link for tx in before)
    rows = api.preview(text)
    assert all(row.duplicate for row in rows)
    assert commit(client, api, rows) == {"inserted": 0, "skipped": 2}
    assert api.snapshot().transactions == before
    assert not any(row.duplicate for row in api.preview(text, api.account("Independent")))
    repeated = api.preview(text + text.splitlines()[1])
    assert [row.duplicate for row in repeated] == [True, True, False]
    assert commit(client, api, repeated) == {"inserted": 1, "skipped": 2}


@pytest.mark.parametrize("currency", ["XYZ", "", "  "])
def test_statement_rejects_invalid_currency(api: Api, client: TestClient, currency: str) -> None:
    row = {"date": "2026-01-01", "amount": -500, "currency": currency}
    response = client.post(
        "/api/import/commit", json={"accountId": api.default_account(), "rows": [row]}
    )
    assert response.status_code == 400
    assert not api.snapshot().transactions


def test_concurrent_commit_consumes_one_occurrence(api: Api, client: TestClient) -> None:
    account = api.default_account()
    row = {"date": "2026-01-01", "amount": -500, "description": "Coffee", "currency": "RUB"}
    start = Barrier(2, timeout=10)

    def submit() -> int:
        start.wait()
        response = client.post("/api/import/commit", json={"accountId": account, "rows": [row]})
        return counts(response)["inserted"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(submit) for _ in range(2)]
        assert sorted(request.result() for request in requests) == [0, 1]
    assert len(api.snapshot().transactions) == 1


def test_reviewed_occurrences_replay_once(api: Api, client: TestClient) -> None:
    line = api.statement.splitlines()[0] + "\n"
    for copies, added in ((1, 1), (2, 1), (2, 0)):
        rows = api.preview(line * copies)
        assert commit(client, api, rows) == {"inserted": added, "skipped": copies - added}
    assert len(api.snapshot().transactions) == 2


@pytest.mark.parametrize("currency", ["840", "US$", "РУБ"])
def test_unsupported_statement_currency_cannot_inherit_rubles(
    api: Api, client: TestClient, currency: str
) -> None:
    account = api.default_account()
    line = f"05.07.2026;;*1;OK;-10;{currency};-10;{currency};;Transport;4111;Metro"
    preview = client.post("/api/import/preview", json={"accountId": account, "text": line}).json()
    assert preview["rows"] == []
    assert preview["errors"][0]["line"] == 1
    assert "currency" in preview["errors"][0]["error"]
    raw = {"date": "2026-07-05", "amount": -1000, "currency": currency}
    response = client.post("/api/import/commit", json={"accountId": account, "rows": [raw]})
    assert response.status_code == 422
    assert not api.snapshot().transactions


def test_old_filtered_statement_requires_fresh_review(api: Api, client: TestClient) -> None:
    account = api.default_account()
    body = {"accountId": account, "text": api.statement}
    rows = client.post("/api/import/preview", json=body).json()["rows"]
    for row in rows:
        row.pop("comment")
        row.pop("predictedCategoryId")
    response = client.post("/api/import/commit", json={"rows": rows[1:]})
    assert response.status_code == 409
    assert not api.snapshot().transactions
