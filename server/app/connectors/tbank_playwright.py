# Copyright (c) 2026
"""
T-Bank connector that drives the real web cabinet with Playwright.

This logs into ``www.tbank.ru`` **as you** and reads the operations list.
If no rows appear, it downloads the operations export.
Neither path uses undocumented JSON APIs.

To avoid an SMS on every sync it uses a **persistent browser profile** (a
directory kept next to the database): cookies and the "this browser is trusted"
device identity survive between syncs, so as long as the session stays valid no
login is needed at all. When the session does expire, the connector logs in with
a **quick-login code** it set on the bank's "create a code" screen right after
the first OTP and remembered (encrypted) in the connection's credentials — only
a brand-new device needs a fresh phone + SMS.

Reality notes (read before relying on it):

* This is automated access to your own account. It is a grey area against the
  bank's terms of service; use it on your own account at your own risk.
* **The selectors/URLs below are best-effort.** The live cabinet's markup is not
  something this code can verify; expect to adjust ``SEL_*``/``URL_*`` against
  the real site. Set ``MONORI_CONNECTOR_DEBUG=1`` to dump a screenshot + HTML at
  every step (``tbank-01-open.png`` …) so the flow can be followed and tuned.

Requires the connector dependencies installed by ``uv sync --group test``.
followed by ``playwright install chromium``.
"""

import contextlib
import csv
import io
import logging
import os
import pathlib
import re
import tempfile
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from time import monotonic
from typing import ClassVar, Never, override
from urllib.parse import quote, urlencode, urlsplit
from zoneinfo import ZoneInfo

from monori.common import JsonValue
from monori.server.app.connectors.bank_links import ROUTES
from monori.server.app.connectors.base import (
    ConnectorChallenge,
    ConnectorError,
    ConnectorParam,
    PublicConnectorError,
    SyncRow,
    register,
)
from monori.server.app.connectors.diagnostics import Journey, Stage, log
from monori.server.app.connectors.periods import PullPlan, SyncBatch, SyncCapabilities
from monori.server.app.connectors.playwright import (
    Page as _Page,
)
from monori.server.app.connectors.playwright import (
    PlaywrightConnector,
    PlaywrightError,
    PlaywrightTimeoutError,
)
from monori.server.app.connectors.tbank_archive import archive_links
from monori.server.app.connectors.tbank_feed import (
    FeedLimitError,
    FeedUnavailableError,
    MissingScopeError,
    read_feed,
    scope_issue,
)
from monori.server.app.connectors.tbank_feed import check_location as _check_location
from monori.server.app.importer import (
    HEADER_ALIASES,
    HEADER_FIRST_CELLS,
    MIN_STATEMENT_COLUMNS,
    ImportRow,
    ParseError,
    masked_card,
    parse_statement,
)
from monori.server.app.sync_protocol import MAX_BATCH_BYTES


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
ALL_TIME_START = date(2000, 1, 1)
ENTRY_FAILED = "T-Bank sign-in page could not be opened. Try again later."
LOGIN_BLOCKED = "T-Bank blocked sign-in. Check access in the bank app before retrying."
LOGIN_FAILED = "T-Bank sign-in did not reach the account page. Check your login and try again."
OPERATIONS_FAILED = "T-Bank could not open the operations export. Check the linked account."
EXPORT_FAILED = "T-Bank did not download the CSV statement. Try a shorter period."
LOGIN_EXPIRED = "T-Bank login session expired. Start bank sync again."
STATEMENT_INVALID = "The TBank statement could not be parsed. The export format may have changed."
STATEMENT_EMPTY = "TBank returned an empty statement. Check the selected account and export period."


