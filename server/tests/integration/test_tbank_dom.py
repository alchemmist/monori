# Copyright (c) 2026
"""
Exercise the full sync pipeline in local Chromium with all requests intercepted.
"""

import os
import time
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from monori.server.app.connectors import tbank_archive, tbank_feed
from monori.server.app.connectors.base import (
    ConnectorChallenge,
    ConnectorError,
    PublicConnectorError,
)
from monori.server.app.connectors.periods import PullPlan, SyncPeriod
from monori.server.app.connectors.tbank_feed import read_feed
from monori.server.app.connectors.tbank_login import _LoginState
from monori.server.app.connectors.tbank_playwright import (
    TBankPlaywrightConnector,
    range_pilot_capabilities,
)
from monori.server.app.routers import connections
from monori.server.app.routers import sync_runtime as runtime
from monori.server.app.sync_runner import LocalRunner
from monori.server.tests.conftest import Api

if TYPE_CHECKING:
    from playwright.sync_api import Page, Route


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_dom_sync(client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tbank_feed, "POLL_MS", 20)
    for flag in (
        "MONORI_MANUAL_PERIODS",
        "MONORI_TBANK_RANGE_PILOT",
    ):
        monkeypatch.setenv(flag, "1")
    monkeypatch.delenv("MONORI_TBANK_FIREFOX_CERT_DB", raising=False)
    monkeypatch.setattr(TBankPlaywrightConnector, "capabilities", range_pilot_capabilities())
    runner = LocalRunner()
    monkeypatch.setattr(runtime, "get_runner", lambda: runner)
    html = (Path(__file__).parents[1] / "fixtures" / "tbank_feed.html").read_text()

    def offline(_connector: TBankPlaywrightConnector, page: "Page") -> None:
        def serve(route: "Route") -> None:
            route.fulfill(content_type="text/html", body=html)

        page.route("**/*", serve)

    monkeypatch.setattr(TBankPlaywrightConnector, "ensure_logged_in", offline)
    cid = client.post(
        "/api/connections",
        json={
            "bank": "tbank",
            "kind": "playwright",
            "credentials": {"phone": "+70000000000", "password": "test"},
        },
    ).json()["id"]
    account = api.default_account()
    assert (
        client.patch(
            f"/api/accounts/{account}", json={"connectionId": cid, "bankRef": "fixture"}
        ).status_code
        == 200
    )
    choice = {
        "accountId": account,
        "period": {"kind": "custom", "start": "2024-02-29", "end": "2024-02-29"},
    }
    for counts in [(3, 0), (0, 3)]:
        response = client.post(f"/api/connections/{cid}/sync", json=choice)
        assert response.status_code == 200, response.text
        body = response.json()
        assert (body["inserted"], body["skipped"]) == counts
        assert body["periods"][0]["outcome"] == "partial"
    assert {(tx.currency, tx.card) for tx in api.snapshot().transactions} == {("RUB", "*0123")}
    expected = {
        f"https://www.tbank.ru/mybank/operations/{n}": amount
        for n, amount in [(11, -200), (12, -200), (13, 500)]
    }
    assert {tx.bank_url: tx.amount for tx in api.snapshot().transactions} == expected
    assert {
        tx["bankUrl"]: tx["amount"] for tx in client.get("/api/transactions").json()["rows"]
    } == expected

    csv = (Path(__file__).parents[1] / "fixtures" / "tbank_period.csv").read_text()
    html = f"""
    <div data-qa-type="desktop-pumba-export-operations">
        <a download="fixture.csv" href="data:text/csv,{quote(csv)}">
        <button data-qa-type="molecule-export-buttons-operations-menuItem-csv">CSV</button>
        </a></div>
        """
    replay = client.post(f"/api/connections/{cid}/sync", json=choice)
    assert replay.status_code == 200, replay.text
    assert (replay.json()["inserted"], replay.json()["skipped"]) == (0, 3)
    assert {tx.bank_url: tx.amount for tx in api.snapshot().transactions} == expected


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_grouped_feed_without_links_or_initial_heading(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tbank_feed, "POLL_MS", 20)
    monkeypatch.setenv("MONORI_TBANK_RANGE_PILOT", "1")
    caps = range_pilot_capabilities()
    assert caps is not None
    day = date(2024, 2, 29)
    plan = PullPlan.resolve(SyncPeriod(start=day, end=day), datetime(2024, 3, 1, tzinfo=UTC), caps)
    html = (Path(__file__).parents[1] / "fixtures" / "tbank_grouped.html").read_text()
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=html))
        connector = TBankPlaywrightConnector({}, account_ref="fixture")
        batch = connector.download_period(page, plan)
        browser.close()
    assert batch.evidence is None
    assert [row.amount for row in batch.rows] == [-9900, -200, -200, -200, 500, -300, -7700]
    stamp = int(datetime(2024, 2, 29, tzinfo=UTC).timestamp() * 1000)
    assert batch.rows[-2].bank_operation is None
    assert [row.bank_operation for row in batch.rows if row.bank_operation] == [
        f"tbank:detail:10000000000{n}:{stamp}" for n in (9, 2, 3, 4, 5, 7)
    ]


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_optional_phrase_after_sms(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MONORI_CONNECTOR_DEBUG", "1")
    monkeypatch.setattr(TBankPlaywrightConnector, "STEP_PAUSE_MS", 10)
    html = """
    <meta charset="utf-8">
    <form onsubmit="event.preventDefault(); advance()">
      <input automation-id="otp-input">
      <button automation-id="button-submit">Продолжить</button>
    </form>
    <script>
    function advance() {
      const form = document.querySelector('form');
      if (form.querySelector('input').value === '1234') {
        form.innerHTML = `<h2>Введите контрольную фразу</h2>
          <input type="text"><button>Продолжить</button>`;
      } else if (form.querySelector('input').value === 'Мой ответ 42') {
        form.remove(); history.pushState({}, '', '/mybank/');
      }
    }
    </script>
    """
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=html))
        connector = TBankPlaywrightConnector({})
        connector.to_worker.put(("sms", "1234"))
        connector.to_worker.put(("sms", "Wrong answer"))
        connector.to_worker.put(("sms", "Мой ответ 42"))
        connector.to_worker.put(("cancel", None))
        connector.ensure_logged_in(page)
        assert connector.is_logged_in(page)
        browser.close()
    captures = {file.stem for file in (tmp_path / "data").iterdir()}
    assert "tbank-01-open" in captures
    assert not {"tbank-step-00", "tbank-step-01"} & captures
    for expected in ("code", "phrase", "phrase"):
        kind, challenge = connector.from_worker.get_nowait()
        assert kind == "sms_required"
        assert isinstance(challenge, ConnectorChallenge)
        assert challenge.kind == expected


