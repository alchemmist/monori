# Copyright (c) 2026
"""Resolve Yandex identity selection and sign-in challenges."""

from __future__ import annotations

import re

from monori.server.app.connectors.base import (
    CAPTCHA_REFRESH,
    ConnectorChallenge,
    ConnectorError,
    PublicConnectorError,
)
from monori.server.app.connectors.playwright import (
    Element,
    FrameLocator,
    Locator,
    Page,
    PlaywrightError,
)
from monori.server.app.connectors.yandex_pin import (
    YandexPinSession,
)

PAY_RESEND = re.compile(
    r"^(?:resend(?: (?:sms|code|sms code))?|send (?:sms|code) again|"
    r"(?:отправить|получить|запросить) (?:код |смс |sms )?(?:ещ[её] раз|повторно|снова)|"
    r"(?:повторно |снова )?(?:отправить|получить|запросить) (?:новый |другой )?(?:код|смс|sms))$",
    re.IGNORECASE,
)
PAY_CODE_LENGTH = 4
CODE_RESEND = "__resend_yandex_code__"
PHONE_MISSING = "Yandex Pay phone is missing"
LOGIN_CREDENTIAL_MISSING = "Yandex Pay login credential is missing"
ACCOUNT_NOT_FOUND = "Yandex could not find the requested account"
AUTH_REJECTED = "Yandex rejected the password — check it and try again"
CODE_INPUT_FAILED = "Yandex Pay confirmation is no longer available. Restart sign-in."


