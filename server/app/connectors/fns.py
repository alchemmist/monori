# Copyright (c) 2026
"""FNS My Receipts: interactive sign-in, then read-only fiscal receipt sync."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from http import HTTPStatus
from time import monotonic
from typing import TYPE_CHECKING, ClassVar, Never, cast, override
from zoneinfo import ZoneInfo

import httpx

from monori.common import JsonObject, array_value, decode_json, object_value, string_value
from monori.server.app.connectors import fns_validation
from monori.server.app.connectors.base import (
    CAPTCHA_REFRESH,
    ConnectorChallenge,
    ConnectorError,
    ConnectorParam,
    PublicConnectorError,
    SyncResult,
    register,
)
from monori.server.app.connectors.diagnostics import log
from monori.server.app.connectors.fns_captcha import (
    _PHONE,
    _captcha_complete,
    _captcha_prompt,
    _capture_due,
    _capture_puzzle,
    _click_checkbox,
    _frame_status,
    _next_answer,
    _refresh_puzzle,
    _requires_checkbox,
    _submit_enabled,
)
from monori.server.app.connectors.fns_tls import api_client, browser_environment
from monori.server.app.connectors.periods import PullPlan, SyncCapabilities
from monori.server.app.connectors.playwright import (
    USER_AGENT,
    PlaywrightConnector,
    PlaywrightError,
    PlaywrightTimeoutError,
    load_sync_playwright,
)
from monori.server.app.fns import (
    FNS_CONFIRMATION_REQUIRED,
    FNS_PROCESSING_FAILED,
    FNS_SYNC_FAILED,
    FNS_TIMEOUT,
    Receipt,
    receipt_from_fiscal,
)

if TYPE_CHECKING:
    from playwright import sync_api

    from monori.server.app.connectors.diagnostics import Stage

_ORIGIN = "https://lkdr.nalog.ru"
_LOGIN = _ORIGIN + "/login"
_API = _ORIGIN + "/api/v1/"
_UNAUTHORIZED = {HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN}
_REJECTED = _UNAUTHORIZED | {HTTPStatus.BAD_REQUEST}
_SMS_START_FAILED = "FNS could not start SMS verification. Wait a few minutes and sign in again."
_SMS_VERIFY_FAILED = "FNS could not verify the SMS code. Restart sign-in to request a new code."
_RENEW_FAILED = "FNS returned an invalid session response. Try syncing again later."
_LOGIN_FAILED = "FNS sign-in failed. Please check the phone number and try again."
_REFRESH_FAILED = "FNS could not refresh the CAPTCHA. Please restart sign-in."
_UNSUPPORTED = "This FNS CAPTCHA is unavailable or unsupported. Please retry sign-in."
_DIGIT = 'input[type="tel"][maxlength="1"]'
_SUBMIT = 'button[type="submit"]'
_CAPTCHA = 'iframe[src^="https://captcha-api.yandex.ru/"][title="SmartCaptcha {}"]:visible'
_SMS_LENGTH = 6
_STORAGE = """
() => {
    const read = key => localStorage.getItem(key) || sessionStorage.getItem(key);
    return {token: read('auth.token'), refreshToken: read('refresh.token'),
            sourceDeviceId: read('sourceDeviceId')};
}
"""


def _phone(credentials: JsonObject) -> str:
    phone = credentials.get("phone")
    if credentials.get("consent") != "yes":
        msg = "Confirm consent to FNS personal data processing before signing in."
        raise PublicConnectorError(msg)
    digits = re.sub(r"[ ()-]", "", phone) if isinstance(phone, str) else ""
    match = re.fullmatch(r"(?:\+?7|8)?([0-9]{10})", digits)
    if not match:
        msg = "Enter a valid Russian phone number for FNS."
        raise PublicConnectorError(msg)
    return match[1]


def _require_origin(page: sync_api.Page) -> None:
    if not page.url.startswith(_ORIGIN + "/"):
        raise PublicConnectorError(_LOGIN_FAILED)


def _fail_captcha(stage: str, category: str, *, refresh: bool = False) -> Never:
    log.warning(
        "fns_captcha stage=%s phase=%s category=%s",
        stage,
        "refresh" if refresh else "initial",
        category,
    )
    if refresh:
        raise PublicConnectorError(_REFRESH_FAILED) from None
    raise PublicConnectorError(FNS_TIMEOUT if category == "timeout" else _UNSUPPORTED) from None


def _wait_for_captcha(
    page: sync_api.Page,
    checkbox: sync_api.Locator,
    advanced: sync_api.Locator,
    previous: bytes | None,
    *,
    clicked: bool,
) -> tuple[bool, bytes] | None:
    deadline = monotonic() + 8
    while True:
        _require_origin(page)
        expired = monotonic() >= deadline
        stage, category = "submit", "missing"
        try:
            if _captcha_complete(page.locator(_SUBMIT), previous):
                return None
            stage = "frame"
            frames = advanced.count()
            if frames:
                stage, category = _frame_status(frames)
                if frames == 1:
                    result = _capture_puzzle(advanced, previous)
                    if isinstance(result, bytes):
                        return True, result
                    category = result
            elif _requires_checkbox(stage, category, previous, checkbox):
                if _capture_due(clicked=clicked, expired=expired):
                    stage = "checkbox_capture"
                    return False, checkbox.screenshot(
                        mask=[page.locator(_PHONE)], scale="css", timeout=1000
                    )
            else:
                clicked = False
        except PlaywrightError as error:
            category = fns_validation.browser_failure(error)
        if expired:
            _fail_captcha(stage, category, refresh=previous is not None)
        page.wait_for_timeout(100)


def _answer_captcha(widget: sync_api.Locator, answer: str) -> None:
    field = widget.content_frame.locator('input:is([type="text"], :not([type])):visible')
    if field.count() != 1:
        _fail_captcha("answer_field", "not_unique")
    field.fill(answer)
    field.press("Enter")


class _FnsResponseError(PublicConnectorError):
    def __init__(self, status: int, message: str | None = None) -> None:
        super().__init__(message or fns_validation.service_error(status))
        self.status = status


def _json(response: httpx.Response) -> JsonObject:
    response.raise_for_status()
    return object_value(decode_json(response.content), "FNS response")


@register
class FnsConnector(PlaywrightConnector):
    """Keep the browser only for a human login; cache tokens in Monori's encrypted session."""

    _login_step = "launch"
    bank = "fns"
    kind = "playwright"
    label = "FNS My Receipts"
    scheduled_session = True
    capabilities = SyncCapabilities(
        timezone=ZoneInfo("Europe/Moscow"), selection="range", history="unknown", resume="replay"
    )
    connection_params: ClassVar[list[ConnectorParam]] = [
        ConnectorParam(name="phone", label="Phone", required=True),
        ConnectorParam(name="consent", label="Consent to FNS data processing", required=True),
    ]

    def _captcha(self, page: sync_api.Page) -> None:
        self.journey.mark("fns_captcha")
        checkbox = page.locator("#captcha-container " + _CAPTCHA.format("checkbox"))
        advanced = page.locator(_CAPTCHA.format("advanced"))
        submit = page.locator(_SUBMIT)
        previous = None
        clicked = False
        for _ in range(32):
            stage = "frame"
            refresh = previous is not None
            try:
                capture = _wait_for_captcha(page, checkbox, advanced, previous, clicked=clicked)
                if capture is None:
                    return
                puzzle, image = capture

                clicked = False
                previous = None
                answer = self.ask_sms(_captcha_prompt(image, puzzle=puzzle))
                self.journey.mark("fns_captcha")
                _require_origin(page)
                refresh = puzzle and answer == CAPTCHA_REFRESH
                stage = "submit"
                if _submit_enabled(submit):
                    return
                stage = "frame"
                if not _next_answer(advanced, checkbox, answer, puzzle=puzzle):
                    continue
                if refresh:
                    stage = "refresh_click"
                    _refresh_puzzle(advanced, image)
                    previous = image
                elif puzzle:
                    stage = "text_answer"
                    _answer_captcha(advanced, answer)
                    page.wait_for_timeout(700)
                else:
                    stage = "checkbox_click"
                    clicked = _click_checkbox(checkbox, answer)
            except PlaywrightError as error:
                _fail_captcha(stage, fns_validation.browser_failure(error), refresh=refresh)
        _fail_captcha("challenge", "attempt_limit", refresh=previous is not None)

    def _prepare_phone(self, page: sync_api.Page, phone: str) -> None:
        self._login_step = "navigate"
        response = page.goto(_LOGIN, wait_until="domcontentloaded")
        _require_origin(page)
        if response and not response.ok:
            raise _FnsResponseError(response.status)
        self._login_step = "phone"
        field = page.locator(_PHONE)
        field.fill(phone)
        if re.sub(r"\D", "", field.input_value()) != "7" + phone:
            raise PublicConnectorError(_LOGIN_FAILED)
        self._login_step = "consent"
        checkbox = page.locator('input[type="checkbox"]')
        if not checkbox.is_checked():
            page.locator('label:has(input[type="checkbox"])').click()
        if not checkbox.is_checked():
            raise PublicConnectorError(_LOGIN_FAILED)

    def _sign_in(self, page: sync_api.Page, phone: str) -> JsonObject:
        self._prepare_phone(page, phone)
        self._captcha(page)
        self.journey.mark("fns_sms_start")
        with page.expect_response(_ORIGIN + "/api/v2/auth/challenge/phone/start") as started:
            page.locator(_SUBMIT).click()
        if not started.value.ok:
            raise _FnsResponseError(started.value.status, _SMS_START_FAILED)
        self.journey.mark("fns_sms")
        digits = page.locator(_DIGIT)
        digits.nth(_SMS_LENGTH - 1).wait_for(state="visible")
        for _ in range(3):
            _require_origin(page)
            code = self.ask_sms(
                ConnectorChallenge(
                    kind="code", prompt="Enter the SMS code from FNS.", code_length=_SMS_LENGTH
                )
            )
            self.journey.mark("fns_sms")
            _require_origin(page)
            if not re.fullmatch(r"[0-9]{6}", code):
                continue
            for i, digit in enumerate(code):
                digits.nth(i).fill(digit)
            with page.expect_response(_API + "auth/challenge/phone/verify") as verified:
                page.locator(_SUBMIT).click()
            if verified.value.status == HTTPStatus.UNPROCESSABLE_ENTITY:
                raise _FnsResponseError(verified.value.status, _SMS_VERIFY_FAILED)
            if verified.value.status in _REJECTED:
                continue
            if not verified.value.ok:
                raise _FnsResponseError(verified.value.status)
            page.wait_for_function("() => (" + _STORAGE + ")().token")
            _require_origin(page)
            return object_value(page.evaluate(_STORAGE), "FNS session")
        raise PublicConnectorError(_LOGIN_FAILED)

    def _login(self) -> JsonObject:
        if not self.credentials:
            raise PublicConnectorError(FNS_CONFIRMATION_REQUIRED)
        phone = _phone(self.credentials)
        self._login_step = "launch"
        self.journey.mark("login")
        with (
            browser_environment() as environment,
            load_sync_playwright()() as runtime,
            cast("sync_api.Playwright", runtime).chromium.launch(
                headless=self.headless(), env=environment
            ) as browser,
        ):
            self._login_step = "new_page"
            page = browser.new_page(user_agent=USER_AGENT)
            page.set_default_timeout(self.LOGIN_TIMEOUT_MS)
            return self._sign_in(page, phone)

    def _renew(self, client: httpx.Client) -> JsonObject:
        saved = self.session or {}
        refresh = saved.get("refreshToken")
        device = saved.get("sourceDeviceId")
        if not refresh or not device:
            return self._login()
        response = client.post(
            "auth/token",
            json={
                "refreshToken": refresh,
                "deviceInfo": {
                    "sourceDeviceId": device,
                    "sourceType": "WEB",
                    "appVersion": "1.0.0",
                    "metaDetails": {"userAgent": USER_AGENT},
                },
            },
        )
        if response.status_code in _REJECTED:
            if not self.credentials:
                raise _FnsResponseError(response.status_code, FNS_CONFIRMATION_REQUIRED)
            return self._login()
        try:
            data = _json(response)
        except (TypeError, ValueError):
            raise _FnsResponseError(response.status_code, _RENEW_FAILED) from None
        token = data.get("token")
        if not isinstance(token, str) or not token.strip():
            raise _FnsResponseError(response.status_code, _RENEW_FAILED)
        return {
            "token": token,
            "refreshToken": data.get("refreshToken") or refresh,
            "sourceDeviceId": device,
        }

    def _post(self, client: httpx.Client, path: str, payload: JsonObject) -> JsonObject:
        if self.cancelled.is_set():
            raise ConnectorError(FNS_SYNC_FAILED)
        stage: Stage = "fns_receipts" if path == "receipt" else "fns_fiscal_data"
        self.journey.mark(stage)
        token = (self.session or {}).get("token")
        if isinstance(token, str) and token:
            response = client.post(path, json=payload, headers={"Authorization": "Bearer " + token})
            if response.status_code not in _UNAUTHORIZED:
                return _json(response)
        self.journey.mark("fns_renew")
        self.session = self._renew(client)
        token = string_value(self.session["token"], "FNS token")
        if not token:
            raise PublicConnectorError(FNS_CONFIRMATION_REQUIRED)
        self._checkpoint = self.session
        self.journey.mark(stage)
        response = client.post(path, json=payload, headers={"Authorization": "Bearer " + token})
        if response.status_code in _UNAUTHORIZED:
            raise _FnsResponseError(response.status_code, FNS_CONFIRMATION_REQUIRED)
        return _json(response)

    def sync_receipts(self, plan: PullPlan) -> SyncResult:
        """Keep the frozen receipt range on the worker across login challenges."""
        if plan.capabilities != self.capabilities:
            msg = (
                "FNS sync settings differ between the API and worker. "
                "Update both to the same version."
            )
            raise PublicConnectorError(msg)
        return self._start(plan)

    def _dates(self, request: str | PullPlan | None) -> tuple[str, str]:
        """Import 30 days initially; overlap incremental syncs by a week for late receipts."""
        if isinstance(request, PullPlan):
            if request.period.start is None:
                raise ConnectorError(FNS_SYNC_FAILED)
            return request.period.start.isoformat(), request.period.end.isoformat()
        end = datetime.now(self.capabilities.timezone).date()
        start = (
            datetime.fromisoformat(request).date() - timedelta(days=7)
            if request
            else end - timedelta(days=29)
        )
        return start.isoformat(), end.isoformat()

    def _receipt(
        self, client: httpx.Client, key: str, row: JsonObject, index: int
    ) -> Receipt | None:
        try:
            data = self._post(client, "receipt/fiscal_data", {"key": key})
        except httpx.HTTPStatusError as error:
            if fns_validation.skip_detail(error, self.journey, index):
                return None
            raise
        for name in ("fiscalDriveNumber", "fiscalDocumentNumber"):
            if name in row and str(row[name]) != str(data[name]):
                raise PublicConnectorError(FNS_PROCESSING_FAILED)
        return receipt_from_fiscal(data)

    def _receipts(self, client: httpx.Client, request: str | PullPlan | None) -> list[Receipt]:
        start, end = self._dates(request)
        query: JsonObject = {
            "limit": 10,
            "dateFrom": start,
            "dateTo": end,
            "orderBy": "CREATED_DATE:ASC",
            "inn": None,
            "kktOwner": None,
        }
        seen: set[str] = set()
        receipts: dict[str, Receipt] = {}
        offset = skipped = 0
        while True:
            page = self._post(client, "receipt", {**query, "offset": offset})
            entries = array_value(page["receipts"], "FNS receipts")
            previous = len(seen)
            for entry in entries:
                row = object_value(entry, "FNS receipt")
                key = string_value(row["key"], "FNS receipt key")
                if not key:
                    raise PublicConnectorError(FNS_PROCESSING_FAILED)
                if key in seen:
                    continue
                seen.add(key)
                receipt = self._receipt(client, key, row, len(seen))
                if receipt is None:
                    skipped += 1
                    continue
                _store_receipt(receipts, receipt, request)

            if page["hasMore"] is False:
                if fns_validation.all_rejected(self.journey, len(seen), skipped):
                    raise _FnsResponseError(HTTPStatus.UNPROCESSABLE_ENTITY)
                return list(receipts.values())
            if page["hasMore"] is not True or len(seen) == previous:
                raise PublicConnectorError(FNS_PROCESSING_FAILED)
            offset += len(entries)

    @override
    def _browse(self, request: str | PullPlan | None) -> None:
        try:
            if self.credentials:
                _phone(self.credentials)
            with api_client(_ORIGIN, _API, USER_AGENT) as client:
                receipts = self._receipts(client, request)
            result = SyncResult(
                rows=[],
                session=self.session,
                receipts=receipts,
                manual_receipts=isinstance(request, PullPlan),
            )
            self.journey.mark("finished")
            self.from_worker.put(("result", result))
        except (
            ConnectorError,
            PlaywrightError,
            httpx.HTTPError,
            KeyError,
            TypeError,
            ValueError,
            OSError,
        ) as error:
            status = error.status if isinstance(error, _FnsResponseError) else None
            if isinstance(error, httpx.HTTPStatusError):
                status = error.response.status_code
            fns_validation.log_failure(self.journey, error, status, self._login_step)
            self.from_worker.put(("public_error", self._failure_message(error, status)))

    def _failure_message(self, error: Exception, status: int | None) -> str:
        if isinstance(error, PublicConnectorError):
            return str(error)
        if isinstance(error, (httpx.TimeoutException, PlaywrightTimeoutError, TimeoutError)):
            return FNS_TIMEOUT
        if isinstance(error, httpx.HTTPError):
            return fns_validation.service_error(status)
        if isinstance(error, PlaywrightError):
            return _LOGIN_FAILED
        if isinstance(error, (KeyError, TypeError, ValueError)):
            signing_in = self.journey.last in {"login", "fns_sms_start", "fns_sms"}
            return FNS_CONFIRMATION_REQUIRED if signing_in else FNS_PROCESSING_FAILED
        return FNS_SYNC_FAILED


def _store_receipt(
    receipts: dict[str, Receipt], receipt: Receipt, request: str | PullPlan | None
) -> None:

    if isinstance(request, PullPlan) and not request.period.contains(
        datetime.fromisoformat(receipt.issued).date()
    ):
        return
    if receipts.setdefault(receipt.key, receipt) != receipt:
        raise PublicConnectorError(FNS_PROCESSING_FAILED)