def _serve_archive(route: "Route", export: str) -> None:
    if "/api/history/batch" in route.request.url:
        item: dict[str, object] = {
            "id": "123",
            "account": "fixture",
            "status": "OK",
            "type": "Credit",
            "operationTime": {"milliseconds": 1709240399000},
            "description": "Refund",
            "accountAmount": {"value": 5, "currency": {"name": "RUB"}},
        }
        if "older" not in route.request.url:
            item = {
                **item,
                "id": "111",
                "description": "Before",
                "type": "Debit",
                "operationTime": 1709153999000,
                "accountAmount": {"value": 1, "currency": "RUB"},
            }
        route.fulfill(
            json=[
                {
                    "payload": {
                        "groups": [
                            {"items": [item, item, {**item, "account": "other", "id": "456"}]}
                        ]
                    }
                }
            ]
        )
        return
    route.fulfill(
        content_type="text/html",
        body=export
        + """<main style="height:4000px"></main>
        <script>fetch('/api/history/batch');
        window.onscroll=()=>fetch('/api/history/batch?older')</script>""",
    )
    return


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
@pytest.mark.parametrize(("archive", "bulk"), [(False, False), (True, False), (True, True)])
def test_statement_replay_recovers_bank_link_from_direct_feed(
    client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch, *, archive: bool, bulk: bool
) -> None:
    monkeypatch.setenv("MONORI_MANUAL_PERIODS", "1")
    monkeypatch.setenv("MONORI_TBANK_RANGE_PILOT", "1")
    monkeypatch.delenv("MONORI_TBANK_FIREFOX_CERT_DB", raising=False)
    monkeypatch.setattr(TBankPlaywrightConnector, "capabilities", range_pilot_capabilities())
    monkeypatch.setattr(tbank_feed, "INITIAL_POLLS", 3)
    monkeypatch.setattr(tbank_archive, "_START_POLLS", 4)
    monkeypatch.setattr(tbank_archive, "_IDLE_POLLS", 4)
    monkeypatch.setattr(tbank_feed, "POLL_MS", 20)
    runner = LocalRunner()
    monkeypatch.setattr(runtime, "get_runner", lambda: runner)
    fixture = (Path(__file__).parents[1] / "fixtures" / "tbank_period.csv").read_text().splitlines()
    csv = quote(fixture[0] + "\n" + fixture[4] + "\n")
    export = f"""
<div data-qa-type="desktop-pumba-export-operations">
      <a download="fixture.csv" href="data:text/csv,{csv}">
      <button data-qa-type="molecule-export-buttons-operations-menuItem-csv">CSV</button>
      </a></div>
"""
    feed = """
<meta charset="utf-8"><main>
      <div data-qa-type="atom-operations-feed-header"><h2>29 февраля 2024</h2></div>
      <a data-qa-type="atom-operations-feed-operation-root" href="/mybank/operations/123">
      <span data-qa-type="atom-operations-feed-operation-title">Refund</span>
      <span data-qa-type="atom-operations-feed-operation-amount">+5 ₽</span></a></main>
"""
    if archive:
        feed = feed.replace("<a data-qa-type=", '<a data-date="2024-02-29T23:59:59" data-qa-type=')
    replay = False

    def offline(_connector: TBankPlaywrightConnector, page: "Page") -> None:
        def serve(route: "Route") -> None:
            if bulk and replay:
                _serve_archive(route, export)
                return
            direct = "/operations/feed/?" in route.request.url
            route.fulfill(content_type="text/html", body=feed if direct and replay else export)

        page.route("**/*", serve)

    monkeypatch.setattr(TBankPlaywrightConnector, "ensure_logged_in", offline)
    cid = client.post(
        "/api/connections",
        json={
            "bank": "tbank",
            "kind": "playwright",
            "credentials": {"phone": "+70000000000", "password": "test"},
        },
    ).json()["id"]
    account = api.default_account()
    client.patch(
        f"/api/accounts/{account}", json={"connectionId": cid, "bankRef": "fixture"}
    ).raise_for_status()
    choice = {
        "accountId": account,
        "period": {"kind": "custom", "start": "2024-02-29", "end": "2024-02-29"},
    }
    path = f"/api/connections/{cid}/sync"
    if archive:
        choice["period"] = {"kind": "custom", "start": "2000-01-01", "end": "2024-02-29"}
    assert client.post(path, json=choice).json()["inserted"] == 1
    (original,) = api.snapshot().transactions
    assert original.bank_url is None
    replay = True
    if archive:
        monkeypatch.setattr(tbank_feed, "MAX_VIEWS", 4)
        export = export.replace(csv, quote("\n".join(fixture[:5]) + "\n"))
    assert client.post(path, json=choice).json()["inserted"] == (3 if archive else 0)
    updated = api.tx_by(original.id)
    assert updated.id == original.id
    assert updated.date == original.date
    if bulk:
        assert (
            updated.bank_url
            == "https://www.tbank.ru/mybank/operations/?operationId=123&operationTime=1709240399000"
        )
        assert sum(bool(tx.bank_url) for tx in api.snapshot().transactions) == 2
    else:
        assert updated.bank_url == "https://www.tbank.ru/mybank/operations/123"


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_click_unmarked_rows_without_a_visible_day(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tbank_feed, "INITIAL_POLLS", 2)
    monkeypatch.setattr(tbank_feed, "POLL_MS", 10)
    html = """
<meta charset="utf-8"><section>
    <div data-qa-type="atom-operations-feed-operation-root">
      <span data-qa-type="atom-operations-feed-operation-title">Cafe</span>
      <span data-qa-type="atom-operations-feed-operation-amount">-2 ₽</span></div>
    <script>
    const base = location.href;
    const list = document.querySelector('section');
    list.prepend(list.firstElementChild.cloneNode(true));
    list.onclick = e => {
      const u = new URL(base);
      u.searchParams.set('operationId', e.target === list.firstElementChild ? '11' : '12');
      u.searchParams.set('operationTime', '1709240400000');
      history.replaceState(null, '', u);
    };
    document.onkeydown = e => {if (e.key === 'Escape') history.replaceState(null, '', base)};
    </script></section>
"""
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=html))
        url = TBankPlaywrightConnector({}, account_ref="fixture").operations_url()
        page.goto(url)
        rows = tbank_feed.read_feed(page, None, url)
        assert page.url == url
        browser.close()
    assert [r.bank_operation for r in rows] == [f"tbank:detail:{n}:1709240400000" for n in (11, 12)]
    assert {r.date for r in rows} == {"2024-03-01T00:00:00"}


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_feed_with_an_out_of_range_iso_day_header_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MONORI_TBANK_RANGE_PILOT", "1")
    html = """
<meta charset="utf-8"><main style="overflow: auto; height: 160px">
    <ul>
      <li><div data-qa-type="atom-operations-feed-header">
        <div><h2 style="margin:0">2024-99-99</h2></div></div></li>
      <li><a style="display:block;height:120px" data-qa-type="atom-operations-feed-operation-root"
        href="/mybank/operations/11">
        <span data-qa-type="atom-operations-feed-operation-title">Cafe</span>
        <h4><span data-qa-type="atom-operations-feed-operation-amount">\u22122,00 ₽</span></h4>
        <span data-qa-type="atom-operations-feed-operation-card">*0123</span>
        <span data-qa-type="atom-operations-feed-operation-subtitle">Food</span>
      </a></li>
    </ul></main>
"""
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=html))
        page.goto(TBankPlaywrightConnector({}, account_ref="fixture").operations_url())

        with pytest.raises(PublicConnectorError):
            read_feed(page, None, page.url)
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_missing_credential_and_quick_code_are_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(TBankPlaywrightConnector, "STEP_PAUSE_MS", 10)
    html = """
<meta charset="utf-8">
    <form><input automation-id="phone-input"><input automation-id="pin-input"></form>
"""
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=html))
        connector = TBankPlaywrightConnector({})
        page.goto("https://id.tbank.ru/auth/")
        with pytest.raises(ConnectorError, match="missing phone"):
            connector._fill_credential(page, connector.SEL_PHONE, "phone")
        state = _LoginState(None)
        with pytest.raises(ConnectorError, match="missing quick-login code"):
            connector._enter_quick_code(page, state)
        browser.close()


