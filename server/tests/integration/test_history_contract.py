# Copyright (c) 2026
"""Replay one synthetic ledger through each adapter, the worker and the public importer."""

from calendar import monthrange
from collections import Counter
from contextlib import closing
from dataclasses import replace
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
from monori.server.app.routers import connections, manual_sync
from monori.server.app.routers import sync_runtime as runtime
from monori.server.app.sync_protocol import MAX_BATCH_ROWS, PeriodResult, Scope
from monori.server.app.sync_runner import LocalRunner, RemoteRunner, SyncRequest
from monori.server.tests.conftest import Api
from monori.server.tests.cursor_bank import CursorBank, Page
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


def _cursor_page(account: str, window: SyncPeriod, cursor: str | None) -> Page:
    """Serve 24 new events per page, repeating one event across adjacent pages."""
    events = tuple(
        (str(index), base.SyncRow(day.isoformat(), amount, "Purchase", "", "", ""))
        for index, (day, amount) in enumerate(EVENTS)
        if window.contains(day)
    )
    start = int(cursor or "0")
    end = start + 24
    following = str(end) if end < len(events) else None
    return Page(
        account,
        window,
        "fixture",
        events[max(0, start - 1) : end],
        following,
        complete=following is None,
    )


@pytest.fixture(params=[Archive, CursorBank, TBankPlaywrightConnector, YandexPayConnector])
def adapter(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> type[base.Connector]:
    monkeypatch.delenv("MONORI_SYNC_ARCHIVE", raising=False)
    monkeypatch.setenv("MONORI_MANUAL_PERIODS", "1")
    monkeypatch.setenv("MONORI_YANDEX_HISTORY_PILOT", "1")
    monkeypatch.setenv("MONORI_TBANK_RANGE_PILOT", "1")
    monkeypatch.delenv("MONORI_CONNECTOR_DEBUG", raising=False)
    monkeypatch.delenv("MONORI_CONNECTOR_HEADED", raising=False)
    monkeypatch.setattr(TBankPlaywrightConnector, "capabilities", range_pilot_capabilities())
    monkeypatch.setattr(YandexPayConnector, "capabilities", history_pilot_capabilities())
    monkeypatch.setitem(base.REGISTRY, (Archive.bank, Archive.kind), Archive)
    monkeypatch.setitem(base.REGISTRY, (CursorBank.bank, CursorBank.kind), CursorBank)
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
    if adapter is CursorBank:
        browser.statement.side_effect = _cursor_page
        monkeypatch.setattr(CursorBank, "page", browser.statement)
    elif adapter is YandexPayConnector:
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
    elif adapter is CursorBank:
        total = sum(window.contains(day) for day, _ in EVENTS)
        offsets = [None, *(str(i) for i in range(24, total, 24))]
        assert [call.args for call in page.statement.call_args_list] == [
            ("fixture", window, cursor) for cursor in offsets
        ]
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
    monkeypatch.setattr(runtime, "get_runner", lambda: runner)
    return runner


@pytest.fixture
def path(client: TestClient, api: Api, adapter: type[base.Connector]) -> str:
    return _bind(client, adapter, api.default_account())


def _bind(client: TestClient, adapter: type[base.Connector], account: int) -> str:
    credentials = {"phone": "+70000000000", "password": "test"}
    created = client.post(
        "/api/connections",
        json={"bank": adapter.bank, "kind": adapter.kind, "credentials": credentials},
    )
    cid = created.json()["id"]
    client.patch(
        f"/api/accounts/{account}", json={"connectionId": cid, "bankRef": "fixture"}
    ).raise_for_status()
    return f"/api/connections/{cid}/sync"


def _custom(start: date, end: date) -> dict[str, dict[str, str]]:
    return {"period": {"kind": "custom", "start": start.isoformat(), "end": end.isoformat()}}


@pytest.mark.usefixtures("worker")
def test_multiyear_replay(
    adapter: type[base.Connector], page: MagicMock, client: TestClient, api: Api, path: str
) -> None:
    account = api.default_account()
    assert client.post(path, json={"period": {"kind": "all_available"}}).status_code == 422
    assert client.get(path + "/progress").json() is None
    assert not page.goto.called
    assert not page.statement.called
    assert not Archive.calls
    verified = adapter in (Archive, CursorBank)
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
            json=_custom(start, end),
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert (body["inserted"], body["skipped"]) == (added, skipped)
        outcome = ("complete" if added + skipped else "empty") if verified else "partial"
        assert body["periods"][0]["outcome"] == outcome
        _check_read(adapter, page, SyncPeriod(start=start, end=end))
    snapshot = api.snapshot()
    assert Counter(
        (tx.account_id, tx.date[:10], tx.amount) for tx in snapshot.transactions
    ) == Counter((account, d.isoformat(), a) for d, a in EVENTS)
    assert snapshot.connections[0].last_sync is None
    with closing(db.connect()) as c:
        assert c.execute("SELECT COUNT(*) FROM sync_coverage").fetchone()[0] == (
            5 if verified else 0
        )


@pytest.mark.usefixtures("worker")
def test_overlapping_account_replay(
    adapter: type[base.Connector], page: MagicMock, client: TestClient, api: Api, path: str
) -> None:
    first = api.default_account()
    second = api.account("Independent")
    other = _bind(client, adapter, second)
    january, february, march = DAYS[-12:-9]
    for endpoint, start, end, inserted, skipped in [
        (path, january, february, 6, 0),
        (other, february, march, 6, 0),
        (path, february, march, 3, 3),
        (other, january, february, 3, 3),
        (path, january, march, 0, 9),
        (other, january, march, 0, 9),
    ]:
        page.reset_mock()
        page.content.side_effect = _views()
        response = client.post(
            endpoint,
            json=_custom(start, end),
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert (body["inserted"], body["skipped"]) == (inserted, skipped)
        _check_read(adapter, page, SyncPeriod(start=start, end=end))
    assert Counter(
        (tx.account_id, tx.date[:10], tx.amount) for tx in api.snapshot().transactions
    ) == Counter(
        (account, day.isoformat(), amount)
        for account in (first, second)
        for day, amount in EVENTS
        if january <= day <= march
    )


@pytest.mark.parametrize("adapter", [CursorBank], indirect=True)
@pytest.mark.parametrize("failure", ["expired", "changed_export"])
@pytest.mark.usefixtures("worker")
def test_interrupted_statement_restarts_from_first_page(
    failure: str, page: MagicMock, client: TestClient, api: Api, path: str
) -> None:
    secret = "private-continuation-token"
    window = SyncPeriod(start=DAYS[-9], end=DAYS[-1])
    first = replace(_cursor_page("fixture", window, None), following=secret)
    last = _cursor_page("fixture", window, "24")
    page.statement.side_effect = [
        first,
        base.ConnectorError(f"Session expired: {secret}")
        if failure == "expired"
        else replace(last, export=secret),
    ]
    body = _custom(DAYS[-9], DAYS[-1])
    failed = client.post(path, json=body)
    assert failed.status_code == 502
    assert secret not in failed.text
    assert page.statement.call_args.args == ("fixture", window, secret)
    progress = client.get(path + "/progress")
    assert progress.status_code == 200
    assert secret not in progress.text
    assert not api.snapshot().transactions
    with closing(db.connect()) as c:
        assert not c.execute("SELECT 1 FROM sync_coverage").fetchone()
    page.statement.side_effect = _cursor_page
    for expected in [(27, 0), (0, 27)]:
        page.reset_mock()
        response = client.post(path, json=body)
        assert response.status_code == 200, response.text
        result = response.json()
        assert (result["inserted"], result["skipped"]) == expected
        _check_read(CursorBank, page, window)


@pytest.mark.parametrize("adapter", [YandexPayConnector], indirect=True)
@pytest.mark.usefixtures("worker")
def test_login_redirect_during_history_read(
    page: MagicMock, client: TestClient, api: Api, path: str
) -> None:
    secret = "private-login-token"

    def expire_on_scroll(expression: str, *_args: object) -> bool:
        if "window.scrollTo" in expression:
            page.url = f"https://passport.yandex.ru/?token={secret}"
        return True

    page.evaluate.side_effect = expire_on_scroll
    page.content.side_effect = _views()
    body = _custom(DAYS[-2], DAYS[-1])
    failed = client.post(path, json=body)
    assert failed.status_code == 502, failed.text
    assert "login" in failed.json()["detail"]
    assert secret not in failed.text
    progress = client.get(path + "/progress")
    assert progress.status_code == 200
    assert secret not in progress.text
    assert page.content.call_count == 1
    assert not api.snapshot().transactions
    page.url = YandexPayConnector.HISTORY_URL
    page.evaluate.side_effect = None
    page.content.side_effect = _views()
    retry = client.post(path, json=body)
    assert retry.status_code == 200, retry.text
    assert retry.json()["inserted"] == 6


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
    body = _custom(DAYS[0], DAYS[-1])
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


ALL = {"period": {"kind": "all_available"}}


class BoundedArchive(Archive):
    capabilities = replace(Archive.capabilities, archive_boundary=True)

    def pull(self, plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        if self.account_ref == "ask":
            self.calls.append(window)
            raise base.SmsRequiredError(base.ConnectorChallenge(kind="code", prompt="Enter code"))
        batch = super().pull(plan, window)
        if window.start is not None or self.account_ref == "missing":
            return batch
        if self.account_ref == "limited":
            return replace(batch, evidence="retention_limit")
        if self.account_ref == "oversize":
            batch = replace(batch, rows=batch.rows * (MAX_BATCH_ROWS // len(batch.rows) + 1))
        return replace(batch, archive_start=date(2018, 1, 1))

    def resume_pull(self, plan: PullPlan, code: str) -> SyncBatch:
        assert code == "1234"
        assert plan.period == self.calls[-1]
        return SyncBatch(
            window=plan.period, rows=(), evidence="history_end", archive_start=date(2021, 6, 1)
        )


@pytest.fixture
def archive(path: str, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("MONORI_SYNC_ARCHIVE", "1")
    monkeypatch.setitem(base.REGISTRY, (Archive.bank, Archive.kind), BoundedArchive)
    return path


@pytest.mark.usefixtures("worker")
@pytest.mark.parametrize("adapter", [Archive], indirect=True)
def test_archive_import_and_replay(
    archive: str, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert client.post(archive + "/preview", json=ALL).status_code == 422
    forged = {"period": {"kind": "all_available", "archive_start": "2010-01-01"}}
    assert client.post(archive, json=forged).status_code == 422
    assert not Archive.calls
    headers = {"Idempotency-Key": str(uuid4())}
    response = client.post(archive, json=ALL, headers=headers)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["inserted"] == len(EVENTS)
    assert result["periods"][0]["outcome"] == "complete"
    end = Archive.calls[0].end.isoformat()
    assert result["periods"][0]["requested"] == {"start": "2018-01-01", "end": end}
    assert Archive.calls[0].start is None
    assert api.snapshot().connections[0].last_sync is None
    assert client.post(archive, json=ALL, headers=headers).json() == result
    saved = client.get(archive + "/progress").json()
    resume = f"{archive}/{saved['runId']}/resume"
    assert client.post(resume).json() == result
    assert len(Archive.calls) == 1
    with closing(db.connect()) as c:
        observed = c.execute("SELECT start_day,end_day,evidence FROM sync_coverage").fetchall()
        assert [tuple(row) for row in observed] == [("2018-01-01", end, "history_end")]
        c.execute("DELETE FROM sync_coverage")
        c.commit()
    assert client.post(resume).status_code == 409
    assert len(Archive.calls) == 1
    again = client.post(archive, json=ALL).json()
    assert again["inserted"] == 0
    assert again["skipped"] == len(EVENTS)
    monkeypatch.setenv("MONORI_VERIFIED_REFRESH", "1")
    monkeypatch.setenv("MONORI_SYNC_OVERLAP_DAYS", "3")
    preview = client.post(archive + "/preview", json={"period": {"kind": "incremental"}})
    assert preview.status_code == 200
    dates = preview.json()[0]["requested"]
    assert dates["start"] == (date.fromisoformat(dates["end"]) - timedelta(days=2)).isoformat()


@pytest.mark.usefixtures("worker")
@pytest.mark.parametrize("adapter", [Archive], indirect=True)
@pytest.mark.parametrize("reference", ["limited", "missing", "oversize"])
def test_archive_missing_proof(archive: str, client: TestClient, api: Api, reference: str) -> None:
    client.patch(
        f"/api/accounts/{api.default_account()}", json={"bankRef": reference}
    ).raise_for_status()
    response = client.post(archive, json=ALL)
    assert response.status_code == 502
    assert "archive boundary" in response.text
    assert client.get(archive + "/progress").json()["stage"] == "failed"
    assert not api.snapshot().transactions
    with closing(db.connect()) as c:
        assert c.execute("SELECT 1 FROM sync_coverage").fetchone() is None
        assert c.execute("SELECT 1 FROM sync_receipts").fetchone() is None


@pytest.mark.usefixtures("worker")
@pytest.mark.parametrize("adapter", [Archive], indirect=True)
def test_archive_per_account_question(
    archive: str, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    second = api.account("Second")
    cid = int(archive.split("/")[-2])
    client.patch(
        f"/api/accounts/{second}", json={"connectionId": cid, "bankRef": "ask"}
    ).raise_for_status()
    question = client.post(archive, json=ALL).json()
    saved = client.get(archive + "/progress").json()
    assert saved["committedSources"] == 1
    answer = {"code": "1234", "challengeId": question["challengeId"]}
    sms = f"/api/connections/{cid}/sms"
    monkeypatch.delenv("MONORI_SYNC_ARCHIVE")
    assert client.post(sms, json=answer).status_code == 422
    monkeypatch.setenv("MONORI_SYNC_ARCHIVE", "1")
    done = client.post(sms, json=answer).json()
    assert [r["requested"]["start"] for r in done["periods"]] == ["2018-01-01", "2021-06-01"]
    assert [r["outcome"] for r in done["periods"]] == ["complete", "empty"]
    assert client.post(f"{archive}/{saved['runId']}/resume").json() == done
    assert len(Archive.calls) == 2


def test_archive_gate_requires_capability(
    path: str, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    worker = MagicMock()
    monkeypatch.setattr(runtime, "get_runner", lambda: worker)
    monkeypatch.setenv("MONORI_SYNC_ARCHIVE", "1")
    assert client.post(path, json=ALL).status_code == 422
    worker.start.assert_not_called()
    assert client.get(path + "/progress").json() is None
    assert not Archive.calls


@pytest.mark.parametrize("adapter", [Archive], indirect=True)
@pytest.mark.usefixtures("archive")
def test_archive_advertisement(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def advertised() -> bool:
        options = client.get("/api/connections/available").json()
        item = next(option for option in options if option["bank"] == Archive.bank)
        return item.get("archiveSync") is True

    assert advertised()
    monkeypatch.delenv("MONORI_SYNC_ARCHIVE")
    assert not advertised()
    monkeypatch.setenv("MONORI_SYNC_ARCHIVE", "1")
    monkeypatch.delenv("MONORI_MANUAL_PERIODS")
    assert not advertised()


@pytest.mark.parametrize(
    ("day", "message"),
    [("invalid", "Invalid operation date"), ("2017-12-31", "Inconsistent archive rows")],
)
def test_corrupt_archive_view_cannot_be_filtered_into_completeness(day: str, message: str) -> None:
    plan = PullPlan.resolve("all_available", SNAPSHOT, BoundedArchive.capabilities)
    batch = SyncBatch(
        window=plan.period, rows=(), archive_start=date(2018, 1, 1), evidence="history_end"
    )
    result = PeriodResult(batch, None)
    result.rows.append(base.SyncRow(day, -100, "Cafe", "", "", ""))
    with pytest.raises(base.ConnectorError, match=message):
        manual_sync.checked_result(result, plan, 1)
