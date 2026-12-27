# Copyright (c) 2026
"""
Exercise transaction rule tools over authenticated MCP requests.
"""

import json

from fastapi.testclient import TestClient

from monori.common.json_values import JsonObject, JsonValue
from monori.server.app.rules import MAX_DEPTH
from monori.server.tests.conftest import Api, TransactionOptions, login_as
from monori.server.tests.mcp_transport import rpc


def test_rule_discovery(client: TestClient) -> None:
    """
    Distinguish read-only analysis from writes, even for POST previews.
    """
    token = client.post("/api/mcp-token").json()["token"]
    tools = rpc(client, token, "tools/list", {}).json()["result"]["tools"]
    hints = {t["name"]: t["annotations"]["readOnlyHint"] for t in tools}
    for name in (
        "rules_activity",
        "rules_summary",
        "rules_context",
        "read_rules",
        "rule_keywords",
        "rule_suggestions",
        "preview_rules",
    ):
        assert hints[name]
    for name in ("convert_rule_keywords", "apply_rules", "save_rules", "undo_rules"):
        assert not hints[name]

    for tool in tools:
        if tool["name"] in ("save_rules", "preview_rules"):
            body = tool["inputSchema"]["properties"]["body"]
            group = body["properties"]["rules"]["items"]["properties"]["when"]
            for _ in range(MAX_DEPTH):
                leaf, group = group["properties"]["nodes"]["items"]["anyOf"]
                assert "field" in leaf["properties"]
            assert group == {"not": {}}


class RuleClient:
    def __init__(self, client: TestClient) -> None:
        self.client = client
        self.token = client.post("/api/mcp-token").json()["token"]

    def __call__(self, name: str, *, error: bool = False, **args: JsonValue) -> str:
        result = rpc(
            self.client, self.token, "tools/call", {"name": name, "arguments": args}
        ).json()["result"]
        assert result["isError"] is error, result
        return str(result["content"][0]["text"])


def test_rule_management(client: TestClient, api: Api) -> None:
    """
    Create, reprioritize, pause and remove rules without altering prior transactions.
    """
    group = api.group("Costs")
    first = api.category("Coffee", group)
    second = api.category("Food", group)
    tx = api.tx("2026-03-01", -1500, TransactionOptions(description="Cafe"))
    call = RuleClient(client)
    doc = json.loads(call("read_rules"))
    when: JsonObject = {
        "mode": "any",
        "nodes": [{"field": "description", "op": "equals", "value": "Cafe"}],
    }
    for category in (first, second):
        doc["rules"].append(
            {
                "id": str(category),
                "name": "Cafe",
                "when": when,
                "enabled": True,
                "category": category,
            }
        )
    doc = json.loads(call("save_rules", body=doc))
    assert json.loads(call("rules_summary"))["conflicts"] == 1
    assert json.loads(call("preview_rules", body=doc))["rows"][0]["category"] == first
    doc["rules"].reverse()
    doc = json.loads(call("save_rules", body=doc))
    assert json.loads(call("preview_rules", body=doc))["rows"][0]["category"] == second
    doc["rules"][0]["enabled"] = False
    doc = json.loads(call("save_rules", body=doc))
    assert json.loads(call("preview_rules", body=doc))["rows"][0]["category"] == first
    doc["rules"].pop()
    doc = json.loads(call("save_rules", body=doc))
    assert json.loads(call("rules_summary"))["covered"] == 0
    assert api.tx_by(tx).category_id is None
    for _ in range(MAX_DEPTH):
        when = {"mode": "any", "nodes": [when]}
    doc["rules"][0]["when"] = when
    call("save_rules", body=doc, error=True)