_AUTH = "https://id.tbank.ru/auth/"


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_login_reports_a_raw_browser_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(TBankPlaywrightConnector, "STEP_PAUSE_MS", 10)
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        requests: list[str] = []

        def serve(route: "Route") -> None:
            if requests:
                route.abort()
            else:
                requests.append(route.request.url)
                route.fulfill(
                    content_type="text/html",
                    body=("<meta charset='utf-8'><main><h2>Введите контрольную фразу</h2></main>"),
                )

        page.route("**/*", serve)
        connector = TBankPlaywrightConnector({})

        with pytest.raises(PublicConnectorError):
            connector.ensure_logged_in(page)
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_home_navigation_timeout_is_reraised() -> None:
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.set_default_timeout(500)

        def stall(route: "Route") -> None:

            time.sleep(1.5)
            route.fulfill(content_type="text/html", body="<meta charset='utf-8'>")

        page.route("**/*", stall)
        connector = TBankPlaywrightConnector({})

        with pytest.raises(PublicConnectorError):
            connector._open_home(page)
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_home_with_no_phone_field_after_a_timeout_reports_entry_failure() -> None:
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.set_default_timeout(700)
        requests: list[str] = []

        def stall(route: "Route") -> None:

            requests.append(route.request.url)
            if len(requests) > 1:
                time.sleep(1.5)
            route.fulfill(content_type="text/html", body="<meta charset='utf-8'>")

        page.route("**/*", stall)
        page.goto(_AUTH, wait_until="domcontentloaded")
        connector = TBankPlaywrightConnector({})

        with pytest.raises(PublicConnectorError):
            connector._navigate_home(page)
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_phrase_without_a_single_field_expires_the_login() -> None:
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route(
            "**/*",
            lambda route: route.fulfill(content_type="text/html", body="<meta charset='utf-8'>"),
        )
        page.goto(_AUTH, wait_until="domcontentloaded")
        connector = TBankPlaywrightConnector({})
        page.set_default_timeout(700)
        connector.to_worker.put(("sms", "anything"))

        with pytest.raises(PublicConnectorError):
            connector._submit_phrase(page)
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_period_login_stops_promptly_once_cancelled() -> None:
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route(
            "**/*",
            lambda route: route.fulfill(content_type="text/html", body="<meta charset='utf-8'>"),
        )
        page.goto(_AUTH, wait_until="domcontentloaded")
        connector = TBankPlaywrightConnector({})
        connector.cancelled.set()

        with pytest.raises(PublicConnectorError):
            connector._finish_period_login(page, "https://www.tbank.ru/operations/")
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_period_login_breaks_out_when_the_page_leaves_auth_midway() -> None:
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()

        def serve(route: "Route") -> None:
            if "mybank" in route.request.url:
                route.fulfill(
                    content_type="text/html",
                    body="<meta charset='utf-8'><h1>Home</h1>",
                )
            else:
                route.fulfill(
                    content_type="text/html",
                    body=(
                        "<meta charset='utf-8'><p>auth</p><script>"
                        "setTimeout(() => location.replace('https://www.tbank.ru/mybank/'), 350)"
                        "</script>"
                    ),
                )

        page.route("**/*", serve)
        page.goto(_AUTH, wait_until="domcontentloaded")
        connector = TBankPlaywrightConnector({})
        connector._finish_period_login(page, "https://www.tbank.ru/operations/")
        assert page.url == "https://www.tbank.ru/mybank/"
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_period_login_reports_failure_when_sso_never_completes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(TBankPlaywrightConnector, "STEP_PAUSE_MS", 10)
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route(
            "**/*",
            lambda route: route.fulfill(content_type="text/html", body="<meta charset='utf-8'>"),
        )
        page.goto(_AUTH, wait_until="domcontentloaded")
        connector = TBankPlaywrightConnector({})
        connector.__dict__["_skipped_sign_in"] = True

        with pytest.raises(PublicConnectorError):
            connector._finish_period_login(page, "https://www.tbank.ru/operations/")
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_feed_failure_reports_cancel_and_falls_back_to_a_linkless_feed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tbank_feed, "POLL_MS", 20)
    monkeypatch.setattr(TBankPlaywrightConnector, "STEP_PAUSE_MS", 10)
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route(
            "**/*",
            lambda route: route.fulfill(
                content_type="text/html", body="<meta charset='utf-8'><p>no feed</p>"
            ),
        )
        url = "https://www.tbank.ru/operations/?account=fixture"
        page.goto(url, wait_until="domcontentloaded")

        connector = TBankPlaywrightConnector({})
        connector.cancelled.set()

        with pytest.raises(PublicConnectorError):
            connector._read_operations(page, None, url)

        connector2 = TBankPlaywrightConnector({})
        with pytest.raises(tbank_feed.FeedUnavailableError):
            connector2._read_operations(page, None, url)
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_access_denied_probe_survives_a_dead_page() -> None:
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route(
            "**/*",
            lambda route: route.fulfill(content_type="text/html", body="<meta charset='utf-8'>"),
        )
        connector = TBankPlaywrightConnector({})
        browser.close()
        assert connector._access_denied(page) == ""


