# Copyright (c) 2026
"""Replay one synthetic ledger through each adapter, the worker and the public importer."""

from calendar import monthrange
from collections import Counter
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import ClassVar
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from monori.server.app import db
from monori.server.app.connectors import base, playwright
from monori.server.app.connectors.periods import (
    PullPlan,
    SyncBatch,
    SyncCapabilities,
    SyncPeriod,
    UnsupportedPeriodError,
)
from monori.server.app.connectors.tbank_playwright import (
    TBankPlaywrightConnector,
    range_pilot_capabilities,
)
from monori.server.app.connectors.yandex_pay import YandexPayConnector, history_pilot_capabilities
from monori.server.app.routers import connections
from monori.server.app.sync_protocol import PeriodResult, Scope
from monori.server.app.sync_runner import LocalRunner, RemoteRunner, SyncRequest
from monori.server.tests.conftest import Api
from monori.server.tests.sync_worker import remote_runner

ZONE = ZoneInfo("Europe/Moscow")
SNAPSHOT = datetime(2025, 1, 1, 12, tzinfo=UTC)
DAYS = [
    date(year, month, monthrange(year, month)[1])
    for year in range(2019, 2025)
    for month in range(1, 13)
]
EVENTS = [(day, amount) for day in DAYS for amount in (-200, -200, 500)]


