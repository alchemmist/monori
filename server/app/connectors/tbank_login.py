# Copyright (c) 2026
"""Run T-Bank home navigation, access checks and interactive authentication."""

import contextlib
import re
from dataclasses import dataclass
from time import monotonic
from typing import override
from urllib.parse import urlsplit

from monori.common import JsonValue
from monori.server.app.connectors.bank_links import ROUTES
from monori.server.app.connectors.base import (
    ConnectorChallenge,
    ConnectorError,
    PublicConnectorError,
)
from monori.server.app.connectors.diagnostics import Stage
from monori.server.app.connectors.playwright import (
    Page as _Page,
)
from monori.server.app.connectors.playwright import (
    PlaywrightConnector,
    PlaywrightError,
    PlaywrightTimeoutError,
)


@dataclass(slots=True)
class _LoginState:
    quick_code: JsonValue | None
    tried_quick: bool = False
    submitted_otp: bool = False
    otp_prompt: str = "enter the code sent by the bank"


type _LocatorPage = _Page

TLS_ERRORS: dict[str, tuple[Stage, str]] = {
    "ERR_CERT_AUTHORITY_INVALID": ("tls_untrusted", "untrusted certificate issuer"),
    "ERR_CERT_DATE_INVALID": ("tls_date", "certificate date invalid; check the system clock"),
    "ERR_CERT_COMMON_NAME_INVALID": ("tls_hostname", "certificate hostname mismatch"),
    "ERR_CERT_REVOKED": ("tls_revoked", "certificate revoked"),
    "ERR_SSL_PROTOCOL_ERROR": ("tls_protocol", "TLS protocol error"),
    "ERR_SSL_VERSION_OR_CIPHER_MISMATCH": ("tls_version", "TLS version or cipher mismatch"),
}
ENTRY_FAILED = "T-Bank sign-in page could not be opened. Try again later."
LOGIN_BLOCKED = "T-Bank blocked sign-in. Check access in the bank app before retrying."
LOGIN_FAILED = "T-Bank sign-in did not reach the account page. Check your login and try again."
LOGIN_EXPIRED = "T-Bank login session expired. Start bank sync again."