def _range_plan(
    monkeypatch: pytest.MonkeyPatch | None = None,
) -> "PullPlan":
    if monkeypatch is not None:
        monkeypatch.setenv("MONORI_TBANK_RANGE_PILOT", "1")
    caps = range_pilot_capabilities()
    assert caps is not None
    day = date(2024, 2, 29)
    return PullPlan.resolve(SyncPeriod(start=day, end=day), datetime(2024, 3, 1, tzinfo=UTC), caps)


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_read_period_breaks_when_scope_drifts_after_a_transient_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tbank_feed, "INITIAL_POLLS", 1)
    monkeypatch.setattr(tbank_feed, "POLL_MS", 10)
    plan = _range_plan(monkeypatch)
    no_feed = (
        "<meta charset='utf-8'><p>no feed</p><script>"
        "setTimeout(() => history.replaceState("
        "null, '', 'https://www.tbank.ru/mybank/operations/'), 300)"
        "</script>"
    )

    def serve(route: "Route") -> None:
        if "/feed/" in route.request.url:
            route.abort("connectionreset")
        else:
            route.fulfill(content_type="text/html", body=no_feed)

    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route("**/*", serve)
        url = TBankPlaywrightConnector.URL_OPERATIONS + "?account=fixture"
        page.goto(url, wait_until="domcontentloaded")
        connector = TBankPlaywrightConnector({})

        with pytest.raises(PublicConnectorError):
            connector._read_period(page, plan, url)
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_download_period_reports_cancel_after_the_feed_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tbank_feed, "INITIAL_POLLS", 1)
    monkeypatch.setattr(tbank_feed, "POLL_MS", 10)
    plan = _range_plan(monkeypatch)
    no_feed = "<meta charset='utf-8'><p>no feed</p>"
    connector = TBankPlaywrightConnector({}, account_ref="fixture")

    def serve(route: "Route") -> None:
        if "/feed/" in route.request.url:
            connector.cancelled.set()
        route.fulfill(content_type="text/html", body=no_feed)

    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route("**/*", serve)
        url = connector.operations_url(plan)
        page.goto(url, wait_until="domcontentloaded")

        with pytest.raises(PublicConnectorError):
            connector.download_period(page, plan)
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_open_period_reports_cancel_during_a_home_redirect() -> None:
    home = "<meta charset='utf-8'><p>home</p>"
    detour = (
        "<meta charset='utf-8'><script>location.replace('https://www.tbank.ru/mybank/')</script>"
    )

    home_url = TBankPlaywrightConnector.URL_HOME

    def serve(route: "Route") -> None:
        if route.request.url == home_url:
            route.fulfill(content_type="text/html", body=home)
        else:
            route.fulfill(content_type="text/html", body=detour)

    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route("**/*", serve)
        connector = TBankPlaywrightConnector({})
        connector.cancelled.set()

        with pytest.raises(PublicConnectorError):
            connector._open_period(page, "https://www.tbank.ru/operations/?account=fixture")
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_download_csv_reports_cancel_when_the_feed_hits_its_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tbank_feed, "MAX_SECONDS", 0)
    html = (Path(__file__).parents[1] / "fixtures" / "tbank_grouped.html").read_text()

    def serve(route: "Route") -> None:
        route.fulfill(content_type="text/html", body=html)

    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route("**/*", serve)
        url = TBankPlaywrightConnector({}, account_ref="fixture").operations_url()
        page.goto(url, wait_until="domcontentloaded")
        connector = TBankPlaywrightConnector({})
        connector.cancelled.set()

        with pytest.raises(PublicConnectorError):
            connector.download_and_parse(page, None)
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
@pytest.mark.parametrize("confirmed", [True, False])
def test_large_bank_response_requires_route_confirmation_for_alternate_id(
    monkeypatch: pytest.MonkeyPatch, *, confirmed: bool
) -> None:
    monkeypatch.setattr(tbank_archive, "_IDLE_POLLS", 1)
    url = "https://www.tbank.ru/mybank/operations/?account=fixture"
    stamp = int(datetime(2024, 2, 29, 20, 59, 59, tzinfo=UTC).timestamp() * 1000)
    items = [
        {
            "operationId": "opaque",
            "id": str(i),
            "account": "fixture",
            "status": "OK",
            "operationTime": {"milliseconds": stamp + i},
            "description": "Refund",
            "type": "Credit",
            "accountAmount": {"value": 5, "currency": "RUB"},
        }
        for i in range(313)
    ]
    links = "".join(
        '<a data-qa-type="atom-operations-feed-operation-root" '
        f'href="?operationId={i if confirmed else i + 500}&operationTime={stamp + i}">'
        '<span data-qa-type="atom-operations-feed-operation-title">Refund</span>'
        '<span data-qa-type="atom-operations-feed-operation-amount">+5 ₽</span></a>'
        for i in range(4)
    )

    def serve(route: "Route") -> None:
        if route.request.url.endswith("/batch"):
            route.fulfill(json={"payload": items, "padding": "x" * (8 * 1024 * 1024)})
        else:
            route.fulfill(
                content_type="text/html",
                body=f'<meta charset="utf-8"><main>{links}</main><script>fetch("/batch")</script>',
            )

    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route("**/*", serve)
        with tbank_archive.archive_links(page, url, "fixture", lambda: False) as collect:
            page.goto(url)
            rows = collect()
        browser.close()
    assert len(rows) == (len(items) if confirmed else 0)
