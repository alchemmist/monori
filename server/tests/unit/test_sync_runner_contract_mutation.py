# Copyright (c) 2026
"""
Pin the two RemoteRunner behaviours the injected-mock tests never exercise.

``RemoteRunner`` is otherwise driven through an injected client, so two things it
builds itself never run: the timeout on the client it constructs when none is
passed, and the ``accountRef`` key name in the ``/runs`` body. The default timeout
(600s read, 10s connect) is the long budget a bank pull is allowed; silently
shortening it to httpx's 5s default, dropping the connect guard, or re-spelling
``accountRef`` would break real syncs while every unit test stayed green because
each one injects its own client and never inspects the outgoing body.
"""

import json
from unittest import mock

import httpx
from pydantic import TypeAdapter

from monori.common import JsonObject
from monori.server.app.sync_runner import RemoteRunner, SyncRequest

CREDS: JsonObject = {"phone": "+70000000000", "password": "pw"}
TIMEOUT_ADAPTER = TypeAdapter(dict[str, float])


class _StubTransport(httpx.BaseTransport):
    def __init__(self, captured: dict[str, float]) -> None:
        self._captured = captured

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self._captured.update(TIMEOUT_ADAPTER.validate_python(request.extensions["timeout"]))
        return httpx.Response(200, json={"status": "done", "rows": [], "session": None})


def test_default_client_uses_the_long_sync_timeout() -> None:
    """With no injected client, ``start`` must run on the 600/10 default budget."""
    captured: dict[str, float] = {}
    real_client = httpx.Client

    def build(
        *args: str,
        **kwargs: httpx.Timeout | httpx.BaseTransport | bool,
    ) -> httpx.Client:
        kwargs["transport"] = _StubTransport(captured)
        return real_client(*args, **kwargs)

    with mock.patch.object(httpx, "Client", build):
        RemoteRunner("http://sync").start(SyncRequest(1, "fake", "fake", CREDS, None, None))
    assert captured == {"connect": 10.0, "read": 600.0, "write": 600.0, "pool": 600.0}


def test_start_body_sends_account_ref_under_the_exact_alias() -> None:
    """The ``/runs`` body must spell the key ``accountRef`` the service binds to."""
    captured: dict[str, str | list[str] | dict[str, str] | None] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(200, json={"status": "done", "rows": [], "session": None})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://sync")
    result = RemoteRunner("http://sync", client=client).start(
        SyncRequest(1, "fake", "fake", CREDS, None, None, account_ref="ACC-9"),
    )
    assert captured["accountRef"] == "ACC-9"
    assert captured["bank"] == "fake"
    assert result.rows == []
