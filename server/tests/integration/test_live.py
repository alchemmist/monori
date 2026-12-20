# Copyright (c) 2026
"""Financial revision contract."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from monori.server.app import live
from monori.server.tests.conftest import login_as


def test_changes(client: TestClient) -> None:
    """Only successful writes advance the owner's cursor, even across missed events."""
    other = login_as(client, "another@example.com")
    cursor = client.get("/api/snapshot").headers["x-monori-cursor"]
    assert client.post("/api/groups", json={}).is_error
    body = {"name": "Expenses", "kind": "expense"}
    assert client.post("/api/groups", headers=other, json=body).is_success
    assert client.get("/api/snapshot").headers["x-monori-cursor"] == cursor
    tab = {"X-Monori-Tab": "one"}
    assert client.post("/api/groups", headers=tab, json=body).is_success
    url = f"/api/changes?since={cursor}"
    assert client.get(url, headers=tab).json()["refresh"] is False
    assert client.get(url).json()["refresh"] is True
    assert client.post("/api/accounts", headers=tab, json={"name": "Second wallet"}).is_success
    assert client.get(url, headers=tab).json()["refresh"] is False
    assert client.post("/api/accounts", json={"name": "External wallet"}).is_success
    assert client.post("/api/accounts", headers=tab, json={"name": "Local wallet"}).is_success
    assert client.get(url, headers=tab).json()["refresh"] is True


def test_pending_poll(client: TestClient) -> None:
    """An open poll returns immediately when another tab writes."""
    with client, ThreadPoolExecutor(max_workers=1) as pool:
        cursor = client.get("/api/snapshot").headers["x-monori-cursor"]
        poll = pool.submit(client.get, f"/api/changes?since={cursor}")
        assert client.post("/api/accounts", json={"name": "Third wallet"}).is_success
        assert poll.result(timeout=3).json()["refresh"] is True


def test_poll_limit(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Excess waits are rejected without blocking snapshot requests."""
    monkeypatch.setattr(live, "_MAX_POLLS", 0)
    cursor = client.get("/api/snapshot").headers["x-monori-cursor"]
    assert client.get(f"/api/changes?since={cursor}").status_code == 429