class Archive(base.Connector):
    """The only adapter here with an independently known end of history."""

    bank = "archive"
    kind = "fixture"
    capabilities = SyncCapabilities(
        timezone=ZONE, selection="newest_first", history="verified_end", resume="replay"
    )
    calls: ClassVar[list[SyncPeriod]] = []

    def pull(self, plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        assert plan.period == window
        self.calls.append(window)
        rows = tuple(
            base.SyncRow(day.isoformat(), amount, "Purchase", "", "", "")
            for day, amount in reversed(EVENTS)
            if window.contains(day)
        )
        return SyncBatch(
            window=window, rows=rows, evidence="history_end" if window.start is None else "export"
        )


def _views() -> list[str]:
    """Recycle three nodes with one overlapping link, splitting identical purchases."""
    items = []
    months = [
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ]
    for i, (day, amount) in enumerate([*reversed(EVENTS), (date(2018, 12, 31), 500)]):
        items.append(
            f"<h3>{months[day.month - 1]} {day.day}, {day.year}</h3>"
            f'<a aria-haspopup="true" href="#row{i}"><p>Purchase</p><p>{amount // 100:+d} ₽</p></a>'
        )
    return [
        '<main><button class="isActive">Pay card</button>' + "".join(items[i : i + 3]) + "</main>"
        for i in range(0, len(items) - 1, 2)
    ]


def _csv() -> str:
    header = (
        (Path(__file__).parents[1] / "fixtures" / "tbank_period.csv").read_text().splitlines()[0]
    )
    return "\n".join(
        [
            header,
            *(
                f"{d:%d.%m.%Y} 00:00:00;{d:%d.%m.%Y};*1;OK;"
                f"{a // 100},00;RUB;{a // 100},00;RUB;;Food;5411;Purchase"
                for d, a in EVENTS
            ),
        ]
    )


@pytest.fixture(params=[Archive, TBankPlaywrightConnector, YandexPayConnector])
def adapter(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> type[base.Connector]:
    monkeypatch.setenv("MONORI_MANUAL_PERIODS", "1")
    monkeypatch.setenv("MONORI_YANDEX_HISTORY_PILOT", "1")
    monkeypatch.setenv("MONORI_TBANK_RANGE_PILOT", "1")
    monkeypatch.delenv("MONORI_CONNECTOR_DEBUG", raising=False)
    monkeypatch.delenv("MONORI_CONNECTOR_HEADED", raising=False)
    monkeypatch.setattr(TBankPlaywrightConnector, "capabilities", range_pilot_capabilities())
    monkeypatch.setattr(YandexPayConnector, "capabilities", history_pilot_capabilities())
    monkeypatch.setitem(base.REGISTRY, (Archive.bank, Archive.kind), Archive)
    Archive.calls = []
    assert isinstance(request.param, type)
    assert issubclass(request.param, base.Connector)
    return request.param


@pytest.fixture
def page(monkeypatch: pytest.MonkeyPatch, adapter: type[base.Connector]) -> MagicMock:
    factory = MagicMock()
    monkeypatch.setattr(playwright, "load_sync_playwright", lambda: factory)
    context = (
        factory.return_value.__enter__.return_value.chromium.launch_persistent_context.return_value
    )
    context.cookies.return_value = []
    browser = MagicMock()
    context.pages = [browser]
    if adapter is YandexPayConnector:
        browser.url = YandexPayConnector.HISTORY_URL
        browser.locator.return_value.count.return_value = 0
        browser.evaluate.return_value = True
    else:
        browser.query_selector.return_value = None

        def navigate(url: str, *, wait_until: str) -> None:
            assert wait_until == "domcontentloaded"
            browser.url = url

        browser.goto.side_effect = navigate
        download = browser.expect_download.return_value.__enter__.return_value.value
        download.save_as.side_effect = lambda path: Path(path).write_text(_csv())
    return browser


def _check_read(adapter: type[base.Connector], page: MagicMock, window: SyncPeriod) -> None:
    if adapter is Archive:
        assert Archive.calls == [window]
        Archive.calls.clear()
    elif adapter is YandexPayConnector:
        assert window.start is not None
        expected = sum(day >= window.start for day, _ in EVENTS)
        assert page.content.call_count == max(1, (expected + 1) // 2)
    else:
        assert page.expect_download.call_count == 1
        start, end = window.utc_bounds(ZONE)
        assert start is not None
        assert parse_qs(urlsplit(page.url).query) == {
            "account": ["fixture"],
            "rangeStart": [str(int(start.timestamp() * 1000))],
            "rangeEnd": [str(int(end.timestamp() * 1000) - 1)],
        }


@pytest.fixture(params=["local", "remote"])
def worker(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> LocalRunner | RemoteRunner:
    runner = remote_runner() if request.param == "remote" else LocalRunner()
    monkeypatch.setattr(connections, "get_runner", lambda: runner)
    return runner


@pytest.fixture
def path(client: TestClient, api: Api, adapter: type[base.Connector]) -> str:
    credentials = {"phone": "+70000000000", "password": "test"}
    created = client.post(
        "/api/connections",
        json={"bank": adapter.bank, "kind": adapter.kind, "credentials": credentials},
    )
    cid = created.json()["id"]
    account = api.default_account()
    client.patch(
        f"/api/accounts/{account}", json={"connectionId": cid, "bankRef": "fixture"}
    ).raise_for_status()
    return f"/api/connections/{cid}/sync"


@pytest.mark.usefixtures("worker")
def test_multiyear_replay(
    adapter: type[base.Connector], page: MagicMock, client: TestClient, api: Api, path: str
) -> None:
    account = api.default_account()
    assert client.post(path, json={"period": {"kind": "all_available"}}).status_code == 422
    assert client.get(path + "/progress").json() is None
    assert not page.goto.called
    assert not Archive.calls
    for start, end, added, skipped in [
        (date(2024, 2, 29), date(2024, 2, 29), 3, 0),
        (DAYS[0], DAYS[-1], len(EVENTS) - 3, 3),
        (DAYS[0], DAYS[-1], 0, len(EVENTS)),
        (DAYS[-1] - timedelta(days=6), DAYS[-1], 0, 3),
        (date(2024, 3, 1), date(2024, 3, 7), 0, 0),
    ]:
        page.reset_mock()
        page.content.side_effect = _views()
        response = client.post(
            path,
            json={"period": {"kind": "custom", "start": start.isoformat(), "end": end.isoformat()}},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert (body["inserted"], body["skipped"]) == (added, skipped)
        outcome = ("complete" if added + skipped else "empty") if adapter is Archive else "partial"
        assert body["periods"][0]["outcome"] == outcome
        _check_read(adapter, page, SyncPeriod(start=start, end=end))
    snapshot = api.snapshot()
    assert Counter(
        (tx.account_id, tx.date[:10], tx.amount) for tx in snapshot.transactions
    ) == Counter((account, d.isoformat(), a) for d, a in EVENTS)
    assert snapshot.connections[0].last_sync is None
    with closing(db.connect()) as c:
        assert c.execute("SELECT COUNT(*) FROM sync_coverage").fetchone()[0] == (
            5 if adapter is Archive else 0
        )


@pytest.mark.parametrize("adapter", [TBankPlaywrightConnector, YandexPayConnector], indirect=True)
def test_unknown_archive_boundary(adapter: type[base.Connector]) -> None:
    caps = getattr(adapter, "capabilities", None)
    assert isinstance(caps, SyncCapabilities)
    with pytest.raises(UnsupportedPeriodError):
        PullPlan.resolve("all_available", SNAPSHOT, caps)


@pytest.mark.parametrize("adapter", [Archive], indirect=True)
def test_open_history_boundary(
    adapter: type[base.Connector], worker: LocalRunner | RemoteRunner
) -> None:
    plan = PullPlan.resolve("all_available", SNAPSHOT, Archive.capabilities)
    scope = Scope(user_id=1, account_id=1, attempt_id=uuid4(), plan=plan)
    result = worker.start(SyncRequest(1, adapter.bank, adapter.kind, {}, None, None, scope=scope))
    assert isinstance(result, PeriodResult)
    assert result.batch.status == "complete"
    assert result.batch.verified is None
    assert result.batch.evidence == "history_end"
    assert Counter((row.date, row.amount) for row in result.rows) == Counter(
        (day.isoformat(), amount) for day, amount in EVENTS
    )


@pytest.mark.parametrize("adapter", [YandexPayConnector], indirect=True)
@pytest.mark.usefixtures("worker")
def test_stall_and_fresh_read(page: MagicMock, path: str, client: TestClient, api: Api) -> None:
    """The 65th view ends mid-day: keep 43 whole days and retry with a new intent."""
    views = _views()
    body = {"period": {"kind": "custom", "start": DAYS[0].isoformat(), "end": DAYS[-1].isoformat()}}
    page.content.side_effect = views[:65] + [views[64]] * 10
    stopped = client.post(path, json=body).json()
    assert stopped["periods"][0]["outcome"] == "partial"
    assert stopped["inserted"] == 129
    assert Counter((tx.date[:10], tx.amount) for tx in api.snapshot().transactions) == Counter(
        (day.isoformat(), amount) for day, amount in EVENTS[-129:]
    )
    saved = client.get(path + "/progress").json()
    assert saved["stage"] == "partial"
    reads = page.content.call_count
    assert client.post(f"{path}/{saved['runId']}/resume").json() == stopped
    assert page.content.call_count == reads
    page.content.side_effect = views
    fresh = client.post(path, json=body).json()
    assert fresh["inserted"] == len(EVENTS) - 129
    assert fresh["skipped"] == 129
    assert Counter((tx.date[:10], tx.amount) for tx in api.snapshot().transactions) == Counter(
        (day.isoformat(), amount) for day, amount in EVENTS
    )
