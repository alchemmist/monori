# Copyright (c) 2026
"""Handle the Yandex Pay PIN prompt and persisted session checkpoints."""

from __future__ import annotations

import re

from monori.server.app.connectors.base import (
    ConnectorChallenge,
    PublicConnectorError,
)
from monori.server.app.connectors.playwright import (
    Element,
    Locator,
    Page,
    PlaywrightConnector,
    PlaywrightError,
)

PAY_ALERT_SELECTOR = (
    "[role='alertdialog']:visible, "
    "[role='alert']:not(:empty:not([aria-label],[aria-labelledby],[title],[tabindex])):visible"
)


PIN_RESET_POLLS = 6
PIN_ENTER = "Enter your Yandex Pay PIN."
PIN_CONFIRM = "Confirm your Yandex Pay PIN."
PIN_REMEMBER = "remember:"
PIN_CREATE = "Create a Yandex Pay PIN."
PIN_REPEAT = (
    "Confirm your new PIN only if Yandex Pay asks you to repeat it. "
    "Check the screenshot first. Otherwise, cancel."
)
PIN_MISMATCH = "The PIN confirmation did not match. Restart sign-in."
PIN_INVALID = "Yandex Pay PIN must contain exactly four digits"
PIN_UNRECOGNIZED = "Yandex Pay showed a keypad, but Monori could not verify the PIN prompt."
PIN_UNCHANGED = (
    "Yandex Pay still shows the same PIN prompt. Monori did not resend the PIN. "
    "Check the Pay app before retrying."
)
PIN_INPUT_FAILED = "Yandex Pay PIN input is unavailable"


class StalledPinError(PublicConnectorError):
    """
    Leave the login loop before checking whether the session was established.
    """


