# Copyright (c) 2026
"""Keep the shared-ledger canary out of production bank state."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from monori.server.app import sync_schedule
from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.routers import connections


def test_shared_ledger_blocks_all_connection_mutations(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MONORI_CONNECTIONS_READ_ONLY", "1")
    app = FastAPI()
    app.include_router(connections.router)
    app.dependency_overrides[current_user] = lambda: AuthenticatedUser(
        1, "test@example.org", "", is_admin=False, last_login=None, default_account_id=None
    )
    with TestClient(app) as client:
        response = client.get("/api/connections/available")
        assert response.status_code == 200
        assert response.json() == []
        for method, suffix in (
            ("POST", ""),
            ("DELETE", "/1"),
            ("PATCH", "/1"),
            ("POST", "/1/sync"),
            ("POST", "/1/cancel"),
            ("POST", "/1/sms"),
            ("POST", "/1/sync/preview"),
            ("POST", "/1/sync/preview-image"),
            ("POST", "/1/sync/session/resume"),
            ("PUT", "/1/sync/schedule"),
            ("DELETE", "/1/sync/schedule"),
        ):
            response = client.request(method, "/api/connections" + suffix)
            assert response.status_code == 403, suffix
            assert response.json()["detail"] == "Manage bank connections and run sync in Production"


def test_read_only_wins_over_scheduler_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    for flag in ("SYNC_SCHEDULES", "MANUAL_PERIODS", "VERIFIED_REFRESH", "SYNC_BACKGROUND"):
        monkeypatch.setenv(f"MONORI_{flag}", "1")
    monkeypatch.delenv("MONORI_CONNECTIONS_READ_ONLY", raising=False)
    assert sync_schedule.enabled()
    for value in ("1", "", "unexpected"):
        monkeypatch.setenv("MONORI_CONNECTIONS_READ_ONLY", value)
        assert not sync_schedule.owns_connections()
        assert not sync_schedule.enabled()
    monkeypatch.setenv("MONORI_CONNECTIONS_READ_ONLY", "0")
    assert sync_schedule.enabled()
