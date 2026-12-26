# Copyright (c) 2026
"""
Rules API and history safety.
"""

from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from monori.server.app import db
from monori.server.tests.conftest import Api, TransactionOptions, login_as

pytestmark = pytest.mark.integration


def test_history(api: Api, client: TestClient) -> None:
    """
    Evaluate nested conditions, protect assignments and reject stale runs.
    """
    group = api.group("Rule expenses")
    cat = api.category("Coffee", group)
    other = api.category("Food", group)
    options = TransactionOptions(description="COFFEE")
    tx = api.tx("2026-01-02", -1234, TransactionOptions(description="COFFEE", currency="USD"))
    assigned = api.tx(
        "2026-01-03", -1234, TransactionOptions(description="coffee", category_id=other)
    )
    api.tx("2026-01-04", 1234, options)
    rule = {
        "id": "a",
        "name": "Cafe",
        "comment": "Takeaway",
        "enabled": True,
        "category": cat,
        "when": {
            "mode": "all",
            "nodes": [
                {"field": "amount", "op": "above", "value": "1000"},
                {
                    "mode": "any",
                    "nodes": [{"field": "description", "op": "contains", "value": "coffee"}],
                },
            ],
        },
    }
    body = {"revision": 0, "rules": [rule, {**rule, "id": "b", "category": other}]}
    response = client.put("/api/rules", json=body)
    assert response.status_code == 200, response.text
    assert client.put("/api/rules", json=body).status_code == 409
    saved = response.json()
    preview = client.post("/api/rules/preview", json=saved).json()
    assert [r["id"] for r in preview["rows"] if r["pending"]] == [tx]
    run = client.post("/api/rules/preview?pending=true", json=saved).json()
    assert run["token"] == preview["token"]
    assert [r["id"] for r in run["rows"]] == [tx]
    assert preview["rows"][0]["hits"] == ["a", "b"]
    assert preview["rows"][0]["tx"] == {
        "description": "COFFEE",
        "account_id": api.default_account(),
        "currency": "USD",
        "date": "2026-01-02",
        "amount": -1234,
        "category_id": None,
    }
    context = client.get("/api/rules/context").json()
    assert set(context) == {"accounts", "categories", "groups"}
    assert cat in {c["id"] for c in context["categories"]}
    assert client.get("/api/rules/summary").json() == {
        "total": 3,
        "covered": 2,
        "pending": 1,
        "counts": {"a": 2, "b": 2},
        "conflicts": 2,
        "conflicting": ["a", "b"],
        "suggestions": 0,
    }
    assert api.tx_by(tx).category_id is None
    api.tx("2026-02-01", -3000, options)
    assert client.post("/api/rules/apply", json={"token": preview["token"]}).status_code == 409
    token = client.post("/api/rules/preview", json=saved).json()["token"]
    assert client.post("/api/rules/apply", json={"token": token}).json() == {"updated": 2}
    assert api.tx_by(tx).category_id == cat
    assert api.tx_by(tx).comment == "Takeaway"
    assert api.tx_by(assigned).category_id == other
    headers = login_as(client, "rules2@example.com")
    assert client.get("/api/rules", headers=headers).json()["rules"] == []
    assert client.put("/api/rules", headers=headers, json=body).status_code == 422


def test_import_rules(api: Api, client: TestClient) -> None:
    """
    Use routed accounts, integer amounts, dates and keyword fallback in one batch.
    """
    group = api.group("Rule expenses")
    first = api.category("First", group)
    second = api.category("Legacy", group, "lenta|okey")
    nodes = [
        {"field": field, "op": op, "value": value}
        for field, op, value in [
            ("amount", "below", "10001"),
            ("date", "year", "2026"),
            ("direction", "equals", "expense"),
            ("mcc", "equals", "5411"),
            ("bank_category", "equals", "super"),
            ("source", "equals", "import"),
            ("account", "equals", str(api.default_account())),
            ("description", "starts", "len"),
            ("description", "excludes", "bus"),
        ]
    ]
    rule = {
        "id": "shop",
        "name": "Shop",
        "enabled": True,
        "category": first,
        "comment": "Weekly",
        "when": {"mode": "all", "nodes": nodes},
    }
    assert client.put("/api/rules", json={"revision": 0, "rules": [rule]}).status_code == 200
    rows = api.preview(api.statement)
    assert [r.category_id for r in rows] == [first, second]
    assert client.delete(f"/api/categories/{first}").status_code == 409
    assert client.post(f"/api/categories/{first}/merge", json={"into": second}).status_code == 409
    payload = client.post(
        "/api/import/preview", json={"text": api.statement, "accountId": api.default_account()}
    ).json()["rows"]
    assert (
        client.post(
            "/api/import/commit", json={"accountId": api.default_account(), "rows": payload}
        ).status_code
        == 200
    )
    assert any(t.comment == "Weekly" for t in api.snapshot().transactions)
    nodes[0]["value"] = "1.5"
    assert client.put("/api/rules", json={"revision": 1, "rules": [rule]}).status_code == 422