def test_rule_workflow(client: TestClient, api: Api) -> None:
    """
    Exercise discovery, nested drafts, guarded history and migration over MCP.
    """
    category = api.category("Coffee", api.group("Expenses"), "Latte | Espresso")
    first = api.tx("2026-03-01", -1500, TransactionOptions(description="Cafe"))
    second = api.tx("2026-03-02", -2000, TransactionOptions(description="Cafe"))
    call = RuleClient(client)
    assert json.loads(call("rules_context"))["categories"][0]["id"] == category
    empty = json.loads(call("read_rules"))
    assert json.loads(call("preview_rules", body=empty, scope="uncovered"))["total"] == 2
    plan = json.loads(call("rule_keywords"))
    assert plan == {"revision": 0, "entries": [[category, ["latte", "espresso"]]]}
    doc = json.loads(call("convert_rule_keywords", body=plan))
    assert json.loads(call("rule_keywords"))["entries"] == []
    assert "changed" in call("convert_rule_keywords", body=plan, error=True)
    assert json.loads(call("read_rules")) == doc
    node: JsonObject = {"field": "description", "op": "contains", "value": "cafe"}
    for _ in range(MAX_DEPTH):
        node = {"mode": "all", "nodes": [node]}
    doc["rules"][0]["when"] = node
    doc["rules"][0]["comment"] = "Lunch"
    assert json.loads(call("preview_rules", body=doc))["total"] == 2
    assert json.loads(call("read_rules")) != doc
    saved = json.loads(call("save_rules", body=doc))
    call("save_rules", body=doc, error=True)
    assert json.loads(call("rules_summary"))["covered"] == 2
    assert json.loads(call("rule_suggestions")) == {}
    cursor = client.get("/api/snapshot").headers["x-monori-cursor"]
    page = json.loads(call("preview_rules", body=saved, scope="pending", limit=1))
    rest = json.loads(call("preview_rules", body=saved, scope="pending", offset=1))
    assert page["token"] == rest["token"]
    assert len(page["rows"]) == len(rest["rows"]) == 1
    assert {page["rows"][0]["id"], rest["rows"][0]["id"]} == {first, second}
    assert client.get(f"/api/changes?since={cursor}").json()["refresh"] is False
    confirmation: JsonObject = {"token": page["token"]}
    assert "required" in call("apply_rules", body=confirmation, error=True)
    confirmation["ids"] = [first, first]
    assert "Duplicate transaction IDs" in call("apply_rules", body=confirmation, error=True)
    assert api.tx_by(first).category_id is None
    confirmation["ids"] = [first]
    receipt = json.loads(call("apply_rules", body=confirmation))
    assert api.tx_by(first).comment == "Lunch"
    assert api.tx_by(second).category_id is None
    assert "changed" in call("apply_rules", body=confirmation, error=True)
    event = json.loads(call("rules_activity"))[0]
    assert receipt == {"updated": 1, "event_id": event["id"]}
    other = login_as(client, "another@example.com")
    other_token = client.post("/api/mcp-token", headers=other).json()["token"]
    args: JsonObject = {"name": "undo_rules", "arguments": {"event_id": event["id"]}}
    assert rpc(client, other_token, "tools/call", args).json()["result"]["isError"]
    assert json.loads(call("undo_rules", event_id=receipt["event_id"])) == {"updated": 1}
    assert api.tx_by(first).category_id is None
    assert api.tx_by(first).comment == ""


def test_rule_suggestion_pages(client: TestClient, api: Api) -> None:
    """
    Paginate recurring gaps in frequency order without returning singletons.
    """
    for description in ("Solo", "Cafe", "Market", "Cafe", "Market", "Market"):
        api.tx("2026-03-01", -1500, TransactionOptions(description=description))
    call = RuleClient(client)
    assert json.loads(call("rule_suggestions", limit=1)) == {"market": 3}
    assert json.loads(call("rule_suggestions", limit=1, offset=1)) == {"cafe": 2}
    assert json.loads(call("rule_suggestions", offset=2)) == {}


def test_undo_uses_apply_receipt(client: TestClient, api: Api) -> None:
    """
    A later equal-sized run cannot be undone with the earlier client's receipt.
    """
    api.category("Coffee", api.group("Expenses"), "Cafe")
    call = RuleClient(client)
    doc = json.loads(call("read_rules"))
    receipts = []
    for day in ("2026-03-01", "2026-03-02"):
        tx = api.tx(day, -1500, TransactionOptions(description="Cafe"))
        preview = json.loads(call("preview_rules", body=doc, scope="pending"))
        result = json.loads(call("apply_rules", body={"ids": [tx], "token": preview["token"]}))
        receipts.append(result["event_id"])
    assert [event["id"] for event in json.loads(call("rules_activity"))[:2]] == receipts[::-1]
    assert "latest run" in call("undo_rules", event_id=receipts[0], error=True)
    assert json.loads(call("undo_rules", event_id=receipts[1])) == {"updated": 1}
