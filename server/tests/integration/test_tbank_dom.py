# Copyright (c) 2026
"""
Exercise the full sync pipeline in local Chromium with all requests intercepted.
"""

import os
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from monori.server.app.connectors import tbank_feed
from monori.server.app.connectors.base import ConnectorChallenge
from monori.server.app.connectors.periods import PullPlan, SyncPeriod
from monori.server.app.connectors.tbank_playwright import (
    TBankPlaywrightConnector,
    range_pilot_capabilities,
)
from monori.server.app.routers import connections
from monori.server.app.sync_runner import LocalRunner
from monori.server.tests.conftest import Api

if TYPE_CHECKING:
    from playwright.sync_api import Page, Route


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_dom_sync(client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    for flag in (
        "MONORI_MANUAL_PERIODS",
        "MONORI_TBANK_RANGE_PILOT",
    ):
        monkeypatch.setenv(flag, "1")
    monkeypatch.delenv("MONORI_TBANK_FIREFOX_CERT_DB", raising=False)
    monkeypatch.setattr(TBankPlaywrightConnector, "capabilities", range_pilot_capabilities())
    runner = LocalRunner()
    monkeypatch.setattr(connections, "get_runner", lambda: runner)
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


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
@pytest.mark.parametrize("archive", [False, True])
def test_statement_replay_recovers_bank_link_from_direct_feed(
    client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch, *, archive: bool
) -> None:
    monkeypatch.setenv("MONORI_MANUAL_PERIODS", "1")
    monkeypatch.setenv("MONORI_TBANK_RANGE_PILOT", "1")
    monkeypatch.delenv("MONORI_TBANK_FIREFOX_CERT_DB", raising=False)
    monkeypatch.setattr(TBankPlaywrightConnector, "capabilities", range_pilot_capabilities())
    monkeypatch.setattr(tbank_feed, "INITIAL_POLLS", 3)
    monkeypatch.setattr(tbank_feed, "POLL_MS", 20)
    runner = LocalRunner()
    monkeypatch.setattr(connections, "get_runner", lambda: runner)
    fixture = (Path(__file__).parents[1] / "fixtures" / "tbank_period.csv").read_text().splitlines()
    csv = quote(fixture[0] + "\n" + fixture[4] + "\n")
    export = f"""<div data-qa-type="desktop-pumba-export-operations">
      <a download="fixture.csv" href="data:text/csv,{csv}">
      <button data-qa-type="molecule-export-buttons-operations-menuItem-csv">CSV</button>
      </a></div>"""
    feed = """<meta charset="utf-8"><main>
      <div data-qa-type="atom-operations-feed-header"><h2>29 февраля 2024</h2></div>
      <a data-qa-type="atom-operations-feed-operation-root" href="/mybank/operations/123">
      <span data-qa-type="atom-operations-feed-operation-title">Refund</span>
      <span data-qa-type="atom-operations-feed-operation-amount">+5 ₽</span></a></main>"""
    if archive:
        feed = feed.replace("<a data-qa-type=", '<a data-date="2024-02-29T23:59:59" data-qa-type=')
    replay = False

    def offline(_connector: TBankPlaywrightConnector, page: "Page") -> None:
        def serve(route: "Route") -> None:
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
    assert updated.bank_url == "https://www.tbank.ru/mybank/operations/123"


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_click_unmarked_rows_without_a_visible_day(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tbank_feed, "INITIAL_POLLS", 2)
    monkeypatch.setattr(tbank_feed, "POLL_MS", 10)
    html = """<meta charset="utf-8"><section>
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
    </script></section>"""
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
    html = """<meta charset="utf-8"><main style="overflow: auto; height: 160px">
    <ul>
      <li><div data-qa-type="atom-operations-feed-header">
        <div><h2 style="margin:0">2024-99-99</h2></div></div></li>
      <li><a style="display:block;height:120px" data-qa-type="atom-operations-feed-operation-root"
        href="/mybank/operations/11">
        <span data-qa-type="atom-operations-feed-operation-title">Cafe</span>
        <h4><span data-qa-type="atom-operations-feed-operation-amount">−2,00 ₽</span></h4>
        <span data-qa-type="atom-operations-feed-operation-card">*0123</span>
        <span data-qa-type="atom-operations-feed-operation-subtitle">Food</span>
      </a></li>
    </ul></main>"""
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=html))
        page.goto(TBankPlaywrightConnector({}, account_ref="fixture").operations_url())
        from monori.server.app.connectors.base import PublicConnectorError
        from monori.server.app.connectors.tbank_feed import read_feed

        with pytest.raises(PublicConnectorError):
            read_feed(page, None, page.url)
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_missing_credential_and_quick_code_are_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(TBankPlaywrightConnector, "STEP_PAUSE_MS", 10)
    html = """<meta charset="utf-8">
    <form><input automation-id="phone-input"><input automation-id="pin-input"></form>"""
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=html))
        connector = TBankPlaywrightConnector({})
        page.goto("https://id.tbank.ru/auth/")
        from monori.server.app.connectors.base import ConnectorError
        from monori.server.app.connectors.tbank_playwright import _LoginState

        with pytest.raises(ConnectorError, match="missing phone"):
            connector._fill_credential(page, connector.SEL_PHONE, "phone")
        state = _LoginState(None)
        with pytest.raises(ConnectorError, match="missing quick-login code"):
            connector._enter_quick_code(page, state)
        browser.close()