class YandexIdentity(YandexPinSession):
    """Select an account and progress through the provider sign-in form."""

    HISTORY_URL = "https://bank.yandex.ru/my/history"
    CODE_METHOD_LABELS = (
        "Let's do SMS instead",
        "Получить код по \u0421\u041c\u0421",
        "Получить код через \u0421\u041c\u0421",
        "Отправить код по \u0421\u041c\u0421",
        "Get code via push",
        "Получить код в приложении",
    )

    def _select_login(self, page: Page) -> Locator:

        cards = page.locator("button.AccountSuggestList-select-button")
        labels = cards.all_inner_texts()
        if not labels:
            raise PublicConnectorError(ACCOUNT_NOT_FOUND)
        options = [" ".join(label.split()) or f"Account {i}" for i, label in enumerate(labels, 1)]
        answer = self.ask_sms(
            ConnectorChallenge(
                kind="account", prompt="Select your Yandex account.", accounts=options
            )
        )
        choices = {str(i + 1): i for i in range(len(labels))}
        if answer not in choices or cards.all_inner_texts() != labels:
            raise PublicConnectorError(ACCOUNT_NOT_FOUND)
        return cards.nth(choices[answer])

    def choose_suggested_account(self, page: Page) -> bool:
        """
        Select the requested account Yandex ID associates with the submitted phone.
        """
        self.journey.mark("account_picker")
        account = self.credentials.get("yandex_account")
        account = account.strip() if isinstance(account, str) else ""
        login, separator, domain = account.partition("@")
        if not separator or domain.lower() in {"yandex.ru", "yandex.com", "ya.ru"}:
            pattern = re.escape(login) + r"(?:@(?:yandex\.ru|yandex\.com|ya\.ru))?"
        else:
            pattern = re.escape(account.strip())
        candidate = page.locator(
            "button.AccountSuggestList-select-button .UserLogin-loginElement"
        ).filter(has_text=re.compile(rf"^\s*{pattern}\s*$", re.IGNORECASE))
        if not login or candidate.count() != 1:
            candidate = self._select_login(page)
        candidate.click(timeout=5000)
        self.pause(page, 1500)
        return True

    @staticmethod
    def choose_code_method(page: Page) -> bool:
        """
        Start the push-code challenge shown by the bank login wrapper.
        """
        for label in YandexIdentity.CODE_METHOD_LABELS:
            chooser = page.get_by_text(label, exact=True)
            if chooser.count():
                chooser.first.click(timeout=5000)
                page.wait_for_timeout(1000)
                return True
        return False

    def _handle_captcha(self, page: Page, scope: Page | FrameLocator) -> bool:

        captcha = scope.locator("input[placeholder='Enter the characters']")
        if captcha.count():
            source = str(page.evaluate("document.querySelector('img.Captcha-img')?.src || ''"))
            if not source.startswith("https://ext.captcha.yandex.net/image"):
                source = ""
            value = self.ask_sms(
                ConnectorChallenge(
                    kind="captcha",
                    prompt="Enter the characters exactly as shown.",
                    image_url=source or None,
                )
            )
            if value == CAPTCHA_REFRESH:
                page.get_by_text("Another code", exact=True).first.click(timeout=5000)
                self.pause(page, 1000)
                return True
            self.shot(page, "captcha-before")
            captcha.first.fill(value, timeout=5000)
            page.get_by_text("Submit", exact=True).first.click(timeout=5000)
            self.pause(page, 1500)
            self.shot(page, "captcha-after")
            return True
        return False

    def drive_auth_step(self, page: Page) -> bool:
        """
        Fill one visible field in the embedded Yandex ID login form.
        """
        iframe = page.locator("iframe")
        scope = iframe.first.content_frame if iframe.count() else page
        rejected_password = scope.locator(
            "input[autocomplete='current-password'][aria-invalid='true']"
        )
        if rejected_password.count():
            raise PublicConnectorError(AUTH_REJECTED)
        if self._drive_visible_code_step(page):
            return True
        phone = scope.locator(
            "input[type='tel']:not([autocomplete='one-time-code']), input[name='login']"
        )
        if phone.count():
            self.journey.mark("phone")
            value = self.credentials.get("phone")
            if not isinstance(value, str):
                raise ConnectorError(PHONE_MISSING)
            phone.first.fill(value, timeout=5000)
            page.keyboard.press("Enter")
            return True
        password = scope.locator("input[type='password'], input[autocomplete='current-password']")
        if password.count():
            self.journey.mark("password")
            value = self.credentials.get("password")
            if not isinstance(value, str):
                raise ConnectorError(LOGIN_CREDENTIAL_MISSING)
            password.first.fill(value, timeout=5000)
            page.keyboard.press("Enter")
            return True
        return self._handle_captcha(page, scope)

    def _drive_visible_code_step(self, page: Page) -> bool:
        if self.drive_code_step(page, page):
            return True
        iframe = page.locator("iframe")
        return bool(iframe.count() and self.drive_code_step(page, iframe.first.content_frame))

    def drive_code_step(
        self, page: Page, scope: Page | FrameLocator, *, rejected: bool = False
    ) -> bool:
        """
        Submit the OTP format belonging to the current Yandex authentication surface.
        """
        code = scope.locator("input[autocomplete='one-time-code']:visible")
        if not code.count():
            code = scope.locator("input[inputmode='numeric']:visible, input[type='number']:visible")
        if code.count():
            self.shot(page, "code")
            challenge_url = page.url
            try:
                field = code.first.element_handle(timeout=5000)
            except PlaywrightError:
                return True
            try:
                return self._answer_code(page, scope, field, challenge_url, rejected=rejected)
            finally:
                field.dispose()
        return False

    def _ask_code(self, *, yandex_pay_code: bool, rejected: bool) -> str:
        if yandex_pay_code:
            self.journey.mark("pay")
            self._checkpoint_cookies()
        prompt = (
            "Enter the 4-digit code sent by Yandex Pay."
            if yandex_pay_code
            else "Enter the code sent by Yandex via SMS."
        )
        value = self.ask_sms(
            ConnectorChallenge(
                kind="code",
                prompt="Yandex Pay rejected the code. Enter the correct 4-digit code."
                if rejected
                else prompt,
                code_length=PAY_CODE_LENGTH if yandex_pay_code else 6,
                can_resend=not yandex_pay_code,
            )
        )
        if not yandex_pay_code and len(value) == PAY_CODE_LENGTH:
            self._checkpoint_cookies()
        return value

    def _type_answer(self, page: Page, value: str) -> None:
        page.keyboard.type(value)
        self._pay_typed = len(value) == PAY_CODE_LENGTH
        if self._pay_typed:
            self.journey.mark("pay_typed")

    @staticmethod
    def _focus_code(field: Element, *, rejected: bool) -> None:
        if rejected:
            field.fill("", timeout=5000)
        field.click(timeout=5000)

    def _code_kind(
        self, field: Element, challenge_url: str, *, rejected: bool
    ) -> tuple[bool, str | None] | None:

        try:
            maximum = field.get_attribute("maxlength")
        except PlaywrightError:
            return None
        return rejected or "/_pay/login" in challenge_url or maximum == "4", maximum

    def _answer_code(
        self,
        page: Page,
        scope: Page | FrameLocator,
        field: Element,
        challenge_url: str,
        *,
        rejected: bool,
    ) -> bool:
        """Keep the answer bound to the visible field that initiated this prompt."""
        challenge = self._code_kind(field, challenge_url, rejected=rejected)
        if challenge is None:
            return True
        yandex_pay_code, maximum = challenge

        def current() -> bool:
            """Check the original node, not a fresh locator match."""
            try:
                return (
                    page.url == challenge_url
                    and field.is_visible()
                    and field.get_attribute("maxlength") == maximum
                )
            except PlaywrightError:
                return False

        value = self._ask_code(yandex_pay_code=yandex_pay_code, rejected=rejected)
        if not current():
            self.journey.mark("code_changed")
            return True
        if value == CODE_RESEND:
            scope.get_by_role(
                "button",
                name=re.compile(
                    r"resend|send.*again|отправить.*(?:ещ[её]|повторно|снова)",
                    re.IGNORECASE,
                ),
            ).first.click(timeout=70000)
            self.pause(page, 1000)
        else:
            try:
                self._focus_code(field, rejected=rejected)
                if not current():
                    return True
                self._type_answer(page, value)
                if not yandex_pay_code and not self._pay_typed and current():
                    page.keyboard.press("Enter")
            except PlaywrightError:
                if page.url.partition("?")[0] != self.HISTORY_URL:
                    raise PublicConnectorError(CODE_INPUT_FAILED) from None
        return True

    def _handle_login_form(self, page: Page) -> bool:
        if "/auth/suggest" in page.url and self.choose_suggested_account(page):
            return True
        if self.choose_code_method(page):
            return True
        if not self.drive_auth_step(page):
            return False
        self.pause(page, 1500)
        return True

    @staticmethod
    def _resend_control(scope: Page | FrameLocator) -> Locator | None:
        for role in ("button", "link"):
            control = scope.get_by_role(role, name=PAY_RESEND)
            if control.count() == 1:
                return control
        return None
