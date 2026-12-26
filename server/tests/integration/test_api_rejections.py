# Copyright (c) 2026
"""
Integration tests for API rejection branches that no other suite reaches.

Every case drives a real SQLite-backed application over HTTP, exactly the way
the UI does, and asserts the (status, detail) pair the client renders.
"""

import json
from io import BytesIO

import httpx2
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from pydantic import TypeAdapter

from monori.common import JsonObject, object_value
from monori.server.app.deps import IdResponse
from monori.server.tests.conftest import Api, login_as

pytestmark = pytest.mark.integration


def _rpc(client: TestClient, bearer: str, method: str, params: JsonObject) -> httpx2.Response:
    return client.post(
        "/api/mcp",
        headers={
            "Authorization": f"Bearer {bearer}",
            "Accept": "application/json, text/event-stream",
        },
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
    )


def test_account_type_null_falls_through_to_the_default(client: TestClient) -> None:
    r = client.post("/api/accounts", json={"name": "Nullish", "type": None})
    assert r.status_code == 200, r.text
    account_id = TypeAdapter(IdResponse).validate_python(r.json()).id
    assert account_id is not None
    r = client.patch(f"/api/accounts/{account_id}", json={"type": None})
    assert r.status_code == 200, r.text


def test_reconcile_rejects_an_unknown_account(client: TestClient) -> None:
    r = client.post("/api/accounts/999999/reconcile", json={"actualBalance": 0})
    assert r.status_code == 404
    assert r.json()["detail"] == "account not found"


def test_group_kind_validators_reject_non_strings(client: TestClient, api: Api) -> None:
    r = client.post("/api/groups", json={"name": "Broken", "kind": 5})
    assert r.status_code == 400
    assert r.json()["detail"] == "kind must be 'income', 'expense', or 'goal'"
    group = api.group("Fine")
    r = client.patch(f"/api/groups/{group}", json={"name": "Renamed", "kind": None})
    assert r.status_code == 200, r.text
    r = client.patch(f"/api/groups/{group}", json={"kind": 7})
    assert r.status_code == 400
    assert r.json()["detail"] == "kind must be 'income', 'expense', or 'goal'"


def test_goal_patch_requires_a_target_once_it_moves_into_a_goal_group(
    client: TestClient, api: Api
) -> None:
    goal_group = api.group("Goals", kind="goal")
    expense_group = api.group("Spending")
    category = api.category("Plain", expense_group)
    r = client.patch(f"/api/categories/{category}", json={"groupId": goal_group})
    assert r.status_code == 400
    assert r.json()["detail"] == "goalTarget is required for goal categories"


def test_goal_status_patch_rejects_archived_and_applies_achieved(
    client: TestClient, api: Api
) -> None:
    goal_group = api.group("Goals", kind="goal")
    r = client.post(
        "/api/categories",
        json={"name": "Skis", "groupId": goal_group, "goalTarget": 500000},
    )
    assert r.status_code == 200, r.text
    category = TypeAdapter(IdResponse).validate_python(r.json()).id
    assert category is not None
    r = client.patch(f"/api/categories/{category}", json={"goalStatus": "archived"})
    assert r.status_code == 400
    assert r.json()["detail"] == "goalStatus must be 'active' or 'achieved'"
    r = client.patch(f"/api/categories/{category}", json={"goalStatus": "achieved"})
    assert r.status_code == 200, r.text


def test_archive_goal_404_for_a_plain_category(client: TestClient, api: Api) -> None:
    group = api.group("Spending")
    category = api.category("Plain", group)
    r = client.post(f"/api/categories/{category}/archive-goal", json={})
    assert r.status_code == 404
    assert r.json()["detail"] == "goal not found"


def test_delete_category_used_by_splits_is_refused(client: TestClient, api: Api) -> None:
    group = api.group("Spending")
    category = api.category("Food", group)
    tx = api.tx("2026-01-05T10:00:00", -10000)
    r = client.put(
        f"/api/transactions/{tx}/splits",
        json={
            "parts": [
                {"amount": -6000, "categoryId": category},
                {"amount": -4000, "categoryId": category},
            ]
        },
    )
    assert r.status_code == 200, r.text
    r = client.delete(f"/api/categories/{category}")
    assert r.status_code == 409
    assert r.json()["detail"] == "category is used by transaction splits; merge it first"