class TBankLogin(PlaywrightConnector):
    """Authenticate before an operations or statement download."""

    _skipped_sign_in = False
    URL_LOGIN = "https://www.tbank.ru/auth/login/"
    URL_HOME = "https://www.tbank.ru/mybank/"
    URL_OPERATIONS = "".join(ROUTES["tbank"])

    SEL_PHONE = "[automation-id='phone-input']"
    SEL_CREDENTIAL_FIELD = "[automation-id='password-input']"

    SEL_OTP = "[automation-id='otp-input']"
    SEL_PHRASE_TITLE = ':text-matches("контрольн(ая|ую) +фраз(а|у)", "i"):visible'
    SEL_PHRASE = (
        f"body:has({SEL_PHRASE_TITLE}) "
        'input:is([type="text"], [type="password"], :not([type])):visible:enabled'
    )
    SEL_CONTINUE = "button:text-is('Продолжить'):visible, [automation-id='button-submit']:visible"
    SEL_PIN = "[automation-id='pin-code-input-0']"
    SEL_SUBMIT = "[automation-id='button-submit']"
    SEL_FORM_TITLE = "[automation-id='form-title']"

    SEL_ACCESS_DENIED = "[automation-id='access-denied-popup']"
    SEL_ACCESS_DENIED_TITLE = "[automation-id='access-denied-title']"
    SEL_ACCESS_DENIED_DESC = "[automation-id='access-denied-description']"

    SEL_EXPORT_TRIGGER = "[data-qa-type='molecule-export-dropdown-operations-button']:visible"
    SEL_DIRECT_CSV = (
        "[data-qa-type='desktop-pumba-export-operations'] "
        "button[data-qa-type~='molecule-export-buttons-operations-menuItem-csv']:visible"
    )
    SEL_EXPORT_READY = f"{SEL_EXPORT_TRIGGER}, {SEL_DIRECT_CSV}"
    SEL_EXPORT_CSV = (
        "[data-qa-type~='molecule-export-dropdown-operations-menuItem-csv']:visible, "
        f"{SEL_DIRECT_CSV}"
    )

    EXPORT_FORMAT_LABELS = (
        "Download CSV",
        "Скачать в CSV",
        "Выгрузить в CSV",
        "CSV-файл",
        "CSV",
    )

    TITLE_SET_CODE = "Придумайте код"

    LOGIN_STEPS = 24
    STEP_PAUSE_MS = 2_500
    LOGIN_TIMEOUT_MS = 45_000

    def is_logged_in(self, page: _Page) -> bool:
        """Return True when current page appears to be a logged-in bank state."""
        location = urlsplit(page.url)
        if not (
            location.scheme == "https"
            and location.netloc == "www.tbank.ru"
            and (location.path == "/mybank" or location.path.startswith("/mybank/"))
        ):
            return False
        return not (
            page.query_selector(self.SEL_PHONE)
            or page.query_selector(self.SEL_CREDENTIAL_FIELD)
            or page.query_selector(self.SEL_OTP)
            or page.query_selector(self.SEL_PIN)
            or page.query_selector(self.SEL_PHRASE_TITLE)
        )

    def _access_denied(self, page: _Page) -> str:
        """
        Handle The bank's "Доступ заблокирован" popup text when it's shown, else ''.

        It blocks the phone screen (anti-automation / rate limit), so the driver
        checks for it first and fails fast with the bank's own wording.
        """
        with contextlib.suppress(Exception):
            if page.query_selector(self.SEL_ACCESS_DENIED) is None:
                return ""
            parts = []
            for sel in (self.SEL_ACCESS_DENIED_TITLE, self.SEL_ACCESS_DENIED_DESC):
                el = page.query_selector(sel)
                if el is not None:
                    text = " ".join((el.inner_text() or "").split())
                    if text:
                        parts.append(text)
            return " — ".join(parts) or "access denied"
        return ""

    def form_title(self, page: _Page) -> str:
        """Handle The heading of the current SSO step, or '' when none is shown."""
        with contextlib.suppress(Exception):
            el = page.query_selector(self.SEL_FORM_TITLE)
            if el is not None:
                return (el.inner_text() or "").strip()
        return ""

    def submit(self, page: _LocatorPage) -> None:
        """
        Click the step's submit button. Some layouts auto-advance as the last.

        digit lands, so a genuinely-absent button times out and is skipped — but.
        a real click failure (detached node, intercepted click) still surfaces.
        """
        with contextlib.suppress(PlaywrightTimeoutError):
            page.locator(self.SEL_SUBMIT).first.click(timeout=5_000)

    def _type_pin(self, page: _Page, digits: str) -> None:
        """
        Type into the 4-box pin widget used for both the SMS code and the.

        quick-login code. Focusing the first box and typing lets it auto-advance.
        across the boxes.
        """
        with contextlib.suppress(Exception):
            page.locator(self.SEL_PIN).first.click(timeout=5_000)
        page.keyboard.type(digits)
        self.pause(page, 1_000)

    def _dismiss_interstitials(self, page: _Page) -> None:
        for label in ("Не сейчас", "Пропустить", "Позже", "Закрыть"):
            with contextlib.suppress(Exception):
                page.locator(f"text={label}").first.click(timeout=3_000)
                self.pause(page, 1_000)

    @override
    def ensure_logged_in(self, page: _Page) -> None:
        """Ensure authenticated session and navigate to home page when needed."""
        try:
            self._login(page)
        except PlaywrightError:
            self.journey.mark("browser_error")
            raise PublicConnectorError(LOGIN_FAILED) from None

    def _entry_error(self, error: Exception) -> bool:
        """
        Classify the Chromium error code only, never its URL or call log.
        """
        match = re.match(r"(?:Page.goto: )?net::(ERR_[A-Z0-9_]+)\b", str(error))
        code = match[1] if match else ""
        if code == "ERR_ABORTED":
            self.journey.mark("navigation_interrupted")
            return True
        if code in {"ERR_CONNECTION_RESET", "ERR_CONNECTION_CLOSED", "ERR_EMPTY_RESPONSE"}:
            self.journey.mark("connection_reset")
            return True
        if code == "ERR_NAME_NOT_RESOLVED":
            self.journey.mark("dns_failure")
        elif code.startswith(("ERR_CERT_", "ERR_SSL_")):
            fallback: tuple[Stage, str] = (
                ("tls_certificate", "certificate validation failed")
                if code.startswith("ERR_CERT_")
                else ("tls_failure", "TLS handshake failed")
            )
            stage, reason = TLS_ERRORS.get(code, fallback)
            self.journey.mark(stage)
            message = f"T-Bank secure connection failed: {reason}."
            raise PublicConnectorError(message) from None
        else:
            self.journey.mark("entry_failed")
        return False

    def _navigate_home(self, page: _Page) -> None:
        try:
            page.goto(self.URL_HOME, wait_until="domcontentloaded")
        except PlaywrightTimeoutError:
            self._recovery_deadline = monotonic() + 10
            self.journey.mark("navigation_timeout")
            self._raise_if_auth_error(page)
            if not page.url.startswith((self.URL_HOME, "https://id.tbank.ru/", self.URL_LOGIN)):
                raise PublicConnectorError(ENTRY_FAILED) from None
            try:
                page.locator(self.SEL_PHONE).first.wait_for(state="visible", timeout=3_000)
            except PlaywrightTimeoutError:
                raise PublicConnectorError(ENTRY_FAILED) from None
            self._require_sign_in_origin(page)
            self._raise_if_auth_error(page)
            self._raise_if_access_denied(page)
            if self.cancelled.is_set() or monotonic() >= self._recovery_deadline:
                raise PublicConnectorError(ENTRY_FAILED) from None
            self._recovery_deadline = None

    def _open_home(self, page: _Page) -> None:
        try:
            self._navigate_home(page)
        except PlaywrightError as error:
            if not self._entry_error(error):
                raise PublicConnectorError(ENTRY_FAILED) from None
            self.pause(page, 1000)
            self._raise_if_auth_error(page)
            self._raise_if_access_denied(page)
            if page.url.startswith(("https://id.tbank.ru/", self.URL_LOGIN)):
                return
            if page.url not in {"about:blank", "chrome-error://chromewebdata/", self.URL_HOME}:
                raise PublicConnectorError(ENTRY_FAILED) from None
            self.journey.mark("entry_retry")
            try:
                self._navigate_home(page)
            except PlaywrightError as retry:
                self._entry_error(retry)
                raise PublicConnectorError(ENTRY_FAILED) from None

    def _login(self, page: _Page) -> None:
        self._skipped_sign_in = False
        self._open_home(page)
        self.pause(page, 1_500)
        if urlsplit(page.url).path.rstrip("/") == "/auth/error":
            self._require_sign_in_origin(page)
            self._raise_if_access_denied(page)
            if not self.cancelled.is_set():
                self._open_home(page)
                self.pause(page, 1_500)
            self._raise_if_auth_error(page)
        self.shot(page, "01-open")
        if self.is_logged_in(page):
            self._skipped_sign_in = True
            return

        on_sso = (
            "/auth/" in page.url
            or page.query_selector(self.SEL_PHONE)
            or page.query_selector(self.SEL_CREDENTIAL_FIELD)
            or page.query_selector(self.SEL_OTP)
            or page.query_selector(self.SEL_PIN)
        )
        if not on_sso:
            page.goto(self.URL_LOGIN, wait_until="domcontentloaded")
            self.pause(page, 1_500)
        self.shot(page, "02-login")
        self.journey.mark("sso")
        self._drive_sso_login(page)
        self.shot(page, "09-logged-in")
        if not self.is_logged_in(page):
            self.journey.mark("login_exhausted")
            raise PublicConnectorError(LOGIN_FAILED)

    def _drive_sso_login(self, page: _Page) -> None:
        """
        Walk the id.tbank.ru SSO one step at a time until we reach /mybank.

        Each iteration reacts to the visible step, including an optional security
        phrase after SMS and the quick-login PIN, so a slow render or a
        reordered step just means another pass, never a skipped field.
        """
        state = _LoginState(self.credentials.get("code"))
        for step in range(self.LOGIN_STEPS):
            if self.is_logged_in(page):
                return
            self._drive_sso_step(page, state)
            self.pause(page, self.STEP_PAUSE_MS)
            self.shot(page, f"step-{step:02d}")

    @classmethod
    @override
    def shot(cls, page: _Page, name: str) -> None:
        """Never capture the security phrase form, including on login errors."""
        if cls.debug_on():
            with contextlib.suppress(PlaywrightError):
                if not page.query_selector(cls.SEL_PHRASE_TITLE):
                    super().shot(page, name)

    def _drive_sso_step(self, page: _Page, state: _LoginState) -> None:
        self._require_sign_in_origin(page)
        self._raise_if_auth_error(page)
        self._raise_if_access_denied(page)
        if state.submitted_otp and page.locator(self.SEL_PHRASE).count() == 1:
            self._submit_phrase(page)
        elif page.query_selector(self.SEL_PHONE):
            self.journey.mark("phone")
            self._fill_credential(page, self.SEL_PHONE, "phone")
        elif page.query_selector(self.SEL_CREDENTIAL_FIELD):
            self.journey.mark("password")
            self._fill_credential(page, self.SEL_CREDENTIAL_FIELD, "password")
        elif page.query_selector(self.SEL_OTP):
            self._submit_otp(page, state)
        elif page.query_selector(self.SEL_PIN):
            self.journey.mark("pin")
            self._submit_pin(page, state)
        elif "/auth/" not in page.url:
            self._return_to_home(page)

    @staticmethod
    def _require_sign_in_origin(page: _Page) -> None:
        if not page.url.startswith(("https://www.tbank.ru/", "https://id.tbank.ru/")):
            raise PublicConnectorError(ENTRY_FAILED)

    def _raise_if_access_denied(self, page: _Page) -> None:
        if self._access_denied(page):
            self.journey.mark("access_blocked")
            raise PublicConnectorError(LOGIN_BLOCKED)

    @staticmethod
    def _raise_if_auth_error(page: _Page) -> None:
        if urlsplit(page.url).path.startswith("/auth/error"):
            raise PublicConnectorError(LOGIN_EXPIRED)

    def _fill_credential(self, page: _Page, selector: str, name: str) -> None:
        value = self.credentials.get(name)
        if not isinstance(value, str):
            msg = f"missing {name}"
            raise ConnectorError(msg)
        page.fill(selector, value)
        self.submit(page)

    def _submit_otp(self, page: _Page, state: _LoginState) -> None:
        code = self.ask_sms(
            ConnectorChallenge(kind="code", prompt=state.otp_prompt, can_resend=True)
        )
        self._require_sign_in_origin(page)
        self._raise_if_auth_error(page)
        page.fill(self.SEL_OTP, code)
        state.submitted_otp = True
        state.otp_prompt = "the bank rejected the code — check it and try again"
        self.submit(page)

    def _submit_phrase(self, page: _Page) -> None:
        phrase = self.ask_sms(
            ConnectorChallenge(kind="phrase", prompt="Enter your T-Bank security phrase.")
        )
        self._require_sign_in_origin(page)
        self._raise_if_auth_error(page)
        field = page.locator(self.SEL_PHRASE)
        if field.count() != 1:
            raise PublicConnectorError(LOGIN_EXPIRED)
        field.fill(phrase, timeout=5_000)
        self._require_sign_in_origin(page)
        page.locator(self.SEL_CONTINUE).click(timeout=5_000)

    def _submit_pin(self, page: _Page, state: _LoginState) -> None:
        if self.TITLE_SET_CODE in self.form_title(page):
            self._enter_quick_code(page, state)
        elif state.quick_code and not state.tried_quick:
            self._enter_quick_code(page, state)
            state.tried_quick = True
        else:
            self._return_to_home(page)

    def _enter_quick_code(self, page: _Page, state: _LoginState) -> None:
        if not isinstance(state.quick_code, str):
            msg = "missing quick-login code"
            raise ConnectorError(msg)
        self._type_pin(page, state.quick_code)
        self.submit(page)

    def _return_to_home(self, page: _Page) -> None:
        self._dismiss_interstitials(page)
        page.goto(self.URL_HOME, wait_until="domcontentloaded")
