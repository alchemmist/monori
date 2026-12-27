# Copyright (c) 2026
"""
Shared HTTP transport for MCP integration tests.
"""

from fastapi.testclient import TestClient
from httpx2 import Response

from monori.common.json_values import JsonObject


def rpc(client: TestClient, token: str, method: str, params: JsonObject) -> Response:
    return client.post(
        "/api/mcp",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
        },
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
    )