def test_split_rejections_report_missing_and_transfer_parents(client: TestClient, api: Api) -> None:
    other = api.account("Second")
    r = client.put("/api/transactions/999999/splits", json={"parts": []})
    assert r.status_code == 404
    assert r.json()["detail"] == "transaction not found"
    api.transfer(other, api.default_account(), 500, date="2026-01-02T09:00:00")
    legs = [t.id for t in api.snapshot().transactions if t.transfer_id is not None]
    assert legs
    r = client.put(f"/api/transactions/{legs[0]}/splits", json={"parts": []})
    assert r.status_code == 400
    assert r.json()["detail"] == "transfer transactions cannot be split"


def test_bulk_categorize_demands_removing_the_split_first(client: TestClient, api: Api) -> None:
    group = api.group("Spending")
    category = api.category("Food", group)
    tx = api.tx("2026-01-05T10:00:00", -10000)
    r = client.put(
        f"/api/transactions/{tx}/splits",
        json={
            "parts": [
                {"amount": -6000, "categoryId": category},
                {"amount": -4000, "categoryId": category},
            ]
        },
    )
    assert r.status_code == 200, r.text
    other = api.category("Misc", group)
    r = client.post(
        "/api/transactions/bulk",
        json={"action": "categorize", "ids": [tx], "categoryId": other},
    )
    assert r.status_code == 400
    assert r.json()["detail"] == "remove the split before categorizing the parent"


def test_import_commit_rejections(client: TestClient, api: Api) -> None:
    group = api.group("Spending")
    category = api.category("Food", group)
    row = {
        "date": "2026-01-05T10:00:00",
        "amount": -100,
        "currency": "RUB",
        "description": "Lenta",
        "currency": "RUB",
    }
    r = client.post(
        "/api/import/commit",
        json={"rows": [dict(row, categoryId=category + 999)]},
    )
    assert r.status_code == 400
    assert r.json()["detail"] == "unknown category"
    r = client.post("/api/import/commit", json={"rows": [dict(row, accountId=None)]})
    assert r.status_code == 400
    assert r.json()["detail"] == "every import row needs an account"
    stranger = login_as(client, "stranger@example.com")
    r = client.post("/api/accounts", json={"name": "Stranger"}, headers=stranger)
    assert r.status_code == 200, r.text
    foreign = TypeAdapter(IdResponse).validate_python(r.json()).id
    r = client.post("/api/import/commit", json={"rows": [dict(row, accountId=foreign)]})
    assert r.status_code == 400
    assert r.json()["detail"] == "unknown account"
    r = client.post(
        "/api/import/duplicates",
        json={"rows": [dict(row, accountId=999999)]},
    )
    assert r.status_code == 400
    assert r.json()["detail"] == "unknown account"


def test_import_commit_accepts_an_explicit_body_account(client: TestClient, api: Api) -> None:
    row = {"date": "2026-01-05T10:00:00", "amount": -100, "description": "Lenta", "currency": "RUB"}
    r = client.post(
        "/api/import/commit",
        json={"rows": [row], "accountId": api.default_account()},
    )
    assert r.status_code == 200, r.text
    assert r.json()["inserted"] == 1


def test_workbook_preview_serializes_row_parse_errors(client: TestClient) -> None:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Transactions"
    ws["A1"] = "Date"
    ws["B1"] = "Operation amount"
    ws["C1"] = "Description"
    ws["A3"] = "nonsense"
    ws["B3"] = "not-an-amount"
    ws["C3"] = "Lenta"
    ws["A4"] = "2026-01-05T10:00:00"
    ws["B4"] = "not-an-amount"
    ws["C4"] = "Ozon"
    data = BytesIO()
    wb.save(data)
    r = client.post(
        "/api/import/workbook/preview",
        files={"file": ("book.xlsx", data.getvalue(), "application/octet-stream")},
    )
    assert r.status_code == 200, r.text
    errors = r.json()["errors"]
    assert [(error["row"], error["error"]) for error in errors] == [
        (3, "unparseable date or amount"),
        (4, "unparseable date or amount"),
    ]
    assert r.json()["transactions"] == 0


def test_mcp_duplicate_pairs_must_be_disjoint(client: TestClient, api: Api) -> None:
    tx = api.tx("2026-01-05T10:00:00", -100)
    token = client.post("/api/mcp-token").json()["token"]
    args: JsonObject = {
        "name": "merge_tbank_duplicates",
        "arguments": {
            "body": {
                "pairs": [
                    {"keep": tx, "remove": tx + 1},
                    {"keep": tx, "remove": tx + 2},
                ],
                "apply": False,
            }
        },
    }
    result = _rpc(client, token, "tools/call", args).json()["result"]
    repair = object_value(result, "repair")
    assert json.dumps(repair)
    assert repair["isError"]
    assert "Duplicate pairs must be disjoint" in repair["content"][0]["text"]