class YandexPinSession(PlaywrightConnector):
    """Manage PIN entry and recognition within one browser session."""

    _pending_pin: str | None = None
    _created_pin: str | None = None
    _submitted_pin = False
    _pay_typed = False
    PIN_PANEL = "[class*='LoginPage-module__pinAuthContent'] section.authUi"

    @staticmethod
    def _pin_prompt(page: Page) -> str | None:
        """
        Classify the visible keypad in one DOM snapshot, returning no bank text or field values.
        """
        action = page.evaluate(
            r"""
            () => {
                const visible = el => el.getClientRects().length &&
                    getComputedStyle(el).visibility === 'visible' && !el.closest('[inert]');
                const inputs = document.querySelectorAll('input[inputmode="none"]');
                const fields = [...inputs].filter(visible);
                if (fields.length !== 1) return null;
                const field = fields[0];
                const boundary = 'form, dialog, [role="dialog"], [role="alertdialog"], body';
                const root = field.closest(boundary);
                if (!root || field.disabled) return null;
                const local = el => visible(el) && el.closest(boundary) === root;
                const otp = root.querySelectorAll('input[autocomplete~="one-time-code" i]');
                if ([...otp].some(local)) return null;
                const captions = [field.getAttribute('aria-label') || ''];
                for (const id of (field.getAttribute('aria-labelledby') || '').split(/\s+/)) {
                    const el = document.getElementById(id);
                    if (el && local(el)) captions.push(el.innerText || "");
                }
                const selector = 'h1,h2,h3,[role="heading"],label,p,span,div:not(:has(*))';
                for (const el of root.querySelectorAll(selector)) {
                    if (local(el) && !el.closest('button,a,nav,[role="button"]'))
                        captions.push(el.innerText || "");
                }
                const rules = [
                    ['enter', /^(?:введите|enter) /i],
                    ['create', /^(?:придумайте|создайте|create|set) /i],
                    ['confirm', /^(?:повторите|подтвердите|repeat|confirm) /i],
                ];
                const pin = new RegExp(
                    '^(?:(?:your|a|the|свой|новый) )?' +
                    '(?:(?:пин|pin)(?:[- ]?(?:код|code))?(?: для входа)?|код[- ]пароль|' +
                    'код (?:для )?входа|код доступа|passcode)' +
                    '(?: (?:в |для |от )?(?:яндекс пэй|пэй|yandex pay))?[.!:]?$', 'i'
                );
                const actions = new Set();
                let repeat = false;
                for (const raw of captions) {
                    const text = raw.replace(/[\u2010-\u2014]/g, '-').replace(/\s+/g,' ').trim();
                    if (/(?:sms|смс|код из|verification code|one[- ]time code)/i.test(text))
                        return null;
                    const again = /^введите (?:тот же )?(?:код|код-пароль|пин|pin) /i;
                    if ((again.test(text) && /^ещ[её] раз[.!:]?$/i.test(text.replace(again,''))) ||
                        /^(?:повторите код|enter (?:your )?pin again)[.!:]?$/i.test(text))
                        repeat = true;
                    for (const [action, verb] of rules) {
                        if (verb.test(text) && pin.test(text.replace(verb, '')))
                            actions.add(action);
                    }
                }
                if (actions.has('create') && !actions.has('enter') &&
                    (repeat || actions.has('confirm')))
                    return 'confirm';
                return actions.size === 1 ? [...actions][0] : null;
            }
            """
        )
        if action == "enter":
            return PIN_ENTER
        if action == "create":
            return PIN_CREATE
        if action == "confirm":
            return PIN_CONFIRM
        return None

    @staticmethod
    def _empty_pin_field(page: Page) -> bool:
        return (
            page.evaluate(
                """
            () => {
                const visible = el => el.getClientRects().length &&
                    getComputedStyle(el).visibility === 'visible';
                const fields = [...document.querySelectorAll('input')].filter(visible);
                return fields.length === 1 && fields[0].inputMode === 'none' &&
                    fields[0].value === '' && !fields[0].disabled;
            }
            """
            )
            is True
            and not page.locator(
                "iframe:visible, [aria-invalid='true']:visible, [aria-busy='true']:visible, "
                ":is(dialog,[role='dialog']):visible:not(:has(input[inputmode='none']:visible)), "
                f"{PAY_ALERT_SELECTOR}"
            ).count()
        )

    def _wait_for_keypad_change(
        self, page: Page, node: Element, url: str, prompt: str, *, creating: bool
    ) -> bool:
        self.journey.mark("pay_pin_wait")
        empty_polls = 0
        for _ in range(40):
            self.pause(page, 500)
            if page.url != url or not node.is_visible() or self._pin_prompt(page) != prompt:
                return False
            empty_polls = empty_polls + 1 if creating and self._empty_pin_field(page) else 0
            if empty_polls >= PIN_RESET_POLLS:
                return True
        self.journey.mark("pay_pin_unchanged")
        raise StalledPinError(PIN_UNCHANGED)

    def _type_pin(self, page: Page, node: Element, url: str, value: str) -> None:
        buttons = page.locator("button:visible, [role='button']:visible")
        keys = [label.strip() for label in buttons.all_inner_texts()]
        if all(keys.count(key) == 1 for key in "0123456789"):
            self.journey.mark("pay_pin_buttons")
            for digit in value:
                if page.url != url or not node.is_visible():
                    return
                buttons.filter(has_text=re.compile(rf"^\s*{digit}\s*$")).click(timeout=5000)
        else:
            self.journey.mark("pay_pin_keyboard")
            node.type(value, delay=100, timeout=5000)

    def _request_pin(self, prompt: str, created: str | None) -> str:

        value = self.ask_sms(ConnectorChallenge(kind="pin", prompt=prompt, code_length=4))
        if prompt == PIN_REPEAT and created and value != created:
            raise PublicConnectorError(PIN_MISMATCH)
        if prompt in (PIN_ENTER, PIN_CREATE) and value.startswith(PIN_REMEMBER):
            value = value.removeprefix(PIN_REMEMBER)
            self._pending_pin = value
        return value

    def _saved_answer(self, page: Page, prompt: str) -> str | None:

        saved = (self.session or {}).get("pay_pin")
        if prompt in (PIN_ENTER, PIN_CREATE) and saved is not None:
            self._forget_pin()
            if (
                prompt == PIN_ENTER
                and not self._pay_typed
                and isinstance(saved, str)
                and re.fullmatch(r"[0-9]{4}", saved)
                and self._empty_pin_field(page)
            ):
                self._pending_pin = saved
                return saved

        return None

    def _forget_pin(self) -> None:

        if self.session:
            self.session.pop("pay_pin", None)
        self._checkpoint_cookies()
        if self._checkpoint:
            self._checkpoint.pop("pay_pin", None)

    def _pin_answer(self, page: Page, prompt: str) -> str:
        created, self._created_pin = self._created_pin, None
        if self._submitted_pin and prompt != PIN_REPEAT:
            if prompt != PIN_CONFIRM or not created or not self._empty_pin_field(page):
                raise PublicConnectorError(PIN_UNCHANGED)
            return created
        saved = self._saved_answer(page, prompt)
        if saved is not None:
            return saved
        return self._request_pin(prompt, created)

    def _keypad_changed(
        self, page: Page, field: Locator, node: Element, expected: tuple[str, str], *, repeat: bool
    ) -> bool:
        url, prompt = expected
        return (
            page.url != url
            or not node.is_visible()
            or self._pin_prompt(page) != prompt
            or field.count() != 1
            or node.get_attribute("inputmode") != "none"
            or (repeat and not self._empty_pin_field(page))
        )

    def _keypad_step(self, page: Page) -> bool:
        field = page.locator("input[inputmode='none']:visible:not([autocomplete='one-time-code'])")
        if field.count() != 1:
            return False
        prompt = self._pin_prompt(page)
        if not prompt:
            self.journey.mark("pay_keypad_input")
            return False
        url = page.url
        try:
            node = field.element_handle(timeout=2000)
            try:
                self._send_pin(page, field, node, (url, prompt))
            finally:
                node.dispose()
        except PlaywrightError:
            self.journey.mark("pay_pin_browser_error")
            raise PublicConnectorError(PIN_INPUT_FAILED) from None
        return True

    def _send_pin(
        self, page: Page, field: Locator, node: Element, expected: tuple[str, str]
    ) -> None:
        url, prompt = expected
        for repeat in (False, True):
            self.journey.mark("pay_pin_repeat" if repeat else "pin")
            question = PIN_REPEAT if repeat else prompt
            value = self._pin_answer(page, question)
            if re.fullmatch(r"[0-9]{4}", value) is None:
                raise PublicConnectorError(PIN_INVALID)
            if self._keypad_changed(page, field, node, (url, prompt), repeat=repeat):
                self._pending_pin = None
                if repeat:
                    raise PublicConnectorError(PIN_INPUT_FAILED)
                return
            self._submitted_pin = True
            if question == PIN_CREATE:
                self._created_pin = value
            self._type_pin(page, node, url, value)
            del value
            if not self._wait_for_keypad_change(
                page, node, url, prompt, creating=not repeat and prompt == PIN_CREATE
            ):
                break

    def _panel_answer(self, page: Page, heading: str) -> str:
        """Apply the same one-use saved PIN checks to the desktop panel."""
        recognized = self._pin_prompt(page)
        self.journey.mark("pin")
        if recognized in (PIN_ENTER, PIN_CREATE):
            value = self._pin_answer(page, recognized)
            if self._pin_prompt(page) != recognized or not self._empty_pin_field(page):
                self._pending_pin = None
                raise PublicConnectorError(PIN_INPUT_FAILED)
            self._submitted_pin = True
            if recognized == PIN_CREATE:
                self._created_pin = value
            return value
        return self.ask_sms(
            ConnectorChallenge(kind="pin", prompt=recognized or heading, code_length=4)
        )

    def _enter_panel_pin(self, page: Page, field: Locator, value: str) -> bool:

        buttons = page.locator(f"{self.PIN_PANEL} button:visible")
        labels = buttons.all_inner_texts()
        keys = [re.sub(r"[^0-9]", "", label) for label in labels]
        try:
            if all(keys.count(key) == 1 for key in "0123456789"):
                for digit in value:
                    buttons.nth(keys.index(digit)).click(timeout=5000)
            else:
                field.press_sequentially(value, delay=100, timeout=5000)
        except PlaywrightError:
            raise PublicConnectorError(PIN_INPUT_FAILED) from None
        return True

    def _resume_keypad(self, page: Page) -> bool:

        restored = bool(self.session and self.session.get("cookies"))
        return (self._pay_typed or restored) and self._keypad_step(page)

    def drive_pin_step(self, page: Page) -> bool:
        """
        Use the bank's visible keypad or send key events to its desktop PIN field.
        """
        if not page.url.startswith("https://bank.yandex.ru/"):
            return False
        field = page.locator(f"{self.PIN_PANEL} input[inputmode='none']:visible")
        if field.count() != 1:
            return self._resume_keypad(page)
        headings = page.locator(f"{self.PIN_PANEL} h1").all_inner_texts()
        if not headings or not headings[0].strip():
            return False
        value = self._panel_answer(page, headings[0].strip())
        if re.fullmatch(r"[0-9]{4}", value) is None:
            raise PublicConnectorError(PIN_INVALID)
        if not page.url.startswith("https://bank.yandex.ru/"):
            raise PublicConnectorError(PIN_INPUT_FAILED)
        if field.count() != 1 or page.locator(f"{self.PIN_PANEL} h1").all_inner_texts() != headings:
            self._pending_pin = None
            return False
        return self._enter_panel_pin(page, field, value)
