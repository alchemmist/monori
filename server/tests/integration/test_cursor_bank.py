# Copyright (c) 2026
"""Offline API connector through the standard import path and private worker."""

from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from monori.server.app import db
from monori.server.app.connectors import base
from monori.server.app.connectors.periods import PullPlan, SyncPeriod
from monori.server.app.routers import connections, manual_sync
from monori.server.app.sync_runner import LocalRunner
from monori.server.tests.conftest import Api
from monori.server.tests.cursor_bank import CursorBank, Page
from monori.server.tests.sync_worker import remote_runner

PLAN = PullPlan.resolve("last_7_days", datetime(2024, 3, 1, tzinfo=UTC), CursorBank.capabilities)
WINDOW = PLAN.period
END = Page("source", WINDOW, "statement", (), None, complete=True)


@pytest.fixture(params=["local", "remote"])
def path(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, client: TestClient, api: Api
) -> str:
    monkeypatch.setenv("MONORI_MANUAL_PERIODS", "1")
    monkeypatch.setenv("MONORI_VERIFIED_REFRESH", "1")
    monkeypatch.delenv("MONORI_SYNC_OVERLAP_DAYS", raising=False)
    clock = Mock()
    clock.now.return_value = datetime(2024, 3, 1, tzinfo=UTC)
    monkeypatch.setattr(manual_sync, "datetime", clock)
    monkeypatch.setitem(base.REGISTRY, (CursorBank.bank, CursorBank.kind), CursorBank)
    runner = remote_runner() if request.param == "remote" else LocalRunner()
    monkeypatch.setattr(connections, "get_runner", lambda: runner)
    created = client.post(
        "/api/connections",
        json={"bank": CursorBank.bank, "kind": CursorBank.kind, "credentials": {}},
    )
    cid = created.json()["id"]
    client.patch(
        f"/api/accounts/{api.default_account()}", json={"connectionId": cid, "bankRef": "source"}
    ).raise_for_status()
    return f"/api/connections/{cid}/sync"


def test_cursor_import(
    client: TestClient, api: Api, path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    rotations = []
    read = CursorBank.page

    def track(self: CursorBank, account: str, window: SyncPeriod, cursor: str | None) -> Page:
        rotations.append((self.session or {}).get("rotation"))
        return read(self, account, window, cursor)

    monkeypatch.setattr(CursorBank, "page", track)
    headers = {"Idempotency-Key": str(uuid4())}
    body = {"period": {"kind": "preset", "value": "last_7_days"}}
    start = client.post(path, json=body, headers=headers)
    assert start.status_code == 200, start.text
    assert start.json()["inserted"] == 2
    assert client.post(path, json=body, headers=headers).json() == start.json()
    refresh = client.post(path, json={"period": {"kind": "incremental"}})
    assert refresh.json()["skipped"] == 2
    assert rotations == [None, 1, 2, 3]
    assert len(api.snapshot().transactions) == 2
    assert "rotation" not in start.text
    assert "second" not in start.text


def test_loop_rolls_back(
    client: TestClient, path: str, monkeypatch: pytest.MonkeyPatch, api: Api
) -> None:
    read = CursorBank.page

    def loop(self: CursorBank, account: str, window: SyncPeriod, _cursor: str | None) -> Page:
        return read(self, account, window, None)

    monkeypatch.setattr(CursorBank, "page", loop)
    response = client.post(path, json={"period": {"kind": "preset", "value": "last_7_days"}})
    assert response.status_code == 502
    assert not api.snapshot().transactions
    with closing(db.connect()) as c:
        assert c.execute("SELECT session_encrypted FROM bank_connections").fetchone()[0] is None


@pytest.mark.parametrize(
    "bad",
    [
        replace(END, account="other"),
        replace(END, export="changed"),
        replace(END, window=replace(WINDOW, start=WINDOW.end)),
        replace(END, complete=False),
        replace(END, following="extra"),
        replace(END, events=(("a", base.SyncRow("2024-03-01", 100, "Changed", "", "", "")),)),
    ],
)
def test_reject_inconsistent_pages(bad: Page, monkeypatch: pytest.MonkeyPatch) -> None:
    bank = CursorBank({}, account_ref="source")
    first = bank.page("source", WINDOW, None)
    monkeypatch.setattr(bank, "page", Mock(side_effect=[first, bad]))
    with pytest.raises(base.ConnectorError):
        bank.pull(PLAN, WINDOW)


def test_empty_and_page_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    bank = CursorBank({}, account_ref="source")
    pages = Mock(
        side_effect=[END, *[replace(END, complete=False, following=str(i)) for i in range(32)]]
    )
    monkeypatch.setattr(bank, "page", pages)
    assert bank.pull(PLAN, WINDOW).status == "empty"
    with pytest.raises(base.ConnectorError, match="limit"):
        bank.pull(PLAN, WINDOW)


def test_invalid_session_requires_user() -> None:
    bank = CursorBank({}, session={"rotation": "expired"}, account_ref="source")
    with pytest.raises(base.PublicConnectorError, match="confirm access"):
        bank.pull(PLAN, WINDOW)
    assert bank.session == {"rotation": "expired"}


def test_reject_expired_cursor_and_missing_source() -> None:
    bank = CursorBank({})
    with pytest.raises(base.ConnectorError, match="scope"):
        bank.pull(PLAN, WINDOW)
    with pytest.raises(base.ConnectorError, match="continuation"):
        bank.page("source", WINDOW, "expired")