def test_undo(api: Api, client: TestClient) -> None:
    """
    Undo only the most recent unchanged history run, retaining the original comment.
    """
    api.category("Shop", api.group("Rule expenses"), "coffee")
    tx = api.tx("2026-01-02", -1234, TransactionOptions(description="Coffee", comment="Receipt"))

    def run() -> str:
        body = client.get("/api/rules").json()
        token = client.post("/api/rules/preview", json=body).json()["token"]
        assert client.post("/api/rules/apply", json={"token": token}).json() == {"updated": 1}
        event = client.get("/api/rules/activity").json()[0]
        return f"/api/rules/activity/{event['id']}/undo"

    path = run()
    assert client.post(path).json() == {"updated": 1}
    assert api.tx_by(tx).category_id is None
    assert api.tx_by(tx).comment == "Receipt"
    assert client.post(path).status_code == 409
    path = run()
    api.tx("2026-01-03", -4000)
    assert client.post(path).status_code == 409
    assert api.tx_by(tx).category_id is not None


def test_convert(api: Api, client: TestClient) -> None:
    """
    Reject stale keyword edits and preserve sign, priority and matches on conversion.
    """
    group = api.group("Rule expenses")
    cat = api.category("Food", group, "Lenta | Okey")
    api.tx("2026-01-03", -4000, TransactionOptions(description="Lenta"))
    assert (
        client.post(
            "/api/rules/convert", json={"revision": 0, "entries": [[cat, ["lenta"]]]}
        ).status_code
        == 409
    )
    before = api.preview(api.statement)
    converted = client.post(
        "/api/rules/convert", json={"revision": 0, "entries": [[cat, ["lenta", "okey"]]]}
    )
    assert converted.status_code == 200, converted.text
    assert converted.json()["rules"][0]["when"]["mode"] == "any"
    assert [r.category_id for r in before] == [cat, cat]
    assert api.preview(api.statement) == before
    assert api.snapshot().transactions[0].category_id is None
    assert api.snapshot().categories[0].keywords == ""


@pytest.mark.parametrize(
    ("field", "lower", "upper"),
    [("amount", "10000", "20000"), ("date", "2026-01-05", "2026-01-06")],
)
def test_ranges(api: Api, client: TestClient, field: str, lower: str, upper: str) -> None:
    """
    Both endpoints are inclusive, and reversed ranges must never get persisted.
    """
    cat = api.category("Food", api.group("Rule expenses"))
    node = {"field": field, "op": "between", "value": lower, "end": upper}
    rule = {
        "id": "r",
        "name": "Range",
        "enabled": True,
        "category": cat,
        "when": {"mode": "all", "nodes": [node, {"field": "date", "op": "month", "value": "01"}]},
    }
    assert client.put("/api/rules", json={"revision": 0, "rules": [rule]}).status_code == 200
    assert [r.category_id for r in api.preview(api.statement)] == [cat, cat]
    node.update(value=upper, end=lower)
    assert client.put("/api/rules", json={"revision": 1, "rules": [rule]}).status_code == 422


def test_scope(api: Api, client: TestClient) -> None:
    """
    Apply precisely the eligible IDs checked by the user, or none on mismatch.
    """
    cat = api.category("Food", api.group("Rule expenses"), "coffee")
    first = api.tx("2026-01-03", -4000, TransactionOptions(description="Coffee"))
    second = api.tx("2026-01-04", -4000, TransactionOptions(description="Coffee"))
    third = api.tx("2026-01-04", -2000, TransactionOptions(description="Bus"))
    token = client.post("/api/rules/preview", json={"revision": 0, "rules": []}).json()["token"]
    assert (
        client.post("/api/rules/apply", json={"token": token, "ids": [first, third]}).status_code
        == 409
    )
    assert (
        client.post("/api/rules/apply", json={"token": token, "ids": [first, first]}).status_code
        == 422
    )
    assert client.post("/api/rules/apply", json={"token": token, "ids": [first]}).json() == {
        "updated": 1
    }
    assert api.tx_by(first).category_id == cat
    assert api.tx_by(second).category_id is None


@pytest.mark.parametrize(
    ("field", "op", "value"),
    [
        ("date", "equals", "2026-02-31"),
        ("date", "above", "2026"),
        ("amount", "between", "100"),
        ("direction", "equals", "debit"),
        ("description", "below", "0"),
    ],
)
def test_invalid_term(api: Api, client: TestClient, field: str, op: str, value: str) -> None:
    """
    Reject invalid field/operator pairs and malformed calendar dates before saving.
    """
    cat = api.category("Food", api.group("Rule expenses"))
    rule = {
        "id": "r",
        "name": "Test",
        "category": cat,
        "enabled": True,
        "when": {"mode": "all", "nodes": [{"field": field, "op": op, "value": value}]},
    }
    assert client.put("/api/rules", json={"revision": 0, "rules": [rule]}).status_code == 422


