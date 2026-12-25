# Copyright (c) 2026
"""
Exercise payment details in an offline, fully intercepted browser.
"""

import os
from datetime import UTC, datetime

import pytest

from monori.server.app.connectors.periods import PullPlan
from monori.server.app.connectors.yandex_pay import (
    SplitConnector,
    YandexPayConnector,
    history_pilot_capabilities,
)


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
@pytest.mark.parametrize(
    ("adapter", "label"), [(YandexPayConnector, "Pay card"), (SplitConnector, "Split")]
)
def test_payment_source_in_detail_only(
    adapter: type[YandexPayConnector], label: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MONORI_YANDEX_HISTORY_PILOT", "1")
    caps = history_pilot_capabilities()
    assert caps is not None
    plan = PullPlan.resolve("last_7_days", datetime(2024, 3, 6, 12, tzinfo=UTC), caps)
    html = """
      <meta charset="utf-8"><main><button class="isActive">LABEL</button>
      <h3>March 5, 2024</h3>
      <a aria-haspopup="true" href="/my/history?filterId=test&amp;modal=detail:one">
        <p>Shop</p><p>-100 ₽</p></a>
      <a aria-haspopup="true" href="/my/history?filterId=test&amp;modal=detail:two">
        <p>Other</p><p>-200 ₽</p></a>
      <a aria-haspopup="true" target="_self" href="?filterId=test&amp;modal=detail:three">
        <p>Third</p><p>-300 ₽</p></a>
      <h3>February 28, 2024</h3><a aria-haspopup="true" href="#old"><p>Old</p><p>-1 ₽</p></a>
      </main><div role="dialog" hidden></div><dialog></dialog><script>
      const dialog = document.querySelector('dialog');
      const start = location.href;
      for (const link of document.links) link.onclick = e => {
        e.preventDefault(); history.pushState(null,'',link.href);
        dialog.innerHTML = '<div>Получатель</div><div>Visa •• 9999</div>';
        if(link.href.endsWith('one'))
            dialog.innerHTML += '<div>Способ оплаты</div><div>Мир •• 0012</div>';
        if(link.href.endsWith('three')) setTimeout(() => {
            dialog.innerHTML += '<div>Карта оплаты: Visa •• 0042</div>';
        }, 550);
        dialog.showModal();
      };
      dialog.onclose = () => history.replaceState(null,'',start);
      </script>
    """
    html = html.replace("LABEL", label)
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=html))
        start = adapter.HISTORY_URL + "?filterId=test"
        page.goto(start)
        batch = adapter({}).download_period(page, plan)
        assert page.url == start
        assert [row.card for row in batch.rows] == ["*0012", "", "*0042"]
        browser.close()


