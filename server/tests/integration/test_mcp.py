# Copyright (c) 2026
"""Exercise MCP through the real HTTP transport and user database."""

import asyncio
import json
from contextlib import closing
from pathlib import Path
from threading import BoundedSemaphore

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from httpx2 import Response
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from monori.common.json_values import JsonObject, JsonValue, object_value
from monori.server.app import db, mcp_sql
from monori.server.app.main import app
from monori.server.tests.conftest import Api, TransactionOptions, login_as


def _rpc(client: TestClient, token: str, method: str, params: JsonObject) -> Response:
    return client.post(
        "/api/mcp",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
        },
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
    )


def test_tools(client: TestClient) -> None:
    """Discover, write and read without crossing the account boundary."""
    cursor = client.get("/api/snapshot").headers["x-monori-cursor"]
    issued = client.post("/api/mcp-token")
    assert issued.headers["cache-control"] == "no-store"
    token = issued.json()["token"]
    init = _rpc(
        client,
        token,
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    )
    assert init.json()["result"]["serverInfo"]["name"] == "monori"
    tools = _rpc(client, token, "tools/list", {}).json()["result"]["tools"]
    names = {tool["name"] for tool in tools}
    assert {
        "get_snapshot",
        "list_transactions",
        "put_budget",
        "create_transfer",
        "create_category",
        "list_groups",
    } <= names
    assert not {"rotate_token", "revoke_token", "register", "login"} & names
    result = _rpc(
        client,
        token,
        "tools/call",
        {"name": "create_account", "arguments": {"body": {"name": "Private wallet"}}},
    ).json()["result"]
    assert not result["isError"], result
    assert client.get(f"/api/changes?since={cursor}").json()["refresh"] is True
    account = json.loads(result["content"][0]["text"])["id"]
    assert "Private wallet" in client.get("/api/snapshot").text
    other = login_as(client, "other@example.com")
    second = client.post("/api/mcp-token", headers=other).json()["token"]
    assert "Private wallet" not in _rpc(client, second, "tools/call", {"name": "get_snapshot"}).text
    assert _rpc(
        client,
        second,
        "tools/call",
        {"name": "delete_account", "arguments": {"account_id": account}},
    ).json()["result"]["isError"]
    assert "Private wallet" in _rpc(client, token, "tools/call", {"name": "list_accounts"}).text


def test_token_boundary(client: TestClient) -> None:
    """Credentials cannot mint credentials or survive rotation/revocation."""
    token = client.post("/api/mcp-token").json()["token"]
    assert (
        client.post("/api/mcp-token", headers={"Authorization": f"Bearer {token}"}).status_code
        == 401
    )
    assert client.post("/api/mcp").status_code == 401
    new = client.post("/api/mcp-token").json()["token"]
    assert _rpc(client, token, "tools/list", {}).status_code == 401
    assert client.delete("/api/mcp-token").status_code == 204
    assert _rpc(client, new, "tools/list", {}).status_code == 401