def test_conversion_limits(api: Api, client: TestClient) -> None:
    """
    Chunk long keyword lists and leave invalid keywords intact on failure.
    """
    words = [str(i) for i in range(33)]
    cat = api.category("Food", api.group("Rule expenses"), "|".join(words))
    path = "/api/rules/convert"
    data = client.post(path, json={"revision": 0, "entries": [[cat, words]]}).json()
    rule = data["rules"][0]
    assert len(rule["when"]["nodes"]) == 2
    assert client.put("/api/rules", json={"revision": 1, "rules": [rule, rule]}).status_code == 422
    for _ in range(5):
        rule["when"] = {"mode": "all", "nodes": [rule["when"]]}
    assert client.put("/api/rules", json=data).status_code == 422
    long = "x" * 257
    other = api.category("Other", api.group("Other expenses"), long)
    assert client.post(path, json={"revision": 1, "entries": [[other, [long]]]}).status_code == 422
    assert any(c.keywords == long for c in api.snapshot().categories)


def test_nested_account_references(api: Api, client: TestClient) -> None:
    """Protect account identity even when a nested rule is paused."""
    target = api.category("Holiday", api.group("Costs"))
    reserve = api.default_account()
    account = api.account("Travel")
    condition = {"field": "account", "op": "equals", "value": "0", "end": "ignored"}
    rule = {
        "id": "travel",
        "name": "Travel",
        "category": target,
        "enabled": False,
        "when": {"mode": "all", "nodes": [{"mode": "any", "nodes": [condition]}]},
    }
    body = {"revision": 0, "rules": [rule]}
    for value in ("0", "9007199254740991"):
        condition["value"] = value
        assert client.put("/api/rules", json=body).status_code == 422
    condition.update(field="date", op="year", value="0000")
    assert client.post("/api/rules/preview", json=body).status_code == 422
    condition.update(field="account", op="equals", value=str(account))
    saved = client.put("/api/rules", json=body).json()
    assert saved["rules"][0]["when"]["nodes"][0]["nodes"][0]["end"] == ""
    assert client.delete(f"/api/accounts/{account}").status_code == 409
    api.tx("2026-03-01", -500, TransactionOptions(account_id=account))
    url = f"/api/accounts/{account}?reassignTo={reserve}"
    assert client.delete(url).status_code == 409
    condition["value"] = str(reserve)
    assert client.put("/api/rules", json={**body, "revision": 1}).status_code == 200
    assert client.delete(url).status_code == 200


def test_winner_owns_comment(api: Api, client: TestClient) -> None:
    """The second hit cannot supply part of the winning action."""
    group = api.group("Costs")
    first = api.category("Food", group)
    second = api.category("Transport", group)
    api.tx("2026-01-01", -1201, TransactionOptions(description="Cafe"))
    rule = {
        "id": "food",
        "name": "Food",
        "category": first,
        "enabled": True,
        "when": {
            "mode": "all",
            "nodes": [{"field": "description", "op": "contains", "value": "Cafe"}],
        },
    }
    other = {**rule, "id": "bus", "category": second, "comment": "Bus"}
    doc = client.put("/api/rules", json={"revision": 0, "rules": [rule, other]}).json()
    preview = client.post("/api/rules/preview", json=doc).json()
    assert preview["rows"][0]["comment"] == ""
    assert client.post("/api/rules/apply", json={"token": preview["token"]}).json() == {
        "updated": 1
    }
    tx = api.snapshot().transactions[0]
    assert (tx.category_id, tx.comment) == (first, "")


def test_repair_legacy_references_one_rule_at_a_time(api: Api, client: TestClient) -> None:
    account = api.account("Old")
    replacement = api.default_account()
    category = api.category("Coffee", api.group("Costs"))
    condition = {"field": "account", "op": "equals", "value": str(account)}
    rules = [
        {
            "id": key,
            "name": key,
            "category": category,
            "enabled": True,
            "when": {"mode": "all", "nodes": [condition]},
        }
        for key in ("one", "two")
    ]
    saved = client.put("/api/rules", json={"revision": 0, "rules": rules}).json()
    with closing(db.connect()) as c:
        c.execute("DELETE FROM accounts WHERE id=?", (account,))
        c.commit()
    saved["rules"][0]["when"]["nodes"][0]["value"] = str(replacement)
    assert client.post("/api/rules/preview", json=saved).status_code == 200
    repaired = client.put("/api/rules", json=saved).json()
    assert repaired["revision"] == 2
    duplicate = {**repaired["rules"][1], "id": "three"}
    repaired["rules"].append(duplicate)
    assert client.put("/api/rules", json=repaired).status_code == 422
    repaired["rules"] = repaired["rules"][:1]
    assert client.put("/api/rules", json=repaired).status_code == 200
