# Copyright (c) 2026
"""Coordinate browser login, code retries and history recovery for Pay and Split."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, ClassVar, override

from monori.server.app.connectors.base import (
    ConnectorChallenge,
    PublicConnectorError,
)
from monori.server.app.connectors.playwright import (
    FrameLocator,
    Locator,
    Page,
    PlaywrightError,
    PlaywrightTimeoutError,
)
from monori.server.app.connectors.yandex_identity import (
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
PAY_LABELS = ("Pay card", "Карта Пэй", "Pay", "Пэй")
SPLIT_LABELS = ("Split", "Сплит")
SOURCE_MENUS = ("All cards and accounts", "\u0412\u0441\u0435 карты и счета")
HISTORY_CONTROLS = PAY_LABELS + SPLIT_LABELS + SOURCE_MENUS
PAY_IDLE_POLLS = 3


class YandexLogin(YandexIdentity):
    """Drive the browser sign-in state machine until the history is available."""

    FILTER_LABELS: ClassVar[tuple[str, ...]] = PAY_LABELS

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
