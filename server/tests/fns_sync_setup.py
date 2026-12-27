# Copyright (c) 2026
"""FNS connection setup for HTTP integration tests."""

from unittest.mock import Mock

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from monori.server.app.connectors.base import SyncResult
from monori.server.app.fns import Receipt
from monori.server.app.routers import connections
from monori.server.app.routers import sync_runtime as runtime

URL = "/api/connections"
LOGIN = {"phone": "+70000000000", "consent": "yes"}
ITEM = Receipt("1:2:3", "2026-03-01T10:00:00", 10000, -7250, 1, "Shop", "123", "Market")
SESSION = {"refreshToken": "test-session"}
PULL = SyncResult(rows=[], session=SESSION, receipts=[ITEM])


def fns_runner(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Replace only the worker boundary, leaving auth, leases and persistence intact."""
    monkeypatch.setenv("MONORI_ENCRYPTION_KEY", Fernet.generate_key().decode())
    for flag in ("SYNC_SCHEDULES", "MANUAL_PERIODS", "VERIFIED_REFRESH", "SYNC_BACKGROUND"):
        monkeypatch.setenv("MONORI_" + flag, "1")
    worker = Mock()
    worker.start.return_value = PULL
    monkeypatch.setattr(runtime, "get_runner", lambda: worker)
    return worker


def _connect(client: TestClient, *, auto: bool = False) -> str:
    credentials = {**LOGIN, "auto_link": "yes" if auto else "no"}
    response = client.post(
        URL, json={"bank": "fns", "kind": "playwright", "credentials": credentials}
    )
    assert response.status_code == 200, response.text
    assert LOGIN["phone"] not in response.text
    return f"{URL}/{response.json()['id']}"
