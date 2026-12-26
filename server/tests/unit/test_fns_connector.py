# Copyright (c) 2026
"""Test FNS authentication boundaries and receipt sync without contacting the provider."""

from dataclasses import replace
from datetime import UTC, date, datetime
from http import HTTPStatus
from unittest.mock import MagicMock, Mock, call
from zoneinfo import ZoneInfo

import httpx
import pytest

from monori.common import JsonObject, decode_json
from monori.server.app.connectors import fns
from monori.server.app.connectors.base import (
    ConnectorError,
    PublicConnectorError,
    SmsRequiredError,
    get_connector_class,
)
from monori.server.app.connectors.fns import FnsConnector
from monori.server.app.connectors.periods import PullPlan, SyncPeriod
from monori.server.app.connectors.playwright import PlaywrightError, PlaywrightTimeoutError

_SESSION: JsonObject = {"token": "old", "refreshToken": "saved", "sourceDeviceId": "device"}
_CREDENTIALS: JsonObject = {"phone": "+7 (000) 000-00-00", "consent": "yes"}
_FISCAL: JsonObject = {
    "fiscalDriveNumber": "100",
    "fiscalDocumentNumber": 12,
    "fiscalSign": "13",
    "operationType": 1,
    "totalSum": "12.30",
    "ecashTotalSum": "10.00",
    "dateTime": "2026-01-15T12:30:00",
}
_EMPTY: JsonObject = {"receipts": [], "hasMore": False}


