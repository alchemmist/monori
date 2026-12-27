# Copyright (c) 2026

"""
Yandex Pay history connector and DOM parser.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
from datetime import UTC, date, datetime
from time import monotonic
from typing import TYPE_CHECKING, ClassVar, Literal, cast, override
from zoneinfo import ZoneInfo

from monori.server.app.connectors.bank_links import operation_ref
from monori.server.app.connectors.base import (
    ConnectorError,
    ConnectorParam,
    PublicConnectorError,
    SyncRow,
    register,
)
from monori.server.app.connectors.periods import PullPlan, SyncBatch, SyncCapabilities
from monori.server.app.connectors.playwright import (
    Page,
    PlaywrightError,
    PlaywrightTimeoutError,
)
from monori.server.app.connectors.yandex_cards import HISTORY_READ_FAILED, _detail_card
from monori.server.app.connectors.yandex_feed import (
    HISTORY_FORMAT_CHANGED,
    _Feed,
    _HistoryHtmlParser,
    _UncertainHistoryError,
    history_years,
    parse_amount,
    parse_date,
    parse_history_html,
    parse_payment_item,
)
from monori.server.app.connectors.yandex_identity import (
    AUTH_REJECTED,
    CODE_RESEND,
)
from monori.server.app.connectors.yandex_login import (
    LOGIN_FAILED,
    PAY_ALERT,
    PAY_EXPIRED,
    PAY_LABELS,
    PAY_REJECTED,
    PAY_RESEND_FAILED,
    SOURCE_MENUS,
    SPLIT_LABELS,
    YandexLogin,
)
from monori.server.app.connectors.yandex_pin import StalledPinError

if TYPE_CHECKING:
    from monori.common import JsonValue

NO_TRANSACTIONS = "Yandex Pay returned no transactions"
FILTER_MISSING = "Yandex Pay account history filter is unavailable"
HISTORY_VIEW_LIMIT = 200
HISTORY_TIMEOUT_SECONDS = 120
CARD_BUDGET_SECONDS = 90.0
HISTORY_POLL_MS = (150, 300, 600, 1200, 2400)


def history_pilot_capabilities() -> SyncCapabilities | None:
    """Keep the unverified feed out of the default sync path."""
    if os.getenv("MONORI_YANDEX_HISTORY_PILOT") != "1":
        return None
    return SyncCapabilities(
        timezone=ZoneInfo("Europe/Moscow"),
        selection="newest_first",
        history="unknown",
        resume="replay",
    )


__all__ = [
    "AUTH_REJECTED",
    "CODE_RESEND",
    "PAY_ALERT",
    "PAY_EXPIRED",
    "PAY_REJECTED",
    "PAY_RESEND_FAILED",
    "SplitConnector",
    "StalledPinError",
    "YandexPayConnector",
    "history_pilot_capabilities",
    "history_years",
    "parse_amount",
    "parse_date",
    "parse_history_html",
    "parse_payment_item",
]


@register
class YandexPayConnector(YandexLogin):
    """
    Synchronize transactions from the authenticated Yandex Pay history.
    """

    bank = "yandex_pay"
    kind = "playwright"
    label = "Yandex Pay (browser sync)"
    debug_name = "yandex-pay"
    checkpoint_login = True
    capabilities = history_pilot_capabilities()
    single_source = True
    connection_params: ClassVar[list[ConnectorParam]] = [
        ConnectorParam(name="phone", label="Phone", required=True),
        ConnectorParam(
            name="yandex_account",
            label="Yandex account email or login (optional)",
        ),
        ConnectorParam(name="password", label="Password", secret=True, required=True),
    ]
    account_params: ClassVar[list[ConnectorParam]] = []
    TRANSACTIONS_URL = "https://bank.yandex.ru/my/transactions-history"
    OTHER_LABELS: ClassVar[tuple[str, ...]] = SPLIT_LABELS
    use_transactions_page = True

    def _check_history(self, page: Page) -> None:
        expected = getattr(self, "_feed_url", self.HISTORY_URL)
        if page.url.partition("?")[0] != expected or page.query_selector("main") is None:
            self.journey.mark("history_lost")
            raise PublicConnectorError(LOGIN_FAILED)
        if expected == self.TRANSACTIONS_URL and page.url != self._selected_url:
            raise PublicConnectorError(FILTER_MISSING)
        if not self.account_filter_active(page):
            raise PublicConnectorError(FILTER_MISSING)

    def _history_ready(self, page: Page) -> bool:
        self._check_history(page)
        return page.locator("main [aria-busy='true']").count() == 0

    def _observe_history(
        self, page: Page, feed: _Feed, today: date, zone: ZoneInfo
    ) -> Literal["wait", "scroll", "stop", "midnight"]:
        if not self._history_ready(page):
            self.journey.mark("feed_busy")
            return "wait"
        try:
            html = page.content()
        except PlaywrightError:
            if not self._history_ready(page):
                return "wait"
            html = page.content()
        self._check_history(page)
        if datetime.now(zone).date() != today:
            return "midnight"
        try:
            return feed.observe(html, today)
        except _UncertainHistoryError as error:
            self.journey.mark(error.stage)
            return "stop"

    def _mark_stalled(self, feed: _Feed) -> None:
        if self.journey.last != "feed_busy":
            self.journey.mark("feed_stalled" if feed.previous else "feed_no_items")
        logging.getLogger(__name__).info("Yandex Pay history: source_stalled")

    def _read_cards(self, page: Page, rows: list[SyncRow], budget: float) -> float:
        """Enrich fresh rows before virtualization recycles their anchors."""
        for row in rows:
            if budget <= 0 or self.cancelled.is_set():
                break
            ref = row.bank_operation
            if row.card or not ref or not ref.startswith("yandex_pay:history:"):
                continue
            start = monotonic()
            row.card, stage = _detail_card(page, ref)
            self._check_history(page)
            self.journey.mark(stage)
            budget -= monotonic() - start
        return budget

    def _read_period(self, page: Page, plan: PullPlan, today: date) -> SyncBatch | None:
        feed = _Feed(plan.period)
        card_budget = CARD_BUDGET_SECONDS
        deadline = monotonic() + HISTORY_TIMEOUT_SECONDS
        for view in range(HISTORY_VIEW_LIMIT):
            for delay in HISTORY_POLL_MS:
                if self.cancelled.is_set():
                    msg = "History sync cancelled"
                    raise ConnectorError(msg)
                if monotonic() >= deadline:
                    self.journey.mark("feed_deadline")
                    return feed.result()
                self.pause(page, delay)
                first = len(feed.rows)
                action = self._observe_history(page, feed, today, plan.capabilities.timezone)
                if action == "midnight":
                    return None
                remaining = self._read_cards(page, feed.rows[first:], card_budget)
                deadline += card_budget - remaining
                card_budget = remaining
                if action == "stop":
                    return feed.result()
                if action == "scroll":
                    if view + 1 < HISTORY_VIEW_LIMIT and not self.cancelled.is_set():
                        self._scroll_feed(page)
                    break
            else:
                self._mark_stalled(feed)
                return feed.result()
        return feed.result()

    @override
    def download_period(self, page: Page, plan: PullPlan) -> SyncBatch:
        """Collect before scrolling. Reopen once if relative headings cross midnight."""
        try:
            return self._download_period(page, plan)
        except PlaywrightError:
            raise PublicConnectorError(HISTORY_READ_FAILED) from None

    def _scroll_feed(self, page: Page) -> None:
        nested = page.evaluate(
            """
            () => {
                const items = document.querySelectorAll('main a[aria-haspopup="true"]');
                let node = items[items.length - 1]?.parentElement;
                while (node && node !== document.scrollingElement) {
                    if (node.scrollHeight > node.clientHeight && node.clientHeight > 0 &&
                        ['scroll', 'auto', 'overlay'].includes(getComputedStyle(node).overflowY)) {
                        node.scrollTo({top: node.scrollHeight, behavior: 'instant'});
                        return true;
                    }
                    node = node.parentElement;
                }
                const root = document.scrollingElement ?? document.body;
                window.scrollTo(0, root.scrollHeight);
                return false;
            }
            """
        )
        self.journey.mark("feed_nested_scroll" if nested else "feed_window_scroll")

    def _open_transactions(self, page: Page) -> bool:
        page.goto(self.TRANSACTIONS_URL, wait_until="domcontentloaded")
        self.pause(page, 1500)
        if page.url.partition("?")[0] != self.TRANSACTIONS_URL:
            if page.url.partition("?")[0] != self.HISTORY_URL:
                raise PublicConnectorError(HISTORY_READ_FAILED)
            return False
        try:
            self.select_account_filter(page)
            self._selected_url = page.url
            self._feed_url = self.TRANSACTIONS_URL
            self._check_history(page)
        except PublicConnectorError as error:
            if str(error) != FILTER_MISSING:
                raise
            return False
        return page.locator("main a[aria-haspopup='true']").count() > 0

    def _download_period(self, page: Page, plan: PullPlan) -> SyncBatch:
        for attempt in range(2):
            pilot = (
                self.use_transactions_page
                and os.environ.get("MONORI_YANDEX_TRANSACTIONS_PAGE") == "1"
            )
            if pilot and self._open_transactions(page):
                self.journey.mark("feed_transactions")
            else:
                self._feed_url = self.HISTORY_URL
                if attempt or pilot:
                    page.goto(self.HISTORY_URL, wait_until="domcontentloaded")
                if pilot:
                    self.journey.mark("feed_history_fallback")
                    self.pause(page, 1500)
                self.select_account_filter(page)
            today = datetime.now(plan.capabilities.timezone).date()
            result = self._read_period(page, plan, today)
            if result is not None:
                return result
        return SyncBatch(window=plan.period, rows=())

    @override
    def download_and_parse(self, page: Page, _since: str | None) -> list[SyncRow]:
        """
        Load all lazily rendered history items and parse their visible fields.
        """
        page.goto(self.HISTORY_URL, wait_until="domcontentloaded")
        self.pause(page, 1500)
        if page.url.partition("?")[0] != self.HISTORY_URL:
            raise PublicConnectorError(LOGIN_FAILED)
        self.select_account_filter(page)
        previous = 0
        for _ in range(60):
            count = page.locator("main a[aria-haspopup='true']").count()
            self._scroll_feed(page)
            self.pause(page, 750)
            current = page.locator("main a[aria-haspopup='true']").count()
            if current == previous and current == count:
                break
            previous = current
        if page.url.partition("?")[0] != self.HISTORY_URL:
            raise PublicConnectorError(LOGIN_FAILED)
        if not self.account_filter_active(page):
            raise PublicConnectorError(FILTER_MISSING)
        parser = _HistoryHtmlParser()
        parser.feed(page.content())
        payload = parser.items
        today = datetime.now(UTC).date()
        date_texts = [str(item.get("date", "")) for item in payload]
        years = history_years(date_texts, year=today.year, reference_date=today)
        rows: list[SyncRow] = []
        for item, item_year, anchor in zip(payload, years, parser.anchors, strict=True):
            titles = [str(value) for value in cast("list[JsonValue]", item.get("titles", []))]
            amount = str(item.get("amount", ""))
            date_text = str(item.get("date", ""))
            if not titles or not titles[0] or not amount or not date_text:
                raise PublicConnectorError(HISTORY_FORMAT_CHANGED)
            titles.append(amount)
            try:
                row = parse_payment_item(titles, [date_text], year=item_year, reference_date=today)
                row.card = str(item.get("card", ""))
                row.bank_operation = operation_ref("yandex_pay", anchor)
            except (ConnectorError, ValueError) as error:
                raise PublicConnectorError(HISTORY_FORMAT_CHANGED) from error
            rows.append(row)
        if not rows:
            raise PublicConnectorError(NO_TRANSACTIONS)
        self._read_cards(page, rows, CARD_BUDGET_SECONDS)
        return rows

    @classmethod
    def select_account_filter(cls, page: Page) -> None:
        """
        Limit the history view to the requested account.
        """
        if cls.account_filter_active(page):
            return
        excluded = ':is(nav, [role="navigation"], a[href], :disabled, [aria-disabled="true"])'
        candidates = page.locator(f":visible:not({excluded}):not({excluded} *)")
        for title in SOURCE_MENUS:
            with contextlib.suppress(PlaywrightTimeoutError):
                page.get_by_text(title, exact=True).and_(candidates).first.click(timeout=1_250)
                break
        for label in cls.FILTER_LABELS:
            with contextlib.suppress(Exception):
                page.get_by_text(label, exact=True).and_(candidates).first.click(timeout=2_500)
                page.wait_for_timeout(750)
                if cls.account_filter_active(page):
                    return
        raise PublicConnectorError(FILTER_MISSING)

    @classmethod
    def account_filter_active(cls, page: Page) -> bool:
        """
        Return whether the requested history filter is active.
        """
        transactions = page.url.partition("?")[0] == cls.TRANSACTIONS_URL
        if transactions and not cls.use_transactions_page:
            return False
        return bool(
            page.evaluate(
                """
                data => {
                    const [labels, other, transactions] = JSON.parse(data);
                    if (transactions) {
                        const params = new URL(location.href).searchParams;
                        const ids = params.getAll('selectedSourceFilterId');
                        if (ids.length !== 1 || !/^<SOURCE>::WALLET_[a-zA-Z0-9_-]+$/.test(ids[0])) {
                            return false;
                        }
                    }
                    const active = [...document.querySelectorAll('main button')].filter(button =>
                        !button.closest('nav, [role="navigation"], [role="menu"]') &&
                        button.getClientRects().length && (button.disabled ||
                        button.className.includes('isActive') ||
                        button.getAttribute('aria-pressed') === 'true'));
                    return active.some(button => labels.includes(button.innerText.trim())) &&
                        !active.some(button => other.includes(button.innerText.trim()));
                }
                """,
                json.dumps([cls.FILTER_LABELS, cls.OTHER_LABELS, transactions]),
            )
        )


@register
class SplitConnector(YandexPayConnector):
    """
    Read only Split operations through Yandex Pay history.
    """

    bank = "split"
    label = "Split (browser sync)"
    debug_name = "split"
    FILTER_LABELS: ClassVar[tuple[str, ...]] = SPLIT_LABELS
    OTHER_LABELS: ClassVar[tuple[str, ...]] = PAY_LABELS
    use_transactions_page = False
