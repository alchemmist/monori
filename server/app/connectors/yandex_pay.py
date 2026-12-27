# Copyright (c) 2026

"""
Yandex Pay history connector and DOM parser.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
from datetime import UTC, date, datetime
from time import monotonic
from typing import TYPE_CHECKING, ClassVar, Literal, cast, override
from zoneinfo import ZoneInfo

from monori.server.app.connectors.bank_links import operation_ref
from monori.server.app.connectors.base import (
    ConnectorChallenge,
    ConnectorError,
    ConnectorParam,
    PublicConnectorError,
    SyncRow,
    register,
)
from monori.server.app.connectors.periods import PullPlan, SyncBatch, SyncCapabilities
from monori.server.app.connectors.playwright import (
    FrameLocator,
    Locator,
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
    PAY_CODE_LENGTH,
    YandexIdentity,
)
from monori.server.app.connectors.yandex_pin import (
    PAY_ALERT_SELECTOR,
    PIN_UNCHANGED,
    PIN_UNRECOGNIZED,
    StalledPinError,
)

if TYPE_CHECKING:
    from monori.common import JsonValue
    from monori.server.app.connectors.diagnostics import Stage

PAY_ALERT = "Yandex Pay showed an alert after confirmation. Check the Pay app before retrying."
PAY_EXPIRED = "Yandex Pay reported an expired code. Restart sign-in for a new code."
PAY_REJECTED = "Yandex Pay rejected the confirmation code. Restart sign-in and use the latest code."
PAY_RESEND = re.compile(
    r"^(?:resend(?: (?:sms|code|sms code))?|send (?:sms|code) again|"
    r"(?:отправить|получить|запросить) (?:код |смс |sms )?(?:ещ[её] раз|повторно|снова)|"
    r"(?:повторно |снова )?(?:отправить|получить|запросить) (?:новый |другой )?(?:код|смс|sms))$",
    re.IGNORECASE,
)
PAY_RESEND_FAILED = "Yandex Pay could not resend the SMS. Check the Pay app before retrying."
LOGIN_FAILED = "Yandex ID login did not reach payment history"
NO_TRANSACTIONS = "Yandex Pay returned no transactions"
PAY_LABELS = ("Pay card", "Карта Пэй", "Pay", "Пэй")
SPLIT_LABELS = ("Split", "Сплит")
SOURCE_MENUS = ("All cards and accounts", "\u0412\u0441\u0435 карты и счета")
HISTORY_CONTROLS = PAY_LABELS + SPLIT_LABELS + SOURCE_MENUS
FILTER_MISSING = "Yandex Pay account history filter is unavailable"
PAY_IDLE_POLLS = 3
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
    "SplitConnector",
    "YandexPayConnector",
    "history_pilot_capabilities",
    "history_years",
    "parse_amount",
    "parse_date",
    "parse_history_html",
    "parse_payment_item",
]


@register
class YandexPayConnector(YandexIdentity):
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
    FILTER_LABELS: ClassVar[tuple[str, ...]] = PAY_LABELS
    OTHER_LABELS: ClassVar[tuple[str, ...]] = SPLIT_LABELS
    use_transactions_page = True

    @override
    def ensure_logged_in(self, page: Page) -> None:
        """
        Authenticate with Yandex ID when the saved browser session expired.
        """
        self._submitted_pin = False
        try:
            self._authenticate(page)
            if (
                self._pending_pin
                and page.url.partition("?")[0] == self.HISTORY_URL
                and not page.locator(
                    "input:visible, [aria-invalid='true']:visible, " + PAY_ALERT_SELECTOR
                ).count()
                and any(
                    label.strip() in self.FILTER_LABELS
                    for label in page.locator("main:visible button:visible").all_inner_texts()
                )
            ):
                self.session = {**(self.session or {}), "pay_pin": self._pending_pin}
        finally:
            self._pending_pin = self._created_pin = None

    def _authenticate(self, page: Page) -> None:
        try:
            self._login(page)
        except StalledPinError:
            if not self._recover_pin_history(page):
                raise PublicConnectorError(PIN_UNCHANGED) from None
        except PlaywrightError:
            self.journey.mark("browser_error")
            raise PublicConnectorError(LOGIN_FAILED) from None

    def _recover_pin_history(self, page: Page) -> bool:
        """
        Probe the same session once, outside the authentication loop. Never drive a new form.
        """
        blockers = (
            "iframe:visible, [aria-busy='true']:visible, "
            f"[aria-invalid='true']:visible, {PAY_ALERT_SELECTOR}"
        )
        dialogs = ":is(dialog, [role='dialog']):visible"
        try:
            if not page.url.startswith("https://bank.yandex.ru/"):
                self.journey.mark("pay_offsite")
                return False
            if self._pin_prompt(page) != "Enter your Yandex Pay PIN.":
                self.journey.mark("pay_pin_not_entry")
                return False
            guards: tuple[tuple[str, Stage], ...] = (
                (f"[aria-invalid='true']:visible, {PAY_ALERT_SELECTOR}", "pay_alert"),
                ("[aria-busy='true']:visible", "pay_busy"),
                ("iframe:visible", "pay_frame"),
                (f"{dialogs}:not(:has(input[inputmode='none']:visible))", "pay_dialog"),
                ("input:not([inputmode='none']):visible", "pay_other_input"),
            )
            for selector, stage in guards:
                if page.locator(selector).count():
                    self.journey.mark(stage)
                    return False
            self.journey.mark("pay_pin_history_check")
            self._open_login_history(page)
            for _ in range(10):
                self.pause(page, 300)
                if (
                    page.url.partition("?")[0] != self.HISTORY_URL
                    or page.locator(f"input:visible, {dialogs}, {blockers}").count()
                ):
                    return False
                labels = page.locator("main:visible button:visible").all_inner_texts()
                if any(label.strip() in HISTORY_CONTROLS for label in labels):
                    self.journey.mark("pay_pin_history_ready")
                    return True
        except PlaywrightError:
            self.journey.mark("pay_pin_browser_error")
        return False

    def _open_login_history(self, page: Page) -> None:
        try:
            page.goto(self.HISTORY_URL, wait_until="domcontentloaded")
        except PlaywrightTimeoutError:
            self.journey.mark("navigation_timeout")
            if (
                page.url.partition("?")[0] != self.HISTORY_URL
                or page.query_selector("main") is None
            ):
                raise

    def pay_blocker(self, page: Page) -> Stage:
        """
        Identify a blocking control without recording any page text or values.
        """
        checks: tuple[tuple[str, Stage], ...] = (
            (f"{self.PIN_PANEL}:visible", "pay_pin_panel"),
            ("input[inputmode='none']:visible", "pay_keypad_input"),
            ("input[type='password']:visible", "pay_password_input"),
            ("input:visible", "pay_other_input"),
            ("dialog:visible, [role='dialog']:visible", "pay_dialog"),
            ("[aria-busy='true']:visible", "pay_busy"),
            ("iframe:visible", "pay_frame"),
            (PAY_ALERT_SELECTOR, "pay_alert"),
        )
        return next(
            (stage for selector, stage in checks if page.locator(selector).count()),
            "pay_prompt_visible",
        )

    def _idle_pay_page(self, page: Page) -> bool:
        """
        Never navigate away from another origin, an interactive form or a busy page.
        """
        if not page.url.startswith("https://bank.yandex.ru/"):
            self.journey.mark("pay_offsite")
            return False
        if page.locator(
            "input:visible, iframe:visible, dialog:visible, [role='dialog']:visible, "
            f"[aria-busy='true']:visible, {PAY_ALERT_SELECTOR}"
        ).count():
            self.journey.mark(self.pay_blocker(page))
            return False
        self.journey.mark("pay_idle")
        return True

    def _pay_error(self, page: Page, scope: Page | FrameLocator) -> str | None:
        if not self._pay_typed or not page.url.startswith("https://bank.yandex.ru/"):
            return None
        alerts = scope.locator(f"{PAY_ALERT_SELECTOR}, [aria-live]:visible")
        if not alerts.count():
            return None

        def matches(pattern: str) -> bool:
            expression = re.compile(pattern, re.IGNORECASE)
            return bool(alerts.filter(has_text=expression).count()) or any(
                scope.get_by_role(role, name=expression).count()
                for role in ("alert", "alertdialog")
            )

        if matches(
            r"срок действия кода ист[её]к|код (?:устарел|просрочен|ист[её]к)|"
            r"code (?:has )?expired"
        ):
            self.journey.mark("pay_code_expired")
            return PAY_EXPIRED
        if matches(
            r"неверный код|код (?:введ[её]н )?неверн|неправильный код|"
            r"(?:invalid|incorrect) code"
        ):
            self.journey.mark("pay_code_rejected")
            return PAY_REJECTED

        return None

    @staticmethod
    def _resend_control(scope: Page | FrameLocator) -> Locator | None:
        for role in ("button", "link"):
            control = scope.get_by_role(role, name=PAY_RESEND)
            if control.count() == 1:
                return control
        return None

    def _recover_pay_code(self, page: Page, scope: Page | FrameLocator) -> bool:
        error = self._pay_error(page, scope)
        if not error:
            return False
        control = self._resend_control(scope)
        if not control:
            if error == PAY_REJECTED and self.drive_code_step(page, scope, rejected=True):
                for _ in range(10):
                    self.pause(page, 500)
                    if self._pay_error(page, scope) != PAY_REJECTED:
                        return True
            raise PublicConnectorError(error)
        url = page.url
        prompt = (
            "Your Yandex Pay code expired. Select Resend SMS to request a new code."
            if error == PAY_EXPIRED
            else "Yandex Pay rejected the code. Select Resend SMS to request a new code."
        )
        try:
            button = control.element_handle(timeout=2000)
            try:
                answer = self.ask_sms(
                    ConnectorChallenge(
                        kind="code", prompt=prompt, code_length=PAY_CODE_LENGTH, can_resend=True
                    )
                )
                if answer != CODE_RESEND:
                    raise PublicConnectorError(error)
                if page.url != url or not button.is_visible():
                    return True
                if self._pay_error(page, scope) != error:
                    return True
                button.click(timeout=70000)
                self._pay_typed = False
                self.journey.mark("pay_resend")
                self.pause(page, 1000)
            finally:
                button.dispose()
        except PlaywrightError:
            raise PublicConnectorError(PAY_RESEND_FAILED) from None
        return True

    def _pay_retry(self, page: Page) -> bool:
        if not self._pay_typed:
            return False
        if self._recover_pay_code(page, page):
            return True
        iframe = page.locator("iframe")
        return bool(iframe.count() and self._recover_pay_code(page, iframe.first.content_frame))

    def _login_history_ready(self, page: Page, *, reopened: bool) -> bool:
        if page.url.partition("?")[0] != self.HISTORY_URL or page.query_selector("main") is None:
            return False
        if not reopened or not self._pay_typed:
            return True
        return any(page.get_by_text(label, exact=True).count() for label in HISTORY_CONTROLS)

    def _login(self, page: Page) -> None:
        self._pay_typed = False
        self._open_login_history(page)
        self.pause(page, 1500)
        reopened = False
        idle_url = ""
        idle = 0
        for _ in range(30):
            if self._pay_retry(page):
                idle = 0
                continue
            if self.drive_pin_step(page):
                idle = 0
                self.pause(page, 1500)
                continue
            if self._login_history_ready(page, reopened=reopened):
                return
            if self._handle_login_form(page):
                self._created_pin = self._pending_pin = None
                idle = 0
                continue
            if self._pay_typed and not reopened:
                url = page.url
                idle = idle + 1 if idle_url == url else 1
                idle_url = url
                if not self._idle_pay_page(page):
                    idle = 0
                if idle >= PAY_IDLE_POLLS:
                    reopened = True
                    self.journey.mark("pay_reopen")
                    self._open_login_history(page)
            elif not reopened and page.url.partition("?")[0] in {
                "https://bank.yandex.ru/",
                "https://bank.yandex.ru/my",
                "https://bank.yandex.ru/my/",
            }:
                reopened = True
                self.journey.mark("history_redirect")
                self._open_login_history(page)
            self.pause(page, 1500)
        reason = {
            "pay_alert": PAY_ALERT,
            "pay_keypad_input": PIN_UNRECOGNIZED,
            "pay_busy": "Yandex Pay was still loading. Retry sign-in later.",
            "pay_dialog": "Yandex Pay is waiting for a dialog. Check the Pay app before retrying.",
            "pay_frame": "Yandex Pay showed an unrecognized embedded sign-in form.",
            "pay_other_input": "Yandex Pay is waiting for an unrecognized input.",
        }.get(self.journey.last or "", LOGIN_FAILED)
        self.journey.mark("login_exhausted")
        raise PublicConnectorError(reason)

    def _handle_login_form(self, page: Page) -> bool:
        if "/auth/suggest" in page.url and self.choose_suggested_account(page):
            return True
        if self.choose_code_method(page):
            return True
        if not self.drive_auth_step(page):
            return False
        self.pause(page, 1500)
        return True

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
