# Copyright (c) 2026
"""Verify manual FNS history across login and incremental pulls."""

from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from monori.common import JsonObject
from monori.server.app.connectors.base import (
    ConnectorChallenge,
    SyncResult,
)
from monori.server.app.connectors.fns import FnsConnector
from monori.server.app.routers import connections
from monori.server.app.routers import sync_runtime as runtime
from monori.server.app.sync_runner import LocalRunner
from monori.server.tests.fns_sync_setup import SESSION, URL, _connect, fns_runner
from monori.server.tests.sync_worker import remote_runner

pytestmark = pytest.mark.integration
runner_fixture = pytest.fixture(name="runner")(fns_runner)


def test_fns_advertises_only_foreground_periods(
    client: TestClient, runner: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    def options() -> dict[str, dict[str, str]]:
        available = client.get(URL + "/available").json()
        return next(item for item in available if item["bank"] == "fns")

    monkeypatch.setenv("MONORI_MANUAL_PERIODS", "0")
    assert options()["manualPeriods"]["timezone"] == "Europe/Moscow"
    assert not {"verifiedRefresh", "backgroundSync", "archiveSync"}.intersection(options())
    url = _connect(client) + "/sync"
    period = {"period": {"kind": "preset", "value": "last_month"}}
    assert client.post(url + "?background=true", json=period).status_code == 422
    assert client.post(url, json={**period, "accountId": 1}).status_code == 422
    assert client.post(url, json={"period": {"kind": "all_available"}}).status_code == 422
    runner.start.assert_not_called()
    assert client.post(url, json=period).is_success
    assert client.get("/api/snapshot").json()["connections"][0]["lastSync"] is None
    assert client.post(url).is_success
    assert runner.start.call_args.args[0].since is None
    assert runner.start.call_args.args[0].receipt_plan is None


@pytest.mark.parametrize("remote", [False, True])
def test_fns_history_preserves_incremental_cursor_after_login(
    client: TestClient, runner: Mock, monkeypatch: pytest.MonkeyPatch, *, remote: bool
) -> None:
    monkeypatch.delenv("MONORI_MANUAL_PERIODS")
    url = _connect(client)
    runner.start.return_value = SyncResult([], session=SESSION, receipts=[])
    monkeypatch.setattr(runtime, "now", lambda: "2026-03-15T00:00:00")
    assert client.post(url + "/sync").is_success
    monkeypatch.setattr(runtime, "now", lambda: "2026-05-01T00:00:00")
    worker = remote_runner() if remote else LocalRunner()
    monkeypatch.setattr(runtime, "get_runner", lambda: worker)
    queries: list[JsonObject] = []

    def post(
        connector: FnsConnector, _client: httpx.Client, path: str, payload: JsonObject
    ) -> JsonObject:
        if path == "receipt":
            if not queries:
                connector.ask_sms(ConnectorChallenge(kind="code", prompt="Code"))
            queries.append(payload)
            keys = {1: ["1"], 2: ["1", "2"], 3: ["3"]}[len(queries)]
            return {"receipts": [{"key": key} for key in keys], "hasMore": False}
        dates = {"1": "2018-03-01", "2": "2014-12-01", "3": "2026-04-01"}
        return {
            "fiscalDriveNumber": "001",
            "fiscalDocumentNumber": payload["key"],
            "fiscalSign": "03",
            "operationType": 1,
            "dateTime": dates[str(payload["key"])] + "T00:00:00",
            "totalSum": 100,
            "ecashTotalSum": 72,
        }

    monkeypatch.setattr(FnsConnector, "_post", post)
    custom = {"kind": "custom", "start": "2018-03-01", "end": "2018-03-02"}
    response = client.post(url + "/sync", json={"period": custom})
    assert response.json()["status"] == "awaiting_sms"
    assert client.post(url + "/sms", json={"code": "000000"}).json()["inserted"] == 1
    assert client.get("/api/snapshot").json()["connections"][0]["lastSync"] == "2026-03-15T00:00:00"
    assert queries[0]["dateFrom"] == "2018-03-01"
    assert queries[0]["dateTo"] == "2018-03-02"
    today = next(
        option["manualPeriods"]["today"]
        for option in client.get(URL + "/available").json()
        if option["bank"] == "fns"
    )
    history = {"kind": "custom", "start": "2000-01-01", "end": today}
    again = client.post(
        url + "/sync", json={"period": history}, headers={"Idempotency-Key": str(uuid4())}
    )
    assert again.json()["inserted"] == 1
    assert again.json()["skipped"] == 1
    assert queries[1]["dateFrom"] == "2000-01-01"
    assert queries[1]["dateTo"] == today
    assert client.post(url + "/sync").json()["inserted"] == 1
    assert queries[2]["dateFrom"] == "2026-03-08"
    assert client.get("/api/snapshot").json()["connections"][0]["lastSync"] == "2026-05-01T00:00:00"
