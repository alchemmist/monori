# Copyright (c) 2026
"""Run the live Playwright worker against fully intercepted, synthetic FNS pages."""

import base64
import os
import struct
from typing import TYPE_CHECKING

import httpx
import pytest

from monori.server.app.connectors.base import PublicConnectorError, SmsRequiredError
from monori.server.app.connectors.fns import FnsConnector
from monori.server.app.connectors.fns_captcha import _capture_puzzle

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
const submit = form.querySelector('button');
phone.oninput = () => { phone.value = '+7' + phone.value.replace(/[^0-9]/g, '').slice(0, 10); };
window.onmessage = event => {
    if (event.data === 'clicked') {
        document.querySelector('#captcha-container iframe').remove();
        submit.remove();
        setTimeout(() => {
            const advanced = document.createElement('iframe');
            advanced.title = 'SmartCaptcha advanced';
            advanced.src = 'https://captcha-api.yandex.ru/advanced.html';
            document.body.appendChild(advanced);
        }, 1200);
    } else if (event.data === 'test-answer:2' && form.elements[0].value === '+70000000000'
            && form.elements[1].checked) {
        submit.disabled = false;
        form.appendChild(submit);
    }
};
form.onsubmit = async event => {
    event.preventDefault();
    await fetch('/api/v2/auth/challenge/phone/start', {method: 'POST'});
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


def _intercept(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    playwright = pytest.importorskip("playwright.sync_api")
    new_page = playwright.Browser.new_page
    codes: list[str] = []

    def route(handler: "Route") -> None:
        url = handler.request.url
        if url.endswith("/login"):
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
                    <img alt="Logo" width="10" height="10">
                    <img class="AdvancedCaptcha-Image" width="120" height="40">
                    <button aria-label="Another code" onclick="setTimeout(replace, 900)">↻</button>
                    <input onkeydown="if (event.key === 'Enter')
                    parent.postMessage(this.value + ':' + version,'*')">
                    <script>
                    let version = -1;
                    function replace() {
                        const image = document.querySelector('.AdvancedCaptcha-Image');
                        const next = image.cloneNode();
                        next.src = 'data:image/svg+xml,' + encodeURIComponent(
                            `<svg xmlns="http://www.w3.org/2000/svg" width="120" height="40">
                            <text y="25">Fixture ${++version}</text></svg>`);
                        image.replaceWith(next);
                        if (version === 1) {
                            const refresh = document.querySelector('button');
                            refresh.removeAttribute('aria-label');
                            refresh.className = 'AdvancedCaptcha-ReloadButton';
                        }
                    }
                    replace();
                    </script>
                """,
            )
        elif url.endswith("/phone/start"):
            handler.fulfill(status=200, body="{}")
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
        assert challenge.kind == "captcha_checkbox"
        assert (challenge.image_url or "").startswith("data:image/png;base64,")
        with pytest.raises(SmsRequiredError) as retry:
            connector.resume_sync("click:9999:9999")
        assert retry.value.challenge.image_url == challenge.image_url
        with pytest.raises(SmsRequiredError) as puzzle:
            connector.resume_sync("click:20:20")
        assert puzzle.value.challenge.kind == "captcha"
        images = [puzzle.value.challenge.image_url]
        for _ in range(2):
            with pytest.raises(SmsRequiredError) as refreshed:
                connector.resume_sync("__refresh_captcha__")
            images.append(refreshed.value.challenge.image_url)
        assert len(set(images)) == 3
        for image in images:
            assert image is not None
            png = base64.b64decode(image.removeprefix("data:image/png;base64,"))
            assert struct.unpack(">II", png[16:24]) == (120, 40)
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


@pytest.mark.parametrize("tag", ["img", "canvas"])
def test_fns_nested_text_puzzle(tag: str) -> None:
    with (
        pytest.importorskip("playwright.sync_api").sync_playwright() as runtime,
        runtime.chromium.launch() as browser,
    ):
        page = browser.new_page()
        page.set_content("<iframe></iframe>")
        frame = page.frames[1]
        frame.set_content(f"""
            <img alt="Logo" width="10" height="10">
            <div class="AdvancedCaptcha-Image"><{tag} width="120" height="40"></{tag}></div>
            <input type="text">
        """)
        advanced = page.locator("iframe")
        assert _capture_puzzle(advanced, None) == "not_loaded"
        if tag == "img":
            frame.locator("div img").evaluate(
                "img => img.src = 'data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22/%3E'"
            )
            frame.locator("div img").evaluate("img => img.decode()")
        else:
            frame.locator("canvas").evaluate("el => el.getContext('2d').fillRect(1, 1, 30, 20)")
        result = _capture_puzzle(advanced, None)
        assert isinstance(result, bytes)
        assert struct.unpack(">II", result[16:24]) == (120, 40)
        assert _capture_puzzle(advanced, result) == "unchanged"
        if tag == "canvas":
            frame.locator("input").evaluate("el => el.remove()")
            assert _capture_puzzle(advanced, None) == "not_loaded"
        frame.locator("div").evaluate("el => el.remove()")
        assert _capture_puzzle(advanced, None) == "unrecognized_media"


def test_fns_unlabelled_text_challenge_requires_unique_media_and_input() -> None:
    with (
        pytest.importorskip("playwright.sync_api").sync_playwright() as runtime,
        runtime.chromium.launch() as browser,
    ):
        page = browser.new_page()
        page.set_content("<iframe></iframe>")
        frame = page.frames[1]
        frame.set_content("""
            <img alt="Logo" width="20" height="20">
            <img width="180" height="60"
                src="data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22/%3E">
            <input type="text" hidden>
        """)
        advanced = page.locator("iframe")
        assert _capture_puzzle(advanced, None) == "unrecognized_media"
        frame.locator("input").evaluate("el => el.hidden = false")
        result = _capture_puzzle(advanced, None)
        assert isinstance(result, bytes)
        assert struct.unpack(">II", result[16:24]) == (180, 60)
        assert _capture_puzzle(advanced, result) == "unchanged"
        frame.locator("input").evaluate("el => el.after(el.cloneNode())")
        assert _capture_puzzle(advanced, None) == "unrecognized_media"
        frame.locator("input").last.evaluate("el => el.remove()")
        frame.locator("img").last.evaluate("el => el.after(el.cloneNode())")
        assert _capture_puzzle(advanced, None) == "unrecognized_media"


def test_fns_moving_phone_over_the_puzzle_is_not_a_refresh() -> None:
    with (
        pytest.importorskip("playwright.sync_api").sync_playwright() as runtime,
        runtime.chromium.launch() as browser,
    ):
        page = browser.new_page()
        page.set_content(
            """
            <iframe srcdoc="<img class='AdvancedCaptcha-Image' width='120' height='40'
                src='data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22/%3E'>"></iframe>
            <input type="tel" value="private" style="position:fixed;top:24px;left:480px">
            """
        )
        advanced = page.locator("iframe")
        original = _capture_puzzle(advanced, None)
        assert isinstance(original, bytes)
        phone = page.locator("input")
        phone.evaluate("el => el.style.left = '24px'")
        assert _capture_puzzle(advanced, original) == "unchanged"
        assert phone.is_visible()


def test_fns_rejects_foreign_login_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    codes = _intercept(monkeypatch)
    monkeypatch.setattr("monori.server.app.connectors.fns._LOGIN", "https://example.org/login")
    connector = FnsConnector({"phone": "70000000000", "consent": "yes"})
    with pytest.raises(PublicConnectorError, match="sign-in failed"):
        connector.sync()
    assert codes == []