def test_sdk_client(client: TestClient) -> None:
    """Use a standard client for the full initialization and discovery flow."""
    token = client.post("/api/mcp-token").json()["token"]

    async def connect() -> None:
        async with (
            AsyncClient(
                transport=ASGITransport(app=app), headers={"Authorization": f"Bearer {token}"}
            ) as http,
            streamable_http_client("https://testserver/api/mcp", http_client=http) as (
                read,
                write,
                _,
            ),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            tools = await session.list_tools()
            assert any(tool.name == "get_snapshot" for tool in tools.tools)
            result = await session.call_tool("get_snapshot", {"light": True, "limit": 1})
            assert not result.isError
            invalid = await session.call_tool("delete_account", {"account_id": "../admin"})
            assert invalid.isError

    asyncio.run(connect())


def test_transfer_ids(client: TestClient) -> None:
    """String transfer identifiers cannot change the route being dispatched."""
    token = client.post("/api/mcp-token").json()["token"]
    source = client.post("/api/accounts", json={"name": "Source"}).json()["id"]
    target = client.post("/api/accounts", json={"name": "Target"}).json()["id"]
    result = _rpc(
        client,
        token,
        "tools/call",
        {
            "name": "create_transfer",
            "arguments": {
                "body": {
                    "fromAccountId": source,
                    "toAccountId": target,
                    "date": "2026-01-02",
                    "amount": 345,
                }
            },
        },
    ).json()["result"]
    transfer_id = json.loads(result["content"][0]["text"])["transfer_id"]
    rejected = _rpc(
        client,
        token,
        "tools/call",
        {"name": "delete_transfer", "arguments": {"transfer_id": f"../accounts/{source}"}},
    ).json()["result"]
    assert rejected["isError"]
    assert rejected["content"][0]["text"] == "Invalid financial record ID"
    deleted = _rpc(
        client,
        token,
        "tools/call",
        {"name": "delete_transfer_with_legs", "arguments": {"transfer_id": transfer_id}},
    ).json()["result"]
    assert not deleted["isError"]
    assert client.get("/api/transfers").json() == {"rows": []}


def test_transport_limits(client: TestClient) -> None:
    """Disallow browser origins and stateful session endpoints."""
    token = client.post("/api/mcp-token").json()["token"]
    assert (
        client.post(
            "/api/mcp",
            headers={"Authorization": f"Bearer {token}", "Origin": "https://example.com"},
        ).status_code
        == 403
    )
    for method in ("GET", "DELETE"):
        response = client.request(method, "/api/mcp")
        assert response.status_code == 405
        assert response.headers["Allow"] == "POST"


def test_origin_allowlist(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """A configured native client may set exactly one trusted Origin."""
    origin = "https://trusted.example"
    token = client.post("/api/mcp-token").json()["token"]
    monkeypatch.setenv("MONORI_MCP_ORIGIN", origin)
    client.headers["Origin"] = origin
    assert _rpc(client, token, "tools/list", {}).status_code == 200
    assert _rpc(client, "wrong", "tools/list", {}).status_code == 401
    client.headers["Origin"] = origin + ".evil.example"
    assert _rpc(client, token, "tools/list", {}).status_code == 403
    assert (
        client.post("/api/mcp", headers=[("Origin", origin), ("Origin", origin)]).status_code == 403
    )


def test_tool_arguments(client: TestClient) -> None:
    """Accept integral JSON numbers but never round IDs or infer missing arguments."""
    token = client.post("/api/mcp-token").json()["token"]

    def call(name: str, arguments: JsonObject, *, error: bool = False) -> str:
        result = _rpc(client, token, "tools/call", {"name": name, "arguments": arguments}).json()[
            "result"
        ]
        assert result["isError"] is error, result
        return str(result["content"][0]["text"])

    account = client.post("/api/accounts", json={"name": "Numeric"}).json()["id"]
    assert "rows" in call(
        "list_transactions", {"accountId": float(account), "limit": 10.0, "hidden": False}
    )
    assert "transactionsTotal" in call("get_snapshot", {"limit": 1.0, "light": True})
    call("patch_account", {"account_id": float(account), "body": {"name": "Renamed"}})
    assert "Renamed" in call("list_accounts", {})
    for value in (1.5, "1", True):
        call("list_transactions", {"limit": value}, error=True)
    assert "required" in call("delete_account", {}, error=True)
    assert "Unknown tool: unknown" in call("unknown", {}, error=True)


def test_mcp_split_target_obeys_the_same_cap_as_http(client: TestClient, api: Api) -> None:
    token = client.post("/api/mcp-token").json()["token"]
    group = api.group("Shopping")
    first, second = api.category("First", group), api.category("Second", group)
    purchase = api.tx("2026-03-01", -1000)
    credit = api.tx("2026-03-02", 450)
    response = client.put(
        f"/api/transactions/{purchase}/splits",
        json={
            "parts": [{"amount": -400, "categoryId": first}, {"amount": -600, "categoryId": second}]
        },
    )
    parts = response.json()["splits"]
    for index in (0, 1):
        arguments: JsonObject = {
            "refund_tx_id": credit,
            "body": {"originalId": purchase, "partUid": parts[index]["uid"]},
        }
        result = _rpc(
            client, token, "tools/call", {"name": "link_refund", "arguments": arguments}
        ).json()["result"]
        assert result["isError"] is (index == 0), result
        assert api.tx_by(credit).refund_part_id == (None if index == 0 else parts[1]["uid"])


def test_sql_filter(client: TestClient, api: Api) -> None:
    token = client.post("/api/mcp-token").json()["token"]
    expense = api.tx("2026-03-01", -1000)
    api.tx("2026-03-02", 450)
    other = login_as(client, "another@example.com")
    second = client.post("/api/mcp-token", headers=other).json()["token"]

    def run(sql: str, key: str = token, *, error: bool = False) -> JsonObject:
        result = _rpc(
            client,
            key,
            "tools/call",
            {"name": "filter_transactions_sql", "arguments": {"sql": sql}},
        ).json()["result"]
        assert result["isError"] is error, result
        return object_value(json.loads(result["content"][0]["text"]), "SQL filter")

    query = "WITH expenses AS (SELECT * FROM transactions WHERE amount<0) SELECT * FROM expenses"
    assert run(query) == {"total": 1, "ids": [expense]}
    assert run(query, second) == {"total": 0, "ids": []}
    totals = (
        "SELECT currency, SUM(amount) AS Net, AVG(amount) AS mean "
        "FROM transactions GROUP BY currency"
    )
    assert run(totals) == {
        "columns": ["currency", "Net", "mean"],
        "rows": [["RUB", -550, -275.0]],
        "truncated": False,
    }
    assert run(totals, second) == {
        "columns": ["currency", "Net", "mean"],
        "rows": [],
        "truncated": False,
    }
    assert run("SELECT NULL, zeroblob(4), 1e999, printf('%0300d',0)")["rows"] == [
        [None, "[4 bytes]", "inf", "0" * 255 + "…"]
    ]
    for statement in (
        "DELETE FROM transactions",
        "PRAGMA query_only=OFF",
        "SELECT * FROM sqlite_master",
        "ATTACH ':memory:' AS other",
        "SELECT id, id FROM transactions",
        "SELECT id FROM transactions; SELECT 1",
        "SELECT id FROM users",
    ):
        run(statement, error=True)
    assert run(query) == {"total": 1, "ids": [expense]}


def test_sql_filter_limits(
    client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    token = client.post("/api/mcp-token").json()["token"]
    first = api.tx("2026-04-04", 100)
    second = api.tx("2026-04-05", 200)

    def run(*, error: bool = True, sql: str = "SELECT id FROM transactions ORDER BY id") -> str:
        result = _rpc(
            client,
            token,
            "tools/call",
            {
                "name": "filter_transactions_sql",
                "arguments": {
                    "sql": sql,
                    "limit": 1,
                    "offset": 1,
                },
            },
        ).json()["result"]
        assert result["isError"] is error, result
        return str(result["content"][0]["text"])

    assert first != second
    for setting, value, message in (
        ("_MAX_ROWS", 1, "row SQL filter limit"),
        ("_MAX_BYTES", 1, "size limit"),
        ("_TIMEOUT", 0, "execution limits"),
        ("_SCRIPT", tmp_path / "missing.py", "execution limits"),
        ("_WORKERS", BoundedSemaphore(0), "busy"),
    ):
        with monkeypatch.context() as patch:
            patch.setattr(mcp_sql, setting, value)
            assert message in run()
    assert json.loads(run(error=False)) == {"total": 2, "ids": [second]}
    assert json.loads(
        run(error=False, sql="SELECT amount FROM transactions UNION ALL SELECT 300 ORDER BY amount")
    ) == {"columns": ["amount"], "rows": [[200]], "truncated": True}


def test_inspect_private_transaction_link(client: TestClient, api: Api) -> None:
    ids = [api.tx("2026-03-01", -100), api.tx("2026-03-02", 100)]
    link = client.post("/api/transaction-links", json={"ids": ids}).json()["link"]
    token = client.post("/api/mcp-token").json()["token"]
    args: JsonObject = {"name": "inspect_transaction_link", "arguments": {"link": link}}
    result = _rpc(client, token, "tools/call", args).json()["result"]
    assert [r["id"] for r in json.loads(result["content"][0]["text"])] == ids
    other = login_as(client, "other@example.com")
    second = client.post("/api/mcp-token", headers=other).json()["token"]
    assert _rpc(client, second, "tools/call", args).json()["result"]["isError"]


def test_merge_tbank_duplicates_is_scoped_and_atomic(client: TestClient, api: Api) -> None:
    account = api.default_account()
    keep = api.tx("2024-02-29T23:59:59", -100)
    remove = api.tx("2024-03-01T00:00:00", -100)
    other = api.tx("2024-02-29T23:59:58", -200)
    wrong = api.tx("2024-03-01T00:00:00", -200)
    credit = api.tx("2024-02-29", 100)
    with closing(db.connect()) as c:
        c.execute(
            "INSERT INTO bank_connections(id,user_id,bank,kind,created_at,updated_at)"
            " SELECT 88,user_id,'tbank','playwright','2024-03-01','2024-03-01'"
            " FROM accounts WHERE id=?",
            (account,),
        )
        for batch, ids in [(91, (remove, wrong)), (128, (keep, other))]:
            c.execute(
                "INSERT INTO import_batches(id,account_id,connection_id,source,created_at)"
                " VALUES (?,?,88,'manual_period','2024-03-01')",
                (batch, account),
            )
            c.execute(
                "UPDATE transactions SET source='sync',batch_id=? WHERE id IN (?,?)", (batch, *ids)
            )
        c.execute("UPDATE transactions SET mcc='1234',card='*1234' WHERE id=?", (keep,))
        c.execute(
            "UPDATE transactions SET bank_operation='tbank:detail:12:1709240399000' WHERE id=?",
            (remove,),
        )
        c.execute(
            "UPDATE transactions SET bank_operation='tbank:detail:13:1709240399000' WHERE id=?",
            (wrong,),
        )
        c.execute(
            "INSERT INTO transfer_rejections(out_tx_id,in_tx_id) VALUES (?,?)", (remove, credit)
        )
        c.commit()
    token = client.post("/api/mcp-token").json()["token"]
    pairs: list[JsonObject] = [{"keep": keep, "remove": remove}]

    def merge(bearer: str, *, apply: bool) -> JsonObject:
        args: JsonObject = {
            "name": "merge_tbank_duplicates",
            "arguments": {"body": {"pairs": [*pairs], "apply": apply}},
        }
        return object_value(_rpc(client, bearer, "tools/call", args).json()["result"], "repair")

    assert not merge(token, apply=False)["isError"]
    headers = login_as(client, "another@example.com")
    second = client.post("/api/mcp-token", headers=headers).json()["token"]
    assert merge(second, apply=True)["isError"]
    pairs.append({"keep": other, "remove": wrong})
    assert merge(token, apply=True)["isError"]
    pairs.pop()
    assert api.tx_by(keep).bank_url is None
    assert api.tx_by(remove).bank_url
    assert not merge(token, apply=True)["isError"]
    assert merge(token, apply=True)["isError"]
    row = api.tx_by(keep)
    assert row.bank_url
    assert "operationId=12" in row.bank_url
    assert (row.card, row.mcc, row.date) == ("*1234", "1234", "2024-02-29T23:59:59")
    assert remove not in {tx.id for tx in api.snapshot().transactions}
    with closing(db.connect()) as c:
        assert c.execute(
            "SELECT 1 FROM transfer_rejections WHERE out_tx_id=? AND in_tx_id=?", (keep, credit)
        ).fetchone()


def test_rule_discovery(client: TestClient) -> None:
    """
    Distinguish read-only analysis from writes, even for POST previews.
    """
    token = client.post("/api/mcp-token").json()["token"]
    tools = _rpc(client, token, "tools/list", {}).json()["result"]["tools"]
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


class RuleClient:
    def __init__(self, client: TestClient) -> None:
        self.client = client
        self.token = client.post("/api/mcp-token").json()["token"]

    def __call__(self, name: str, *, error: bool = False, **args: JsonValue) -> str:
        result = _rpc(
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
    for _ in range(5):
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
    assert json.loads(call("rule_suggestions")) == {"cafe": 2}
    assert json.loads(call("rule_suggestions", offset=1)) == {}
    assert json.loads(call("preview_rules", body=empty, scope="uncovered"))["total"] == 2
    plan = json.loads(call("rule_keywords"))
    assert plan == {"revision": 0, "entries": [[category, ["latte", "espresso"]]]}
    doc = json.loads(call("convert_rule_keywords", body=plan))
    assert json.loads(call("rule_keywords"))["entries"] == []
    assert "changed" in call("convert_rule_keywords", body=plan, error=True)
    assert json.loads(call("read_rules")) == doc
    node: JsonObject = {"field": "description", "op": "contains", "value": "cafe"}
    for _ in range(5):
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
    confirmation["ids"] = [first]
    assert json.loads(call("apply_rules", body=confirmation)) == {"updated": 1}
    assert api.tx_by(first).comment == "Lunch"
    assert api.tx_by(second).category_id is None
    assert "changed" in call("apply_rules", body=confirmation, error=True)
    event = json.loads(call("rules_activity"))[0]
    assert event["kind"] == "rules.applied"
    other = login_as(client, "another@example.com")
    other_token = client.post("/api/mcp-token", headers=other).json()["token"]
    args: JsonObject = {"name": "undo_rules", "arguments": {"event_id": event["id"]}}
    assert _rpc(client, other_token, "tools/call", args).json()["result"]["isError"]
    assert json.loads(call("undo_rules", event_id=event["id"])) == {"updated": 1}
    assert api.tx_by(first).category_id is None
    assert api.tx_by(first).comment == ""
