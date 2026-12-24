# Copyright (c) 2026
"""Run the live Playwright worker against fully intercepted, synthetic FNS pages."""

import os
from typing import TYPE_CHECKING

import httpx
import pytest

from monori.server.app.connectors.base import PublicConnectorError, SmsRequiredError
from monori.server.app.connectors.fns import FnsConnector

if TYPE_CHECKING:
    from playwright.sync_api import Browser, Page, Route

pytestmark = pytest.mark.skipif(
    os.getenv("MONORI_TEST_CHROMIUM") != "1", reason="Requires Playwright Chromium"
)

_LOGIN = """
<form><input type="tel"><label><input type="checkbox">Consent</label>
<div id="captcha-container"><iframe title="SmartCaptcha checkbox" width="180" height="70"
    src="https://captcha-api.yandex.ru/checkbox.html"></iframe></div>
<button type="submit" disabled>Send SMS</button></form>
<script>
const form = document.querySelector('form');
const phone = form.querySelector('input');
phone.oninput = () => { phone.value = '+7' + phone.value.replace(/[^0-9]/g, '').slice(0, 10); };
window.onmessage = event => {
    if (event.data === 'clicked') {
        const advanced = document.createElement('iframe');
        advanced.title = 'SmartCaptcha advanced';
        advanced.src = 'https://captcha-api.yandex.ru/advanced.html';
        document.body.appendChild(advanced);
    } else if (event.data === 'test-answer' && form.elements[0].value === '+70000000000'
            && form.elements[1].checked) form.querySelector('button').disabled = false;
};
form.onsubmit = event => {
    event.preventDefault();
    form.innerHTML = '<input type="tel" maxlength="1">'.repeat(6) +
        '<button type="submit">Confirm</button>';
    form.onsubmit = async event => {
        event.preventDefault();
        const code = [...form.querySelectorAll('input')].map(e => e.value).join('');
        const response = await fetch('/api/v1/auth/challenge/phone/verify',
            {method: 'POST', body: code});
        if (response.ok) {
            sessionStorage.setItem('auth.token', 'test-token');
            localStorage.setItem('refresh.token', 'test-refresh');
            localStorage.setItem('sourceDeviceId', 'test-device');
            localStorage.setItem('unrelated', 'discard');
        }
    };
};
</script>
"""


def _intercept(monkeypatch: pytest.MonkeyPatch, *, redirect: bool = False) -> list[str]:
    playwright = pytest.importorskip("playwright.sync_api")
    new_page = playwright.Browser.new_page
    codes: list[str] = []

    def route(handler: "Route") -> None:
        url = handler.request.url
        if url == "https://lkdr.nalog.ru/login" and redirect:
            handler.fulfill(status=302, headers={"Location": "https://example.org/login"})
        elif url.endswith("/login"):
            handler.fulfill(content_type="text/html", body=_LOGIN)
        elif url.endswith("/checkbox.html"):
            handler.fulfill(
                content_type="text/html",
                body="""
                    <button style="width:140px;height:40px"
                    onclick="parent.postMessage('clicked','*')">Click</button>
                """,
            )
        elif url.endswith("/advanced.html"):
            handler.fulfill(
                content_type="text/html",
                body="""
                    <input type="submit" role="checkbox">
                    <input onkeydown="if (event.key === 'Enter')
                    parent.postMessage(this.value,'*')">
                """,
            )
        elif url.endswith("/verify"):
            codes.append(handler.request.post_data or "")
            handler.fulfill(status=200 if codes[-1] == "123456" else 400, body="{}")
        else:
            handler.abort()

    def offline(browser: "Browser", *, user_agent: str) -> "Page":
        page: Page = new_page(browser, user_agent=user_agent)
        page.route("**/*", route)
        return page

    def send(_transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"hasMore": False, "receipts": []}, request=request)

    monkeypatch.setattr(playwright.Browser, "new_page", offline)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", send)
    return codes


def test_fns_human_click_text_and_sms_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    codes = _intercept(monkeypatch)
    connector = FnsConnector({"phone": "8 (000) 000-00-00", "consent": "yes"})
    try:
        with pytest.raises(SmsRequiredError) as first:
            connector.sync()
        challenge = first.value.challenge
        assert challenge.kind == "captcha"
        assert (challenge.image_url or "").startswith("data:image/png;base64,")
        with pytest.raises(SmsRequiredError) as retry:
            connector.resume_sync("click:9999:9999")
        assert retry.value.challenge.image_url == challenge.image_url
        with pytest.raises(SmsRequiredError) as puzzle:
            connector.resume_sync("click:20:20")
        assert puzzle.value.challenge.kind == "captcha"
        assert puzzle.value.challenge.image_url != challenge.image_url
        with pytest.raises(SmsRequiredError) as sms:
            connector.resume_sync("test-answer")
        assert sms.value.challenge.kind == "code"
        assert sms.value.challenge.code_length == 6
        with pytest.raises(SmsRequiredError):
            connector.resume_sync("000000")
        result = connector.resume_sync("123456")
        assert result.session == {
            "token": "test-token",
            "refreshToken": "test-refresh",
            "sourceDeviceId": "test-device",
        }
        assert codes == ["000000", "123456"]
        assert result.receipts == []
    finally:
        connector.close()


def test_fns_rejects_foreign_login_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    codes = _intercept(monkeypatch, redirect=True)
    connector = FnsConnector({"phone": "70000000000", "consent": "yes"})
    with pytest.raises(PublicConnectorError, match="sign-in failed"):
        connector.sync()
    assert codes == []