_BASE_HTML = """
  <meta charset="utf-8"><main><button class="isActive">Pay card</button>
  <h3>March 5, 2024</h3>
  <a aria-haspopup="true" href="?filterId=test&amp;modal=detail:one">
    <p>Shop</p><p>-100 ₽</p></a>
  </main><div role="dialog" hidden></div><dialog></dialog>
  SCRIPT
"""


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_detail_waits_for_a_late_dialog_and_a_masked_card() -> None:
    from monori.server.app.connectors.yandex_pay import _detail_card

    script = """
    <script>
    const dialog = document.querySelector('dialog');
    const start = location.href;
    for (const link of document.links) link.onclick = e => {
      e.preventDefault();
      setTimeout(() => {
        history.pushState(null,'',link.href);
        dialog.innerHTML = '<div>Способ оплаты</div><div>Мир •• 0012</div>';
        dialog.showModal();
      }, 450);
    };
    dialog.onclose = () => history.replaceState(null,'',start);
    </script>
    """
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route(
            "**/*",
            lambda route: route.fulfill(
                content_type="text/html", body=_BASE_HTML.replace("SCRIPT", script)
            ),
        )
        page.goto(YandexPayConnector.HISTORY_URL + "?filterId=test")
        card, stage = _detail_card(page, "yandex_pay:history:test:detail:one")
        assert (card, stage) == ("*0012", "pay_card_found")
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_detail_reports_an_unmasked_source() -> None:
    from monori.server.app.connectors.yandex_pay import _detail_card

    script = """
    <script>
    const dialog = document.querySelector('dialog');
    const start = location.href;
    for (const link of document.links) link.onclick = e => {
      e.preventDefault();
      history.pushState(null,'',link.href);
      dialog.innerHTML = '<div>Способ оплаты</div><div>1111 2222</div>';
      dialog.showModal();
    };
    dialog.onclose = () => history.replaceState(null,'',start);
    </script>
    """
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route(
            "**/*",
            lambda route: route.fulfill(
                content_type="text/html", body=_BASE_HTML.replace("SCRIPT", script)
            ),
        )
        page.goto(YandexPayConnector.HISTORY_URL + "?filterId=test")
        card, stage = _detail_card(page, "yandex_pay:history:test:detail:one")
        assert (card, stage) == ("", "pay_card_missing")
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_detail_without_a_navigation_is_reported() -> None:
    from monori.server.app.connectors.yandex_pay import _detail_card

    script = """
    <script>
    const dialog = document.querySelector('dialog');
    for (const link of document.links) link.onclick = e => {
      e.preventDefault();
      dialog.innerHTML = '<div>Способ оплаты</div><div>Мир •• 0012</div>';
      dialog.showModal();
    };
    </script>
    """
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route(
            "**/*",
            lambda route: route.fulfill(
                content_type="text/html", body=_BASE_HTML.replace("SCRIPT", script)
            ),
        )
        page.goto(YandexPayConnector.HISTORY_URL + "?filterId=test")
        card, stage = _detail_card(page, "yandex_pay:history:test:detail:one")
        assert (card, stage) == ("", "pay_card_no_navigation")
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_detail_never_coming_back_is_a_read_failure() -> None:
    from monori.server.app.connectors.base import PublicConnectorError
    from monori.server.app.connectors.yandex_pay import _detail_card

    script = """
    <script>
    const dialog = document.querySelector('dialog');
    for (const link of document.links) link.onclick = e => {
      e.preventDefault();
      history.pushState(null,'',link.href);
      dialog.innerHTML = '<div>Способ оплаты</div><div>Мир •• 0012</div>';
      dialog.showModal();
    };
    </script>
    """
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route(
            "**/*",
            lambda route: route.fulfill(
                content_type="text/html", body=_BASE_HTML.replace("SCRIPT", script)
            ),
        )
        page.goto(YandexPayConnector.HISTORY_URL + "?filterId=test")
        with pytest.raises(PublicConnectorError):
            _detail_card(page, "yandex_pay:history:test:detail:one")
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_detail_reports_a_scoped_history_url() -> None:
    from monori.server.app.connectors.yandex_pay import _detail_card

    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route(
            "**/*",
            lambda route: route.fulfill(
                content_type="text/html", body=_BASE_HTML.replace("SCRIPT", "")
            ),
        )
        page.goto(
            YandexPayConnector.HISTORY_URL + "?filterId=test&modal=detail:one",
            wait_until="domcontentloaded",
        )
        card, stage = _detail_card(page, "yandex_pay:history:test:detail:one")
        assert (card, stage) == ("", "pay_card_scope")
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_detail_retries_once_while_a_dialog_is_busy() -> None:
    from monori.server.app.connectors.yandex_pay import _detail_card

    script = """
    <script>
    const dialog = document.querySelector('dialog');
    const start = location.href;
    dialog.innerHTML = '<div>loading</div>';
    dialog.showModal();
    setTimeout(() => dialog.close(), 300);
    for (const link of document.links) link.onclick = e => {
      e.preventDefault();
      history.pushState(null,'',link.href);
      dialog.innerHTML = '<div>Способ оплаты</div><div>Мир •• 0012</div>';
      dialog.showModal();
    };
    dialog.onclose = () => history.replaceState(null,'',start);
    </script>
    """
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route(
            "**/*",
            lambda route: route.fulfill(
                content_type="text/html", body=_BASE_HTML.replace("SCRIPT", script)
            ),
        )
        page.goto(YandexPayConnector.HISTORY_URL + "?filterId=test")
        card, stage = _detail_card(page, "yandex_pay:history:test:detail:one")
        assert (card, stage) == ("*0012", "pay_card_found")
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_card_enrichment_stops_when_the_budget_is_spent() -> None:
    """Skip card enrichment once the detail budget is gone, without opening a detail."""
    from monori.server.app.connectors.base import SyncRow
    from monori.server.app.connectors.yandex_pay import YandexPayConnector as Adapter

    rows = [SyncRow("2024-03-05T09:00:00", -100, "Shop", "", "", "")]
    rows[-1].bank_operation = "yandex_pay:history:test:detail:one"
    connector = Adapter({})
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route(
            "**/*",
            lambda route: route.fulfill(
                content_type="text/html", body=_BASE_HTML.replace("SCRIPT", "")
            ),
        )
        page.goto(YandexPayConnector.HISTORY_URL + "?filterId=test")
        assert connector._read_cards(page, list(rows), 0.0) == 0.0
        assert rows[-1].card == ""
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_panel_pin_answer_fails_when_the_field_never_clears() -> None:
    html = """
    <meta charset="utf-8">
    <dialog open><form>
      <h3>Введите ПИН-код для входа</h3>
      <input inputmode="none" value="9999">
    </form></dialog>
    """
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=html))
        page.goto(YandexPayConnector.HISTORY_URL + "?filterId=test", wait_until="domcontentloaded")
        connector = YandexPayConnector({}, session={"pay_pin": "0347"})
        connector.to_worker.put(("sms", "1234"))
        from monori.server.app.connectors.base import PublicConnectorError

        with pytest.raises(PublicConnectorError):
            connector._panel_answer(page, "heading")
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_panel_pin_answer_refuses_a_repeated_pin() -> None:
    html = """
    <meta charset="utf-8">
    <dialog open><form>
      <h3>Введите ПИН-код для входа</h3>
      <input inputmode="none">
    </form></dialog>
    """
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=html))
        page.goto(YandexPayConnector.HISTORY_URL + "?filterId=test", wait_until="domcontentloaded")
        connector = YandexPayConnector({})
        connector._submitted_pin = True
        from monori.server.app.connectors.base import PublicConnectorError

        with pytest.raises(PublicConnectorError):
            connector._panel_answer(page, "heading")
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_detail_rejects_an_unroutable_reference() -> None:
    from monori.server.app.connectors.yandex_pay import _detail_card

    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route(
            "**/*",
            lambda route: route.fulfill(
                content_type="text/html", body=_BASE_HTML.replace("SCRIPT", "")
            ),
        )
        page.goto(YandexPayConnector.HISTORY_URL + "?filterId=test")
        card, stage = _detail_card(page, "yandex_pay:history::detail:")
        assert (card, stage) == ("", "pay_card_scope")
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_detail_drifting_to_another_operation_is_a_read_failure() -> None:
    from monori.server.app.connectors.base import PublicConnectorError
    from monori.server.app.connectors.yandex_pay import _detail_card

    script = """
    <script>
    const dialog = document.querySelector('dialog');
    for (const link of document.links) link.onclick = e => {
      e.preventDefault();
      history.pushState(null,'',link.href);
      dialog.innerHTML = '<div>Получатель</div>';
      dialog.showModal();
      setTimeout(() => history.pushState(null,'',
          location.pathname + '?filterId=test&modal=detail:two'), 300);
      setTimeout(() => {
        dialog.innerHTML = '<div>Способ оплаты</div><div>Мир •• 0012</div>';
      }, 700);
    };
    </script>
    """
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route(
            "**/*",
            lambda route: route.fulfill(
                content_type="text/html", body=_BASE_HTML.replace("SCRIPT", script)
            ),
        )
        page.goto(YandexPayConnector.HISTORY_URL + "?filterId=test")
        with pytest.raises(PublicConnectorError):
            _detail_card(page, "yandex_pay:history:test:detail:one")
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_detail_returning_the_wrong_operation_is_a_read_failure() -> None:
    from monori.server.app.connectors.base import PublicConnectorError
    from monori.server.app.connectors.yandex_pay import _detail_card

    script = """
    <script>
    const dialog = document.querySelector('dialog');
    for (const link of document.links) link.onclick = e => {
      e.preventDefault();
      history.pushState(null,'',link.href);
      Object.defineProperty(dialog, 'innerText', { get() {
        history.replaceState(null,'',
            location.pathname + '?filterId=test&modal=detail:two');
        return 'Способ оплаты' + String.fromCharCode(10) + 'Мир •• 0012';
      }});
      dialog.showModal();
    };
    </script>
    """
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route(
            "**/*",
            lambda route: route.fulfill(
                content_type="text/html", body=_BASE_HTML.replace("SCRIPT", script)
            ),
        )
        page.goto(YandexPayConnector.HISTORY_URL + "?filterId=test")
        with pytest.raises(PublicConnectorError):
            _detail_card(page, "yandex_pay:history:test:detail:one")
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_busy_dialog_that_steals_the_url_is_a_read_failure() -> None:
    from monori.server.app.connectors.base import PublicConnectorError
    from monori.server.app.connectors.yandex_pay import _detail_card

    script = """
    <script>
    const dialog = document.querySelector('dialog');
    dialog.innerHTML = '<div>loading</div>';
    dialog.showModal();
    setTimeout(() => history.pushState(null,'',
        location.pathname + '?filterId=test&modal=detail:one'), 150);
    </script>
    """
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route(
            "**/*",
            lambda route: route.fulfill(
                content_type="text/html", body=_BASE_HTML.replace("SCRIPT", script)
            ),
        )
        page.goto(YandexPayConnector.HISTORY_URL + "?filterId=test")
        with pytest.raises(PublicConnectorError):
            _detail_card(page, "yandex_pay:history:test:detail:one")
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_detail_with_a_dialog_that_stays_busy_reports_pay_card_busy() -> None:
    from monori.server.app.connectors.yandex_pay import _detail_card

    script = """
    <script>
    const dialog = document.querySelector('dialog');
    dialog.innerHTML = '<div>loading</div>';
    dialog.showModal();
    for (const link of document.links) link.onclick = e => e.preventDefault();
    </script>
    """
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route(
            "**/*",
            lambda route: route.fulfill(
                content_type="text/html", body=_BASE_HTML.replace("SCRIPT", script)
            ),
        )
        page.goto(YandexPayConnector.HISTORY_URL + "?filterId=test")
        card, stage = _detail_card(page, "yandex_pay:history:test:detail:one")
        assert (card, stage) == ("", "pay_card_busy")
        browser.close()


@pytest.mark.skipif(os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium")
def test_detail_with_a_permanently_busy_dialog_reports_no_dialog() -> None:
    from monori.server.app.connectors.yandex_pay import _detail_card

    script = """
    <script>
    const dialog = document.querySelector('dialog');
    const start = location.href;
    dialog.onclose = () => history.replaceState(null,'',start);
    for (const link of document.links) link.onclick = e => {
      e.preventDefault();
      history.pushState(null,'',link.href);
      dialog.setAttribute('aria-busy','true');
      dialog.innerHTML = '<div aria-busy="true">loading…</div>';
      dialog.showModal();
    };
    </script>
    """
    with pytest.importorskip("playwright.sync_api").sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.route(
            "**/*",
            lambda route: route.fulfill(
                content_type="text/html", body=_BASE_HTML.replace("SCRIPT", script)
            ),
        )
        page.goto(YandexPayConnector.HISTORY_URL + "?filterId=test")
        card, stage = _detail_card(page, "yandex_pay:history:test:detail:one")
        assert (card, stage) == ("", "pay_card_no_dialog")
        browser.close()