def decode_statement(raw: bytes) -> str:
    """Decode a bank statement without masking an encoding mismatch."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in raw[:256]:
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1251")


def statement_header(text: str) -> tuple[str, ...]:
    """
    Return normalized statement columns when the first row looks like a header.
    """
    first = next((line for line in text.splitlines() if line.strip()), "")
    delim = "\t" if "\t" in first else ";" if ";" in first else ","
    fields = tuple(" ".join(field.split()) for field in next(csv.reader([first], delimiter=delim)))
    lowered = " ".join(fields).lower()
    markers = ("date", "дата", "operation", "операц")
    return fields if any(marker in lowered for marker in markers) else ()


def _epoch_ms(instant: datetime) -> int:
    return (instant - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(milliseconds=1)


def range_pilot_capabilities() -> SyncCapabilities | None:
    """Opt in at startup only on an isolated pilot deployment."""
    if os.getenv("MONORI_TBANK_RANGE_PILOT") != "1":
        return None
    return SyncCapabilities(
        timezone=ZoneInfo("Europe/Moscow"), selection="range", history="unknown", resume="window"
    )


def _invalid_csv(journey: Journey, stage: Stage) -> Never:
    journey.mark(stage)
    raise PublicConnectorError(STATEMENT_INVALID)


def _column_name(raw: str) -> str:
    name = " ".join(raw.strip().lstrip("\ufeff").lower().split())
    aliases = {
        "transaction date": "operation date",
        "transaction date and time": "operation date",
        "operation date and time": "operation date",
        "дата и время операции": "дата операции",
        "transaction amount": "operation amount",
        "transaction status": "status",
        "transaction description": "description",
        "статус операции": "статус",
        "описание операции": "описание",
    }
    return aliases.get(name, name)


def _check_columns(header: list[str], journey: Journey) -> int:
    fields = [HEADER_ALIASES.get(column) for column in header]
    if not any(fields):
        _invalid_csv(journey, "csv_header")
    required: dict[str, Stage] = {
        "op_date": "csv_date",
        "op_amount": "csv_amount",
        "description": "csv_description",
        "status": "csv_status",
    }
    for name, stage in required.items():
        if fields.count(name) != 1:
            _invalid_csv(journey, stage)
    if len(header) < MIN_STATEMENT_COLUMNS:
        _invalid_csv(journey, "csv_short")
    return fields.index("op_date")


def _validate_export(text: str, journey: Journey, *, legacy: bool) -> tuple[str, str | None]:
    """Validate complete CSV records before passing them to the line-oriented importer."""
    source = io.StringIO(text, newline="")
    lines = (line for line in source if line.strip())
    first = next(lines, "")
    if re.fullmatch(r"sep=[;,]", first.strip(), re.IGNORECASE):
        first = next(lines, "")
    if not first.strip():
        _invalid_csv(journey, "csv_empty")
    delimiter = next((char for char in first if char in "\t;,"), ",")
    header = [
        _column_name(part)
        for part in next(csv.reader([first.strip()], delimiter=delimiter, strict=True))
    ]
    fields = {HEADER_ALIASES.get(name) for name in header}
    if legacy and not {"op_date", "op_amount"} <= fields:
        if {"op_date", "amount"} <= fields:
            columns = " | ".join(statement_header(text))
            message = f"{STATEMENT_INVALID} Columns: {columns}."
            raise PublicConnectorError(message)
        return text, None
    index = _check_columns(header, journey)
    header.insert(0, header.pop(index))
    normalized = io.StringIO()
    writer = csv.writer(normalized, delimiter=delimiter)
    writer.writerow(header)
    for row in csv.reader(source, delimiter=delimiter, strict=True):
        if not row or (len(row) == 1 and not row[0].strip()):
            continue
        if len(row) != len(header):
            _invalid_csv(journey, "csv_width")
        row.insert(0, row.pop(index))
        if _column_name(row[0]) in HEADER_FIRST_CELLS:
            _invalid_csv(journey, "csv_repeated")
        writer.writerow(" ".join(value.splitlines()) for value in row)
    return normalized.getvalue(), delimiter


def _parse_export(
    text: str, journey: Journey, *, legacy: bool
) -> tuple[list[ImportRow], list[ParseError]]:
    try:
        normalized, delimiter = _validate_export(text, journey, legacy=legacy)
    except csv.Error:
        _invalid_csv(journey, "csv_quoting")
    try:
        return parse_statement(normalized, delimiter=delimiter)
    except (ValueError, OverflowError):
        _invalid_csv(journey, "csv_value")


def _range_statement(text: str, plan: PullPlan, journey: Journey) -> SyncBatch:
    """Filter dates without claiming that the CSV was not clipped."""
    rows, errors = _parse_export(text, journey, legacy=False)
    if errors:
        _invalid_csv(journey, "csv_value")
    selected = tuple(
        row.to_sync_dict()
        for row in rows
        if plan.period.contains(date.fromisoformat(row.date[:10]))
    )
    log.info(
        "bank_sync bank=tbank stage=statement_filter parsed=%d selected=%d",
        len(rows),
        len(selected),
    )
    if len(selected) != len(rows):
        logging.getLogger(__name__).warning("T-Bank returned rows outside the requested period")
    return SyncBatch(window=plan.period, rows=selected)


def _attach_statement_links(rows: tuple[SyncRow, ...], details: tuple[SyncRow, ...]) -> None:
    """Use only one-to-one matches. Never append a partial feed to the statement."""

    def key(row: SyncRow) -> tuple[str, int, str, str]:
        return (
            row.date,
            row.amount,
            row.currency or "RUB",
            " ".join(row.description.casefold().split()),
        )

    counts = Counter(map(key, rows))
    counts_feed = Counter(map(key, details))
    links = {key(row): row for row in details if row.bank_operation and counts_feed[key(row)] == 1}
    for row in rows:
        detail = links.get(key(row))
        if detail is None or counts[key(row)] != 1:
            continue
        card = masked_card(detail.card)
        if card and masked_card(row.card) not in ("", card):
            continue
        if detail.mcc and row.mcc and detail.mcc != row.mcc:
            continue
        row.bank_operation = detail.bank_operation


@register
class TBankPlaywrightConnector(PlaywrightConnector):
    """Represent TBankPlaywrightConnector."""

    bank = "tbank"
    kind = "playwright"
    label = "T-Bank (browser sync)"
    debug_name = "tbank"
    checkpoint_login = True
    _skipped_sign_in = False
    capabilities = range_pilot_capabilities()
    connection_params: ClassVar[list[ConnectorParam]] = [
        ConnectorParam(name="phone", label="Phone", required=True),
        ConnectorParam(name="password", label="Password", secret=True, required=True),
    ]
    account_params: ClassVar[list[ConnectorParam]] = [
        ConnectorParam(
            name="account",
            label="T-Bank account number",
            required=True,
            help="The number from the account's operations link in the cabinet"
            " (/mybank/operations/?account=<id>); the sync pulls exactly that"
            " account.",
        ),
    ]

    URL_LOGIN = "https://www.tbank.ru/auth/login/"
    URL_HOME = "https://www.tbank.ru/mybank/"
    URL_OPERATIONS = "".join(ROUTES["tbank"])

    SEL_PHONE = "[automation-id='phone-input']"
    SEL_PASSWORD = "[automation-id='password-input']"  # noqa: S105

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
            or page.query_selector(self.SEL_PASSWORD)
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
            or page.query_selector(self.SEL_PASSWORD)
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
        elif page.query_selector(self.SEL_PASSWORD):
            self.journey.mark("password")
            self._fill_credential(page, self.SEL_PASSWORD, "password")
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

    def operations_url(self, plan: PullPlan | None = None) -> str:
        """Return operations URL optionally scoped to configured bank account."""
        account = self.account_ref
        if plan is None and not account:
            fallback = self.credentials.get("account")
            account = str(fallback) if fallback is not None else ""
        account = (account or "").strip()
        if plan is not None:
            start, end = plan.period.utc_bounds(plan.capabilities.timezone)
            if not account or start is None:
                msg = "T-Bank period export requires an account and a finite start"
                raise ConnectorError(msg)
            query = urlencode(
                {
                    "account": account,
                    "rangeStart": _epoch_ms(start),
                    "rangeEnd": min(_epoch_ms(end) - 1, _epoch_ms(plan.snapshot_at)),
                },
                quote_via=quote,
            )
            return f"{self.URL_OPERATIONS}?{query}"
        if account:
            return f"{self.URL_OPERATIONS}?account={quote(account, safe='')}"
        return self.URL_OPERATIONS

    def _finish_period_login(self, page: _Page, url: str) -> None:
        """Handle late SSO only if the home screen skipped sign-in altogether."""
        login_routes = ("https://www.tbank.ru/auth/", "https://id.tbank.ru/auth/")
        if page.url.startswith(login_routes):
            for _ in range(10):
                if self.cancelled.is_set():
                    raise PublicConnectorError(OPERATIONS_FAILED)
                self.pause(page, 300)
                self._raise_if_auth_error(page)
                self._raise_if_access_denied(page)
                if not page.url.startswith(login_routes):
                    break
        if self._skipped_sign_in and page.url.startswith(login_routes):
            self._skipped_sign_in = False
            self.journey.mark("scope_auth")
            self._drive_sso_login(page)
            if not self.is_logged_in(page) or self.cancelled.is_set():
                raise PublicConnectorError(LOGIN_FAILED)
            self._checkpoint_cookies()
            page.goto(url, wait_until="domcontentloaded")
            self._raise_if_auth_error(page)
            self._raise_if_access_denied(page)

    def _recover_open(self, page: _Page, url: str, error: Exception) -> None:
        """Recover a failed first navigation only before any credentials were submitted."""
        issue = scope_issue(page.url, url)
        code = re.search(r"net::(ERR_[A-Z_]{1,48})\b", str(error))
        log.info(
            "bank_sync bank=tbank stage=open_error scope=%s code=%s skipped=%d",
            issue or "expected",
            code[1]
            if code
            else "timeout"
            if isinstance(error, PlaywrightTimeoutError)
            else "browser",
            int(self._skipped_sign_in),
        )
        if not self._skipped_sign_in or self.cancelled.is_set():
            raise error
        self._raise_if_auth_error(page)
        self._raise_if_access_denied(page)
        if page.url.startswith(("https://www.tbank.ru/auth/", "https://id.tbank.ru/auth/")):
            self._finish_period_login(page, url)
            _check_location(page, url)
            return
        if issue not in (None, "scope_home") and page.url != "chrome-error://chromewebdata/":
            raise error
        self._skipped_sign_in = False
        self.journey.mark("entry_retry")
        self._login(page)
        if self.cancelled.is_set() or not self.is_logged_in(page):
            raise PublicConnectorError(LOGIN_FAILED)
        self._checkpoint_cookies()
        page.goto(url, wait_until="domcontentloaded")

    def _open_period(self, page: _Page, url: str) -> None:
        """Reopen the original period once after a same-bank detour, before reading rows."""
        try:
            page.goto(url, wait_until="domcontentloaded")
        except PlaywrightError as error:
            self._recover_open(page, url, error)
        self._raise_if_auth_error(page)
        self._raise_if_access_denied(page)
        self._finish_period_login(page, url)
        issue = scope_issue(page.url, url)
        recoverable = ("scope_home", "scope_missing", "scope_path")
        if issue is not None and issue in recoverable:
            self.journey.mark(issue)
            self.pause(page, 1000)
            self._raise_if_auth_error(page)
            self._raise_if_access_denied(page)
            if self.cancelled.is_set():
                raise PublicConnectorError(OPERATIONS_FAILED)
            if scope_issue(page.url, url) in recoverable:
                self.journey.mark("scope_reopen")
                page.goto(url, wait_until="domcontentloaded")
                self._raise_if_auth_error(page)
                self._raise_if_access_denied(page)
        if failure := scope_issue(page.url, url):
            self.journey.mark(failure)
            if failure == "scope_auth":
                raise PublicConnectorError(LOGIN_EXPIRED)
            _check_location(page, url)

    def _read_operations(self, page: _Page, plan: PullPlan | None, url: str) -> list[SyncRow]:
        """Try the dedicated feed with the original filters before a linkless export."""
        try:
            return read_feed(page, plan, url)
        except FeedUnavailableError:
            if self.cancelled.is_set():
                raise PublicConnectorError(OPERATIONS_FAILED) from None
        _check_location(page, url)
        direct = url.replace(self.URL_OPERATIONS, self.URL_OPERATIONS + "feed/", 1)
        account = (
            (self.account_ref or "").strip() if plan and plan.period.start == ALL_TIME_START else ""
        )
        with archive_links(page, url, account, self.cancelled.is_set) as collect:
            page.goto(direct, wait_until="domcontentloaded")
            self._raise_if_auth_error(page)
            self._raise_if_access_denied(page)
            if plan and account and (archive := collect()):
                return [
                    row
                    for row in archive
                    if plan.period.contains(date.fromisoformat(row.date[:10]))
                ]
        try:
            return read_feed(page, plan, url)
        except FeedUnavailableError:
            _check_location(page, url)
            logging.getLogger(__name__).warning(
                "T-Bank: no readable feed on either route; using CSV without operation links"
            )
            page.goto(url, wait_until="domcontentloaded")
            _check_location(page, url)
            raise

    def _period_feed(self, page: _Page, plan: PullPlan, url: str) -> list[SyncRow]:
        """Discard a partial feed and restart once after a late filter reset."""
        try:
            return self._read_operations(page, plan, url)
        except MissingScopeError:
            self._raise_if_auth_error(page)
            self._raise_if_access_denied(page)
            self.journey.mark("scope_reopen")
            self._open_period(page, url)
            return self._read_operations(page, plan, url)

    def _read_period(self, page: _Page, plan: PullPlan, url: str) -> SyncBatch | None:
        """Restart a transient browser navigation once, never a login or download."""
        for attempt in range(2):
            try:
                self.journey.mark("operations_open")
                account = (
                    (self.account_ref or "").strip() if plan.period.start == ALL_TIME_START else ""
                )
                with archive_links(page, url, account, self.cancelled.is_set) as collect:
                    self._open_period(page, url)
                    self.journey.mark("operations_read")
                    archive = collect() if account else ()
                    if archive:
                        self.journey.mark("feed_transactions")
                        return SyncBatch(
                            window=plan.period,
                            rows=tuple(
                                row
                                for row in archive
                                if plan.period.contains(date.fromisoformat(row.date[:10]))
                            ),
                        )
                    log.info("bank_sync bank=tbank stage=dom_fallback")
                    rows = self._period_feed(page, plan, url)
            except FeedUnavailableError:
                return None
            except PlaywrightError as error:
                self._raise_if_auth_error(page)
                self._raise_if_access_denied(page)
                transient = re.search(
                    r"^(?:Page\.goto: )?net::ERR_"
                    r"(?:ABORTED|CONNECTION_RESET|CONNECTION_CLOSED|EMPTY_RESPONSE)\b"
                    r"|^(?:Page\.evaluate: )?Execution context was destroyed\b"
                    r"|^Page\.goto: Navigation to .* is interrupted by another navigation",
                    str(error),
                )
                if not transient or scope_issue(page.url, url) not in (None, "scope_home"):
                    self.journey.mark("browser_error")
                    raise
                self.journey.mark("navigation_interrupted")
                if attempt or self.cancelled.is_set():
                    break
                self.pause(page, 1000)
                self._raise_if_auth_error(page)
                self._raise_if_access_denied(page)
                if self.cancelled.is_set() or scope_issue(page.url, url) not in (
                    None,
                    "scope_home",
                ):
                    break
            else:
                self.journey.mark("feed_transactions" if rows else "feed_no_items")
                return SyncBatch(window=plan.period, rows=tuple(rows))
        msg = "T-Bank operations navigation was interrupted. Retry bank sync."
        raise PublicConnectorError(msg)

    @override
    def download_period(self, page: _Page, plan: PullPlan) -> SyncBatch:
        """
        Read a scoped feed or export without claiming verified coverage.
        """
        url = self.operations_url(plan)
        try:
            try:
                batch = self._read_period(page, plan, url)
            except FeedLimitError as limit:
                self.journey.mark("feed_deadline")
                details = tuple(limit.resolved.values())
            else:
                if batch is not None and plan.period.start != ALL_TIME_START:
                    return batch
                details = batch.rows if batch is not None else ()
            _check_location(page, url)
            if self.cancelled.is_set():
                raise PublicConnectorError(OPERATIONS_FAILED)
            if details or page.url != url:
                self._open_period(page, url)
            self.journey.mark("operations_export")
            self._open_export(page, url)
        except PlaywrightError:
            self._raise_if_auth_error(page)
            raise PublicConnectorError(OPERATIONS_FAILED) from None
        with tempfile.NamedTemporaryFile(suffix=".csv") as tmp:
            path = pathlib.Path(tmp.name)
            try:
                self._download_csv(page, path, url)
            except PlaywrightError:
                raise PublicConnectorError(EXPORT_FAILED) from None
            if path.stat().st_size > MAX_BATCH_BYTES:
                return SyncBatch(window=plan.period, rows=())
            statement = _range_statement(decode_statement(path.read_bytes()), plan, self.journey)
            if details:
                _attach_statement_links(statement.rows, details)
            log.info(
                "bank_sync bank=tbank stage=statement_links collected=%d matched=%d rows=%d",
                len(details),
                sum(bool(row.bank_operation) for row in statement.rows),
                len(statement.rows),
            )
            return statement

    def _open_export(self, page: _Page, url: str) -> None:
        ready = page.locator(self.SEL_EXPORT_READY).first
        ready.wait_for(state="visible", timeout=self.LOGIN_TIMEOUT_MS)
        _check_location(page, url)
        if page.locator(self.SEL_DIRECT_CSV).count():
            return
        trigger = page.locator(self.SEL_EXPORT_TRIGGER).first
        if trigger.count():
            trigger.click(timeout=self.LOGIN_TIMEOUT_MS)
        else:
            page.locator(self.SEL_DIRECT_CSV).first.wait_for(
                state="visible", timeout=self.LOGIN_TIMEOUT_MS
            )

    def _download_csv(self, page: _Page, path: pathlib.Path, url: str) -> None:
        _check_location(page, url)
        with page.expect_download(timeout=self.LOGIN_TIMEOUT_MS) as dl:
            if not self.click_export_format(page):
                raise PublicConnectorError(EXPORT_FAILED)
        dl.value.save_as(str(path))
        _check_location(page, url)

    @override
    def download_and_parse(self, page: _Page, _since: str | None) -> list[SyncRow]:
        """
        Read operations from the feed with an export fallback.
        """
        url = self.operations_url()
        page.goto(url, wait_until="domcontentloaded")

        with contextlib.suppress(Exception):
            page.wait_for_load_state("networkidle", timeout=self.LOGIN_TIMEOUT_MS)
        self.pause(page, 2_500)
        details: tuple[SyncRow, ...] = ()
        try:
            return self._read_operations(page, None, url)
        except FeedLimitError as limit:
            self.journey.mark("feed_deadline")
            _check_location(page, url)
            if self.cancelled.is_set():
                raise PublicConnectorError(OPERATIONS_FAILED) from None
            details = tuple(limit.resolved.values())
            page.goto(url, wait_until="domcontentloaded")
            _check_location(page, url)
        except FeedUnavailableError:
            pass
        self.shot(page, "08-operations")

        self._open_export(page, url)
        self.pause(page, 1_000)
        self.shot(page, "09-export-menu")
        with tempfile.NamedTemporaryFile(suffix=".csv") as tmp:
            path = pathlib.Path(tmp.name)
            self._download_csv(page, path, url)
            text = decode_statement(path.read_bytes())
        rows, errors = _parse_export(text, self.journey, legacy=True)
        if errors:
            reasons = ", ".join(
                f"{reason}: {count}" for reason, count in Counter(e.error for e in errors).items()
            )
            header = statement_header(text)
            columns = f" Columns: {' | '.join(header)}." if header else ""
            message = f"{STATEMENT_INVALID} Invalid rows: {len(errors)} ({reasons}).{columns}"
            raise PublicConnectorError(message)
        if not rows:
            raise PublicConnectorError(STATEMENT_EMPTY)
        result = [row.to_sync_dict() for row in rows]
        if details:
            _attach_statement_links(tuple(result), details)
        return result

    def click_export_format(self, page: _Page) -> bool:
        """Try to choose CSV export in dropdown and report whether it was found."""
        with contextlib.suppress(Exception):
            page.locator(self.SEL_EXPORT_CSV).first.click(timeout=5_000)
            return True
        for label in self.EXPORT_FORMAT_LABELS:
            with contextlib.suppress(Exception):
                page.get_by_text(label, exact=False).first.click(timeout=2_500)
                return True
        return False
