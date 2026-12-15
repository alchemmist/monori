# Copyright (c) 2026
"""Run the private worker in process through its real HTTP contract."""

import httpx
from fastapi.testclient import TestClient

from monori.server.app import sync_service
from monori.server.app.sync_runner import RemoteRunner


def remote_runner() -> RemoteRunner:
    service = TestClient(sync_service.app)

    def handler(request: httpx.Request) -> httpx.Response:
        resp = service.request(
            request.method,
            request.url.path,
            content=request.content,
            headers={"content-type": "application/json"},
        )
        return httpx.Response(resp.status_code, content=resp.content)

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://sync")
    return RemoteRunner("http://sync", client=client)
