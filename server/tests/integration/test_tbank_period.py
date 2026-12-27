# Copyright (c) 2026
"""Exercise the T-Bank worker and import boundary without launching Chromium."""

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from monori.server.app.connectors import playwright
from monori.server.app.connectors.tbank_playwright import (
    TBankPlaywrightConnector,
    range_pilot_capabilities,
)
from monori.server.app.routers import connections
from monori.server.app.routers import sync_runtime as runtime
from monori.server.app.sync_runner import LocalRunner
from monori.server.tests.conftest import Api
from monori.server.tests.sync_worker import remote_runner


@pytest.mark.parametrize("mode", ["local", "remote"])
def test_tbank_scoped_replay(
    mode: str, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MONORI_MANUAL_PERIODS", "1")
    monkeypatch.setenv("MONORI_TBANK_RANGE_PILOT", "1")
    monkeypatch.delenv("MONORI_CONNECTOR_DEBUG", raising=False)
    monkeypatch.delenv("MONORI_CONNECTOR_HEADED", raising=False)
    monkeypatch.setattr(TBankPlaywrightConnector, "capabilities", range_pilot_capabilities())
    runner = remote_runner() if mode == "remote" else LocalRunner()
    monkeypatch.setattr(runtime, "get_runner", lambda: runner)
    factory = MagicMock()
    context = (
        factory.return_value.__enter__.return_value.chromium.launch_persistent_context.return_value
    )
    context.cookies.return_value = [{"name": "fixture", "value": "private-session"}]
    page = MagicMock()
    context.pages = [page]
    page.query_selector.return_value = None

    def navigate(url: str, *, wait_until: str) -> None:
        assert wait_until == "domcontentloaded"
        page.url = url

    page.goto.side_effect = navigate

    def download(path: str) -> None:
        midnight = datetime(2024, 2, 28, 21, tzinfo=UTC)
        following = datetime(2024, 2, 29, 21, tzinfo=UTC)
        assert parse_qs(urlsplit(page.url).query) == {
            "account": ["fixture"],
            "rangeStart": [str(int(midnight.timestamp()) * 1000)],
            "rangeEnd": [str(int(following.timestamp()) * 1000 - 1)],
        }
        fixture = Path(__file__).parents[1] / "fixtures" / "tbank_period.csv"
        Path(path).write_bytes(fixture.read_bytes())

    page.expect_download.return_value.__enter__.return_value.value.save_as.side_effect = download
    monkeypatch.setattr(playwright, "load_sync_playwright", lambda: factory)
    created = client.post(
        "/api/connections",
        json={
            "bank": "tbank",
            "kind": "playwright",
            "credentials": {"phone": "+70000000000", "password": "test"},
        },
    )
    cid = created.json()["id"]
    account = api.default_account()
    assert (
        client.patch(
            f"/api/accounts/{account}", json={"connectionId": cid, "bankRef": "fixture"}
        ).status_code
        == 200
    )
    path = f"/api/connections/{cid}/sync"
    choice = {"period": {"kind": "custom", "start": "2024-02-29", "end": "2024-02-29"}}
    _check_failed_csv(context, client, path, choice)
    assert not api.snapshot().transactions
    for counts in [(3, 0), (0, 3)]:
        response = client.post(path, json=choice)
        assert response.status_code == 200, response.text
        context.add_cookies.assert_called_with(context.cookies.return_value)
        body = response.json()
        assert (body["inserted"], body["skipped"]) == counts
        assert body["periods"][0]["outcome"] == "partial"
        assert "fixture" not in response.text
    monkeypatch.setenv("MONORI_VERIFIED_REFRESH", "1")
    refresh = client.post(path, json={"period": {"kind": "incremental"}})
    assert refresh.status_code == 409
    assert refresh.json()["detail"]["accountIds"] == [account]
    snapshot = api.snapshot()
    assert sorted(tx.amount for tx in snapshot.transactions) == [-200, -200, 500]
    assert snapshot.connections[0].last_sync is None

    _check_single_account(client, api, cid, page, choice)
    _check_stage_errors(page, client, path, choice)
    assert sorted(tx.amount for tx in api.snapshot().transactions) == [-200, -200, 500]


def _check_stage_errors(
    page: MagicMock, client: TestClient, path: str, choice: dict[str, dict[str, str]]
) -> None:
    page.expect_download.side_effect = playwright.PlaywrightTimeoutError("private export details")
    failed_export = client.post(path, json=choice)
    assert failed_export.status_code == 502
    assert failed_export.json() == {
        "detail": "T-Bank did not download the CSV statement. Try a shorter period."
    }
    page.url = "about:blank"
    page.goto.side_effect = playwright.PlaywrightTimeoutError("private login details")
    failed_login = client.post(path, json=choice)
    assert failed_login.status_code == 502
    assert failed_login.json() == {
        "detail": "T-Bank sign-in page could not be opened. Try again later."
    }


def _check_failed_csv(
    context: MagicMock, client: TestClient, path: str, choice: dict[str, dict[str, str]]
) -> None:
    page = context.pages[0]
    save = page.expect_download.return_value.__enter__.return_value.value.save_as
    download = save.side_effect
    save.side_effect = lambda path: Path(path).write_text("invalid header")
    failed = client.post(path, json=choice)
    assert failed.status_code == 502
    assert "could not be parsed" in failed.json()["detail"]
    assert "private-session" not in failed.text
    context.add_cookies.assert_not_called()
    save.side_effect = download
    page.expect_download.reset_mock()


def _check_single_account(
    client: TestClient, api: Api, cid: int, page: MagicMock, choice: dict[str, dict[str, str]]
) -> None:
    account = api.default_account()
    path = f"/api/connections/{cid}/sync"
    assert page.expect_download.call_count == 2
    other = api.account("Other")
    client.patch(
        f"/api/accounts/{other}", json={"connectionId": cid, "bankRef": "different"}
    ).raise_for_status()
    scoped = client.post(path, json={**choice, "accountId": account})
    assert scoped.status_code == 200
    assert [item["accountId"] for item in scoped.json()["periods"]] == [account]
    assert scoped.json()["skipped"] == 3
    assert page.expect_download.call_count == 3