def _responses(monkeypatch: pytest.MonkeyPatch, *replies: JsonObject | int) -> list[httpx.Request]:
    pending = iter(replies)
    requests: list[httpx.Request] = []

    def send(_transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        requests.append(request)
        reply = next(pending)
        if isinstance(reply, int):
            return httpx.Response(reply, text="private provider error", request=request)
        return httpx.Response(HTTPStatus.OK, json=reply, request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", send)
    return requests


def test_fns_registered_and_scheduled_refresh_is_noninteractive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert get_connector_class("fns", "playwright") is FnsConnector
    assert FnsConnector.scheduled_session
    requests = _responses(
        monkeypatch, 401, {"token": "fresh", "refreshToken": "rotated", "other": "drop"}, _EMPTY
    )
    result = FnsConnector({}, _SESSION).sync("2026-01-20T01:02:03")
    assert result.session == {
        "token": "fresh",
        "refreshToken": "rotated",
        "sourceDeviceId": "device",
    }
    assert result.rows == []
    assert result.receipts == []
    first, refresh, retry = requests
    assert str(first.url) == "https://lkdr.nalog.ru/api/v1/receipt"
    assert first.headers["authorization"] == "Bearer old"
    assert str(refresh.url) == "https://lkdr.nalog.ru/api/v1/auth/token"
    assert "authorization" not in refresh.headers
    assert decode_json(refresh.content) == {
        "refreshToken": "saved",
        "deviceInfo": {
            "sourceType": "WEB",
            "appVersion": "1.0.0",
            "sourceDeviceId": "device",
            "metaDetails": {"userAgent": first.headers["user-agent"]},
        },
    }
    assert retry.headers["authorization"] == "Bearer fresh"
    assert retry.content == first.content
    query = decode_json(first.content)
    assert isinstance(query, dict)
    assert query["dateFrom"] == "2026-01-13"


@pytest.mark.parametrize("session", [None, _SESSION])
def test_scheduled_never_opens_browser(
    session: JsonObject | None, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    browser = Mock()
    monkeypatch.setattr(fns, "load_sync_playwright", browser)
    requests = _responses(monkeypatch, 401, 400)
    with pytest.raises(PublicConnectorError, match="manually"):
        FnsConnector({}, session).sync()
    browser.assert_not_called()
    assert len(requests) == (2 if session else 0)
    if session:
        assert "status=400" in caplog.text
        assert "private provider error" not in caplog.text


@pytest.mark.parametrize(
    "credentials",
    [{"phone": "70000000000"}, {**_CREDENTIALS, "consent": "no"}, {**_CREDENTIALS, "phone": "x"}],
)
def test_invalid_credentials_do_not_touch_fns(
    credentials: JsonObject, monkeypatch: pytest.MonkeyPatch
) -> None:
    requests = _responses(monkeypatch)
    with pytest.raises(PublicConnectorError, match=r"consent|phone"):
        FnsConnector(credentials, _SESSION).sync()
    assert not requests


def test_open_history_is_rejected_before_contacting_fns(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = _responses(monkeypatch)
    caps = replace(FnsConnector.capabilities, history="verified_end")
    monkeypatch.setattr(FnsConnector, "capabilities", caps)
    plan = PullPlan.resolve("all_available", datetime.now(UTC), caps)
    with pytest.raises(ConnectorError, match="FNS receipt sync failed"):
        FnsConnector({}, _SESSION).sync_receipts(plan)
    assert not requests


def test_manual_period_covers_both_days_across_overlapping_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests = _responses(
        monkeypatch,
        {"receipts": [{"key": "early"}, {"key": "a"}], "hasMore": True},
        {**_FISCAL, "fiscalSign": "1", "dateTime": "2018-03-31T23:59:59"},
        {**_FISCAL, "fiscalSign": "2", "dateTime": "2018-04-01T00:00:00"},
        {"receipts": [{"key": "a"}, {"key": "b"}, {"key": "late"}], "hasMore": False},
        {**_FISCAL, "fiscalSign": "3", "dateTime": "2018-04-02T23:59:59"},
        {**_FISCAL, "fiscalSign": "4", "dateTime": "2018-04-03T00:00:00"},
    )
    period = SyncPeriod(start=date(2018, 4, 1), end=date(2018, 4, 2))
    plan = PullPlan.resolve(period, datetime.now(UTC), FnsConnector.capabilities)
    result = FnsConnector(_CREDENTIALS, _SESSION).sync_receipts(plan)
    assert result.receipts is not None
    assert [r.key for r in result.receipts] == ["100:12:2", "100:12:3"]
    first, second = [decode_json(r.content) for r in requests if r.url.path.endswith("/receipt")]
    assert isinstance(first, dict)
    assert first["dateFrom"] == "2018-04-01"
    assert first["dateTo"] == "2018-04-02"
    assert first["offset"] == 0
    assert second == {**first, "offset": 2}


def test_paginated_initial_window_deduplicates_before_and_after_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests = _responses(
        monkeypatch,
        {"receipts": [{"key": "a"}, {"key": "a"}], "hasMore": True},
        _FISCAL,
        {"receipts": [{"key": "b"}, {"key": "c"}], "hasMore": False},
        _FISCAL,
        {**_FISCAL, "fiscalSign": "14"},
    )
    result = FnsConnector(_CREDENTIALS, _SESSION).sync()
    assert result.session == _SESSION
    assert result.rows == []
    assert result.receipts is not None
    assert [r.key for r in result.receipts] == ["100:12:13", "100:12:14"]
    assert result.receipts[0].amount == -1000
    first, second = [decode_json(r.content) for r in requests if r.url.path.endswith("/receipt")]
    assert isinstance(first, dict)
    assert first["offset"] == 0
    start = date.fromisoformat(str(first["dateFrom"]))
    assert (date.fromisoformat(str(first["dateTo"])) - start).days == 29
    assert second == {**first, "offset": 2}
    assert [decode_json(r.content) for r in requests if r.url.path.endswith("/fiscal_data")] == [
        {"key": "a"},
        {"key": "b"},
        {"key": "c"},
    ]


@pytest.mark.parametrize(
    "replies",
    [
        [{"receipts": [], "hasMore": True}],
        [{"receipts": [], "hasMore": "false"}],
        [{"receipts": [{"key": ""}], "hasMore": False}],
        [{"receipts": [{"key": "a"}], "hasMore": False}, {"invalid": "private"}],
        [{"receipts": [{"key": "a", "fiscalDriveNumber": "55"}], "hasMore": False}, _FISCAL],
        [
            {"receipts": [{"key": "a"}, {"key": "b"}], "hasMore": False},
            _FISCAL,
            {**_FISCAL, "totalSum": "12.31"},
        ],
    ],
)
def test_failed_pull_never_returns_partial_results_or_private_details(
    replies: list[JsonObject | int], monkeypatch: pytest.MonkeyPatch
) -> None:
    _responses(monkeypatch, *replies)
    with pytest.raises(PublicConnectorError, match="process an FNS receipt") as caught:
        FnsConnector({}, _SESSION).sync()
    assert "private" not in str(caught.value)


def test_rotated_token_checkpoint_survives_detail_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    _responses(
        monkeypatch,
        {"receipts": [{"key": "a"}], "hasMore": False},
        401,
        {"token": "fresh"},
        503,
    )
    with pytest.raises(PublicConnectorError, match="FNS is unavailable") as caught:
        FnsConnector({}, _SESSION).sync()
    assert caught.value.checkpoint == {**_SESSION, "token": "fresh"}


@pytest.mark.parametrize("reply", [{}, {"token": None}, {"token": ""}, {"token": "  "}])
def test_invalid_refresh_response_does_not_require_confirmation(
    reply: JsonObject, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    requests = _responses(monkeypatch, 401, {**reply, "refreshToken": "private-rotated"})
    with pytest.raises(PublicConnectorError, match="Try syncing again later") as caught:
        FnsConnector({}, _SESSION).sync()
    assert caught.value.checkpoint is None
    assert len(requests) == 2
    assert "bank=fns stage=fns_renew" in caplog.text
    assert "status=200" in caplog.text
    assert "private-rotated" not in caplog.text + str(caught.value)


def test_rejected_refresh_stops_after_one_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = _responses(monkeypatch, 403, {"token": "bad"}, 401)
    with pytest.raises(PublicConnectorError, match="manually"):
        FnsConnector({}, _SESSION).sync()
    assert len(requests) == 3


def test_cancelled_and_invalid_period_sync_do_not_contact_fns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests = _responses(monkeypatch)
    connector = FnsConnector({}, _SESSION)
    connector.close()
    with pytest.raises(ConnectorError, match="FNS receipt sync failed"):
        connector.sync()
    caps = replace(FnsConnector.capabilities, timezone=ZoneInfo("UTC"))
    plan = PullPlan.resolve("last_month", datetime.now(UTC), caps)
    with pytest.raises(PublicConnectorError, match="FNS sync settings differ"):
        FnsConnector({}, _SESSION).sync_receipts(plan)
    assert not requests


_PHONE = 'input[type="tel"]:not([maxlength="1"])'
_CONSENT = 'input[type="checkbox"]'
_SUBMIT = 'button[type="submit"]'
_WIDGET = 'iframe[src^="https://captcha-api.yandex.ru/"][title="SmartCaptcha {}"]:visible'
_CHECKBOX = "#captcha-container " + _WIDGET.format("checkbox")
_ADVANCED = _WIDGET.format("advanced")


@pytest.fixture
def login_page(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Provide independent controls for the phone mask, consent, CAPTCHA and SMS steps."""
    factory = MagicMock()
    browser = factory.return_value.__enter__.return_value.chromium.launch.return_value
    page: MagicMock = browser.__enter__.return_value.new_page.return_value
    page.url = "https://lkdr.nalog.ru/login"
    controls: dict[str, Mock] = {}
    page.locator.side_effect = lambda selector: controls.setdefault(selector, Mock())
    page.locator(_PHONE).input_value.return_value = "+7 (000) 000 00 00"
    page.locator(_CONSENT).is_checked.side_effect = [False, True]
    page.locator(_SUBMIT).is_enabled.return_value = False
    page.locator(_ADVANCED).count.return_value = 0
    widget = page.locator(_CHECKBOX)
    widget.screenshot.return_value = b"png"
    widget.bounding_box.return_value = {"width": 464, "height": 120}
    page.evaluate.return_value = _SESSION
    monkeypatch.setattr(fns, "load_sync_playwright", lambda: factory)
    return page


def test_login_parks_for_each_human_action(
    login_page: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    requests = _responses(monkeypatch, _EMPTY)
    submit = login_page.locator(_SUBMIT)
    submit.is_enabled.side_effect = [False] * 8 + [True]
    checkbox = login_page.locator(_CHECKBOX)
    advanced = login_page.locator(_ADVANCED)
    advanced.count.side_effect = [0, 0, 0, 1]
    advanced.screenshot.return_value = b"puzzle"
    text = advanced.content_frame.locator.return_value
    text.count.return_value = 1
    verify = login_page.expect_response.return_value.__enter__.return_value.value
    verify.status = 400
    connector = FnsConnector(_CREDENTIALS)
    try:
        with pytest.raises(SmsRequiredError) as first:
            connector.sync()
        login_page.locator(_PHONE).fill.assert_called_once_with("0000000000")
        login_page.locator('label:has(input[type="checkbox"])').click.assert_called_once()
        assert first.value.challenge.kind == "captcha"
        assert first.value.challenge.image_url == "data:image/png;base64,cG5n"
        for action in ("__refresh_captcha__", "click:464:10"):
            with pytest.raises(SmsRequiredError):
                connector.resume_sync(action)
        checkbox.click.assert_not_called()
        with pytest.raises(SmsRequiredError) as puzzle:
            connector.resume_sync("click:23:15")
        checkbox.click.assert_called_once_with(position={"x": 23, "y": 15}, timeout=3000)
        assert puzzle.value.challenge.image_url == "data:image/png;base64,cHV6emxl"
        submit.click.assert_not_called()
        with pytest.raises(SmsRequiredError) as sms:
            connector.resume_sync("test answer")
        text.fill.assert_called_once_with("test answer")
        text.press.assert_called_once_with("Enter")
        assert sms.value.challenge.kind == "code"
        assert sms.value.challenge.code_length == 6
        with pytest.raises(SmsRequiredError):
            connector.resume_sync("bad")
        login_page.expect_response.assert_not_called()
        with pytest.raises(SmsRequiredError):
            connector.resume_sync("000000")
        verify.status = 200
        result = connector.resume_sync("123456")
        digits = login_page.locator('input[type="tel"][maxlength="1"]')
        assert digits.nth.return_value.fill.call_args_list[-6:] == [call(d) for d in "123456"]
        assert result.session == _SESSION
        assert requests[0].headers["authorization"] == "Bearer old"
    finally:
        connector.close()


@pytest.mark.parametrize("reason", ["offsite", "mask", "consent", "browser"])
def test_login_fails_closed_before_submission(login_page: MagicMock, reason: str) -> None:
    if reason == "offsite":
        login_page.url = "https://lkdr.nalog.ru.example.org/login"
    elif reason == "mask":
        login_page.locator(_PHONE).input_value.return_value = "+7 (700) 000 00 00"
    elif reason == "consent":
        login_page.locator(_CONSENT).is_checked.side_effect = [False, False]
    else:
        login_page.goto.side_effect = PlaywrightError("private browser details")
    with pytest.raises(PublicConnectorError, match="sign-in failed") as caught:
        FnsConnector(_CREDENTIALS).sync()
    assert "private" not in str(caught.value)
    login_page.locator(_SUBMIT).click.assert_not_called()
    if reason == "offsite":
        login_page.locator(_PHONE).fill.assert_not_called()


@pytest.mark.parametrize("reason", ["missing", "unsupported", "stalled"])
def test_unsupported_captcha_stops_without_submitting(
    login_page: MagicMock, reason: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    connector = FnsConnector(_CREDENTIALS)
    if reason == "missing":
        login_page.locator(_CHECKBOX).screenshot.side_effect = PlaywrightError("missing")
    answer = "text" if reason == "unsupported" else "__refresh_captcha__"
    monkeypatch.setattr(connector, "ask_sms", Mock(return_value=answer))
    with pytest.raises(PublicConnectorError, match="unsupported"):
        connector.sync()
    login_page.locator(_SUBMIT).click.assert_not_called()


def test_sms_service_failure_does_not_read_tokens(
    login_page: MagicMock, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    login_page.locator(_SUBMIT).is_enabled.return_value = True
    verify = login_page.expect_response.return_value.__enter__.return_value.value
    verify.status = 503
    verify.ok = False
    connector = FnsConnector(_CREDENTIALS)
    monkeypatch.setattr(connector, "ask_sms", Mock(return_value="123456"))
    with pytest.raises(PublicConnectorError, match="FNS is unavailable"):
        connector.sync()
    login_page.evaluate.assert_not_called()
    assert "bank=fns stage=fns_sms" in caplog.text
    assert "status=503" in caplog.text
    assert "123456" not in caplog.text


def test_rejected_sms_codes_stop_after_three_attempts(
    login_page: MagicMock, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    login_page.locator(_SUBMIT).is_enabled.return_value = True
    verify = login_page.expect_response.return_value.__enter__.return_value.value
    verify.status = 400
    verify.ok = False
    connector = FnsConnector(_CREDENTIALS)
    monkeypatch.setattr(connector, "ask_sms", Mock(return_value="123456"))
    with pytest.raises(PublicConnectorError, match="FNS sign-in failed") as caught:
        connector.sync()
    assert login_page.expect_response.call_count == 3
    login_page.evaluate.assert_not_called()
    assert "bank=fns stage=fns_sms" in caplog.text
    assert "123456" not in caplog.text + str(caught.value)


def test_rejected_refresh_requires_nonempty_browser_token(
    login_page: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    requests = _responses(monkeypatch, 401, 400)
    login_page.locator(_SUBMIT).is_enabled.return_value = True
    verification = login_page.expect_response.return_value.__enter__.return_value
    verification.value = Mock(status=200, ok=True)
    login_page.evaluate.return_value = {**_SESSION, "token": ""}
    connector = FnsConnector(_CREDENTIALS, _SESSION)
    monkeypatch.setattr(connector, "ask_sms", Mock(return_value="123456"))
    with pytest.raises(PublicConnectorError, match="Sign in to FNS manually") as caught:
        connector.sync()
    login_page.evaluate.assert_called_once()
    assert caught.value.checkpoint is None
    assert [request.url.path for request in requests] == ["/api/v1/receipt", "/api/v1/auth/token"]


@pytest.mark.parametrize("status", [408, 504])
def test_fns_timeout_status(status: int, monkeypatch: pytest.MonkeyPatch) -> None:
    _responses(monkeypatch, status)
    with pytest.raises(PublicConnectorError, match="FNS sync timed out"):
        FnsConnector({}, _SESSION).sync()


@pytest.mark.parametrize("stage", ["login", "fns_captcha"])
def test_fns_browser_timeout(
    login_page: MagicMock, caplog: pytest.LogCaptureFixture, stage: str
) -> None:
    action = login_page.goto if stage == "login" else login_page.locator(_CHECKBOX).screenshot
    action.side_effect = PlaywrightTimeoutError("private phone")
    with pytest.raises(PublicConnectorError, match="FNS sync timed out") as caught:
        FnsConnector(_CREDENTIALS).sync()
    assert f"bank=fns stage={stage}" in caplog.text
    assert "private" not in str(caught.value) + caplog.text


def test_fns_login_service_failure(login_page: MagicMock, caplog: pytest.LogCaptureFixture) -> None:
    login_page.goto.return_value = Mock(ok=False, status=503, body="private-body")
    with pytest.raises(PublicConnectorError, match="FNS is unavailable"):
        FnsConnector(_CREDENTIALS).sync()
    login_page.locator(_PHONE).fill.assert_not_called()
    assert "status=503" in caplog.text
    assert "private-body" not in caplog.text


def test_fns_captcha_timeout_after_answer(
    login_page: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    connector = FnsConnector(_CREDENTIALS)
    with pytest.raises(SmsRequiredError):
        connector.sync()
    login_page.locator(_CHECKBOX).screenshot.side_effect = PlaywrightTimeoutError("private phone")
    with pytest.raises(PublicConnectorError, match="FNS sync timed out"):
        connector.resume_sync("__refresh_captcha__")
    assert "bank=fns stage=fns_captcha error=" in caplog.text
    assert "private" not in caplog.text
