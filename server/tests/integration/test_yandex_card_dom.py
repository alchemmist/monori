# Copyright (c) 2026
"""Exercise payment details in an offline, fully intercepted browser."""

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
