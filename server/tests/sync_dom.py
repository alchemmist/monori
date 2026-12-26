# Copyright (c) 2026
"""Explicit Chromium contract: run `pytest server/tests/sync_dom.py` with Playwright installed."""

import base64
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, Route, sync_playwright

from monori.server.app.connectors import yandex_pay
from monori.server.app.connectors.base import ConnectorChallenge, PublicConnectorError
from monori.server.app.connectors.periods import PullPlan
from monori.server.app.connectors.preview import Preview
from monori.server.app.connectors.tbank_playwright import (
    TBankPlaywrightConnector,
    range_pilot_capabilities,
)
from monori.server.app.connectors.yandex_pay import YandexPayConnector, history_pilot_capabilities

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def chromium() -> Iterator[Browser]:
    with sync_playwright() as engine, engine.chromium.launch() as browser:
        yield browser


@pytest.fixture
def page(chromium: Browser, monkeypatch: pytest.MonkeyPatch) -> Iterator[Page]:
    """Use a blank offline document and forbid network access, even on a failed assertion."""
    monkeypatch.setattr(YandexPayConnector, "HISTORY_URL", "about:blank")
    monkeypatch.setattr(yandex_pay, "HISTORY_POLL_MS", (0, 0))
    with chromium.new_context(offline=True, service_workers="block") as context:
        requests: list[str] = []
        context.on("request", lambda request: requests.append(request.method))
        context.route("**/*", lambda route: route.abort())
        tab = context.new_page()
        tab.set_content((FIXTURES / "yandex_pay_week_start.html").read_text())
        yield tab
        assert requests == []


@pytest.fixture
def week(monkeypatch: pytest.MonkeyPatch) -> PullPlan:
    monkeypatch.setenv("MONORI_YANDEX_HISTORY_PILOT", "1")
    caps = history_pilot_capabilities()
    assert caps is not None
    return PullPlan.resolve("last_7_days", datetime(2024, 3, 6, 12, tzinfo=UTC), caps)


def _recycle(page: Page, html: str) -> None:
    """Replace the viewport on scroll without depending on CPU or animation speed."""
    page.evaluate(
        """
        html => {
            const main = document.querySelector('main');
            const replacement = new DOMParser().parseFromString(html, 'text/html');
            window.scrollTo = () => {
                if (main.dataset.scrolled) throw new Error('Scrolled past the fixture');
                main.dataset.scrolled = 'yes';
                main.replaceChildren(...replacement.querySelector('main').children);
            };
        }
        """,
        html,
    )


@pytest.mark.parametrize("connector", [YandexPayConnector, yandex_pay.SplitConnector])
def test_recycled_day_in_chromium(
    page: Page, week: PullPlan, connector: type[YandexPayConnector]
) -> None:
    label = connector.FILTER_LABELS[0]
    page.set_content(page.content().replace("Pay card", label))
    _recycle(page, (FIXTURES / "yandex_pay_week_end.html").read_text().replace("Pay card", label))
    links = page.locator("main a")
    assert links.count() == 3
    batch = connector({}).download_period(page, week)
    assert links.count() == 3
    assert page.locator("a[href='#credit']").count() == 0
    assert [(row.date[:10], row.amount) for row in batch.rows] == [
        ("2024-03-06", 500),
        ("2024-02-29", -200),
        ("2024-02-29", -200),
    ]
    assert batch.status == "partial"
    assert batch.verified is None


@pytest.mark.parametrize("mode", ["busy", "stalled", "filter_lost"])
def test_unfinished_day_in_chromium(page: Page, week: PullPlan, mode: str) -> None:
    html = (FIXTURES / "yandex_pay_week_start.html").read_text()
    if mode == "filter_lost":
        _recycle(page, html.replace("isActive", "inactive"))
        with pytest.raises(PublicConnectorError, match=yandex_pay.FILTER_MISSING):
            YandexPayConnector({}).download_period(page, week)
        return
    if mode == "busy":
        html = (
            (FIXTURES / "yandex_pay_week_end.html")
            .read_text()
            .replace("<h3>", '<h3 aria-busy="true">')
        )
    _recycle(page, html)
    batch = YandexPayConnector({}).download_period(page, week)
    assert page.locator("main").get_attribute("data-scrolled") == "yes"
    assert [row.amount for row in batch.rows] == [500]
    assert batch.verified is None


def test_hidden_otp_is_not_a_challenge(page: Page, monkeypatch: pytest.MonkeyPatch) -> None:
    page.set_content('<input type="number" hidden><main>History</main>')
    connector = YandexPayConnector({})
    monkeypatch.setattr(connector, "ask_sms", lambda _: pytest.fail("Hidden OTP prompt"))
    assert not connector.drive_code_step(page, page)


def test_pay_length_in_embedded_form(page: Page, monkeypatch: pytest.MonkeyPatch) -> None:
    page.set_content(
        "<iframe srcdoc=\"<input type='number'>"
        "<input autocomplete='one-time-code' maxlength='4'>\"></iframe>"
    )
    frame = page.frame_locator("iframe")
    field = frame.locator("input[autocomplete]")
    field.wait_for()
    connector = YandexPayConnector({})

    def answer(challenge: ConnectorChallenge) -> str:
        assert challenge.code_length == 4
        assert not challenge.can_resend
        return "0123"

    monkeypatch.setattr(connector, "ask_sms", answer)
    assert connector.drive_code_step(page, frame)
    assert field.input_value() == "0123"


def test_replaced_otp_input_cannot_receive_parked_answer(
    page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    page.set_content("<input autocomplete='one-time-code' maxlength='6'>")
    connector = YandexPayConnector({})

    def replace(_challenge: ConnectorChallenge) -> str:
        page.locator("input").evaluate("node => node.replaceWith(node.cloneNode())")
        return "012345"

    monkeypatch.setattr(connector, "ask_sms", replace)
    assert connector.drive_code_step(page, page)
    assert page.locator("input").input_value() == ""


@pytest.mark.parametrize(
    "remaining",
    [
        "",
        "<input>",
        "<div role=alert>Check</div>",
        "<div role=dialog>Prompt</div>",
        "<dialog open>Confirm</dialog>",
        "<div role=alertdialog>Confirm</div>",
        "<div aria-busy=true>Loading</div>",
        "<iframe></iframe>",
        "<!-- silent failure -->",
        "<p class=error-hint>Invalid code? Request another.</p>",
        "<div role=alert style='width:10px;height:10px'></div>",
        "<div role=alert>Срок действия кода истёк</div>",
        "<div role=alert>Неверный код</div>",
        "<div role=alert aria-label='Invalid code'></div>",
    ],
)
def test_pay_returns_to_history_after_code_form_disappears(
    chromium: Browser, monkeypatch: pytest.MonkeyPatch, remaining: str
) -> None:
    """
    Fulfill every navigation locally, with no cookie, provider or outbound network.
    """
    connector = YandexPayConnector({})
    prompts: list[str] = []
    loads: list[str] = []

    def answer(challenge: ConnectorChallenge) -> str:
        prompts.append(challenge.kind)
        return "0123"

    def respond(route: Route) -> None:
        loads.append(route.request.url)
        if len(loads) == 1:
            route.fulfill(
                content_type="text/html",
                body="""
                <style>[role=alert][aria-label] { min-height: 1px }</style>
                <meta charset=utf-8><input autocomplete="one-time-code" maxlength="4"
                oninput="if(this.value.length===4) this.remove()">
                """
                + remaining,
            )
        else:
            card = "" if remaining.startswith("<!--") else "<button>Карта Пэй</button>"
            route.fulfill(content_type="text/html", body=f"<meta charset=utf-8><main>{card}</main>")

    monkeypatch.setattr(connector, "ask_sms", answer)
    with chromium.new_context(offline=True, service_workers="block") as context:
        context.route("**/*", respond)
        tab = context.new_page()
        monkeypatch.setattr(tab, "wait_for_timeout", lambda _: None)
        if remaining and "style=" not in remaining and "error-hint" not in remaining:
            dialog = "Yandex Pay is waiting for a dialog. Check the Pay app before retrying."
            busy = "Yandex Pay was still loading. Retry sign-in later."
            expected = {
                "<div role=alert>Срок действия кода истёк</div>": yandex_pay.PAY_EXPIRED,
                "<div role=alert>Неверный код</div>": yandex_pay.PAY_REJECTED,
                "<div role=alert aria-label='Invalid code'></div>": yandex_pay.PAY_REJECTED,
                "<input>": "Yandex Pay is waiting for an unrecognized input.",
                "<div aria-busy=true>Loading</div>": busy,
                "<iframe></iframe>": "Yandex Pay showed an unrecognized embedded sign-in form.",
                "<dialog open>Confirm</dialog>": dialog,
                "<div role=dialog>Prompt</div>": dialog,
                "<div role=alert>Check</div>": yandex_pay.PAY_ALERT,
                "<div role=alertdialog>Confirm</div>": yandex_pay.PAY_ALERT,
            }.get(remaining, yandex_pay.LOGIN_FAILED)
            with pytest.raises(PublicConnectorError) as failed:
                connector.ensure_logged_in(tab)
            assert str(failed.value) == expected
            assert loads == [connector.HISTORY_URL] * (2 if remaining.startswith("<!--") else 1)
            assert prompts == ["code"]
            return
        connector.ensure_logged_in(tab)
        assert tab.locator("main").inner_text() == "Карта Пэй"
    assert prompts == ["code"]
    assert loads == [connector.HISTORY_URL, connector.HISTORY_URL]
    assert connector.journey.last == "pay_reopen"


def test_chromium_entry_error_is_classified_without_network(
    chromium: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    connector = TBankPlaywrightConnector({})
    with chromium.new_context(offline=True, service_workers="block") as context:
        requests: list[str] = []
        context.on("request", lambda request: requests.append(request.url))
        context.route("**/*", lambda route: route.abort("namenotresolved"))
        tab = context.new_page()
        monkeypatch.setattr(connector, "URL_HOME", "https://entry.invalid/")
        with pytest.raises(PublicConnectorError, match="could not be opened"):
            connector.ensure_logged_in(tab)
        assert requests == [connector.URL_HOME]
        assert connector.journey.last == "dns_failure"


@pytest.mark.parametrize(
    ("surface", "stage"),
    [
        ("<input>", "pay_other_input"),
        ("<input type=password>", "pay_password_input"),
        ("<input inputmode=none>", "pay_keypad_input"),
        (
            (
                "<div class=LoginPage-module__pinAuthContent>"
                "<section class=authUi><input></section></div>"
            ),
            "pay_pin_panel",
        ),
        ("<div role=alert>Private</div>", "pay_alert"),
        ("<dialog open>Private</dialog>", "pay_dialog"),
        ("<div aria-busy=true>Private</div>", "pay_busy"),
        ("<iframe></iframe>", "pay_frame"),
        ("", "pay_prompt_visible"),
    ],
)
def test_pay_blocker_is_a_fixed_stage(page: Page, surface: str, stage: str) -> None:
    page.set_content(surface)
    connector = YandexPayConnector({})
    assert connector.pay_blocker(page) == stage


@pytest.mark.parametrize("label", ["Отправить код повторно", "Получить новый код", "Resend SMS"])
def test_expired_pay_resend_in_same_browser(
    chromium: Browser, monkeypatch: pytest.MonkeyPatch, label: str
) -> None:
    connector = YandexPayConnector({})
    with chromium.new_context(offline=True, service_workers="block") as context:
        context.route(
            "**/*",
            lambda route: route.fulfill(
                content_type="text/html",
                body="""
            <meta charset=utf-8>
            <input autocomplete=one-time-code maxlength=4>
            <script>
              let sent = 0;
              document.addEventListener('input', e => {
                if(e.target.value.length !== 4) return;
                if (sent === 1 && e.target.value === '0123') {
                    history.replaceState(null, '', '/my/history');
                    document.body.innerHTML = '<main>history</main>';
                } else {
                    document.body.innerHTML = '<div role=alert>Срок действия кода истёк</div>' +
                        '<button>LABEL</button>';
                    document.querySelector('button').onclick = () => {
                        sent++;
                        document.body.innerHTML = '<input autocomplete=one-time-code maxlength=4>';
                    };
                }
              });
            </script>
            """.replace("LABEL", label),
            ),
        )
        tab = context.new_page()
        monkeypatch.setattr(tab, "wait_for_timeout", lambda _: None)
        prompts: list[ConnectorChallenge] = []

        def answer(challenge: ConnectorChallenge) -> str:
            prompts.append(challenge)
            if challenge.can_resend:
                assert "expired" in challenge.prompt
                assert tab.evaluate("sent") == 0
                return yandex_pay.CODE_RESEND
            return "0123" if len(prompts) > 1 else "1234"

        monkeypatch.setattr(connector, "ask_sms", answer)
        connector.ensure_logged_in(tab)
        assert tab.evaluate("sent") == 1
        assert [prompt.can_resend for prompt in prompts] == [False, True, False]
        assert all(prompt.code_length == 4 for prompt in prompts)


@pytest.mark.parametrize(
    ("heading", "expected"),
    [
        ("Введите код доступа", "Enter your Yandex Pay PIN."),
        ("Введите ПИН-код", "Enter your Yandex Pay PIN."),
        ("Enter your PIN", "Enter your Yandex Pay PIN."),
        ("Придумайте код-пароль", "Create a Yandex Pay PIN."),
        ("Повторите код для входа", "Confirm your Yandex Pay PIN."),
        ("Введите код из SMS", None),
    ],
)
def test_pay_keypad_without_legacy_css(
    chromium: Browser, monkeypatch: pytest.MonkeyPatch, heading: str, expected: str | None
) -> None:
    connector = YandexPayConnector({})
    with chromium.new_context(offline=True, service_workers="block") as context:
        context.route(
            "**/*",
            lambda route: route.fulfill(
                content_type="text/html",
                body="""
            <meta charset=utf-8>
            <input autocomplete=one-time-code maxlength=4>
            <script>
              document.addEventListener('input', e => {
                if(e.target.value.length !== 4) return;
                if(e.target.value === '1234') {
                    document.body.innerHTML = '<h2>HEADING</h2><input inputmode=none>';
                } else if (e.target.value === '0123') {
                    history.replaceState(null, '', '/my/history');
                    document.body.innerHTML = '<main>history</main>';
                }
              });
            </script>
            """.replace("HEADING", heading),
            ),
        )
        tab = context.new_page()
        monkeypatch.setattr(tab, "wait_for_timeout", lambda _: None)
        prompts: list[str] = []

        def answer(challenge: ConnectorChallenge) -> str:
            prompts.append(challenge.kind)
            if challenge.kind == "pin":
                assert challenge.prompt == expected
                return "0123"
            return "1234"

        monkeypatch.setattr(connector, "ask_sms", answer)
        if expected is None:
            with pytest.raises(PublicConnectorError, match="could not verify the PIN"):
                connector.ensure_logged_in(tab)
            assert prompts == ["code"]
            return
        connector.ensure_logged_in(tab)
        assert prompts == ["code", "pin"]


@pytest.mark.parametrize("unmasked", [False, True])
def test_preview_masks_form_values_in_the_viewport_and_frames(
    page: Page, monkeypatch: pytest.MonkeyPatch, *, unmasked: bool
) -> None:
    monkeypatch.setenv("MONORI_LOCAL_PREVIEW_KEY", "offline-fixture")
    monkeypatch.setenv("MONORI_LOCAL_PREVIEW_UNMASKED", "1" if unmasked else "0")
    page.set_content("<input value=first><iframe srcdoc='<input value=second>'></iframe>")
    nested = page.frame_locator("iframe").locator("input")
    nested.wait_for()
    preview = Preview(RuntimeError)
    with ThreadPoolExecutor(max_workers=1) as pool:

        def capture() -> bytes:
            future = pool.submit(preview.request)
            while not future.done():
                preview.serve(page)
                page.wait_for_timeout(10)
            image = future.result()
            assert image
            assert image.startswith(b"\x89PNG")
            return image

        page.locator("input").focus()
        page.evaluate(
            "() => { document.querySelector('input').onblur = () => window.lostFocus = true; }"
        )
        before = capture()
        assert page.evaluate("document.activeElement.tagName === 'INPUT' && !window.lostFocus")
        page.locator("input").fill("changed")
        nested.fill("changed")
        nested.blur()
        assert (capture() != before) is unmasked
        page.set_content("<h1>Another screen</h1>")
        assert capture() != before


@pytest.mark.parametrize(
    ("surface", "recognized"),
    [
        ("<h2>Введите код доступа</h2><input inputmode=none>", True),
        ("<h2>Введите PIN-код для входа</h2><input inputmode=none>", True),
        ("<h2>Введите код-пароль Яндекс Пэй</h2><input inputmode=none>", True),
        ("<h2>Введите пин от Пэй</h2><input inputmode=none>", True),
        ("<h2>Enter your PIN</h2><input inputmode=none>", True),
        ("<h1>Пэй</h1><p>Введите код-пароль</p><input inputmode=none>", True),
        ("<span>Введите ПИН-код</span>" + "<div>" * 8 + "<input inputmode=none>", True),
        ("<div>Введите код доступа</div><span>Забыли код?</span><input inputmode=none>", True),
        ("<section><p>Введите <b>код-пароль</b></p><section><input inputmode=none>", True),
        ("<input inputmode=none aria-label='Enter your PIN'>", True),
        ("<form><span>Enter PIN</span></form><input inputmode=none>", False),
        ("<h1>Enter PIN</h1><span>Enter SMS code</span><input inputmode=none>", False),
        ("<p>Enter PIN</p><p>Create PIN</p><input inputmode=none>", False),
        ("<p>Enter PIN</p><input inputmode=none><input autocomplete=one-time-code>", False),
        (
            "<section><div>Придумайте код-пароль</div><div><input inputmode=none></div></section>",
            True,
        ),
        ("<form><span>Enter PIN</span><div><div><input inputmode=none></div></div></form>", True),
        ("<p>Введите код доступа</p><input inputmode=none>", True),
        ("<div><span>Enter PIN</span><p>Enter SMS code</p><input inputmode=none></div>", False),
        (
            "<div><span>Enter PIN</span><div><h2>SMS</h2><input inputmode=none></div></div>",
            False,
        ),
        ("<div><span>Enter PIN</span><form><div><input inputmode=none></div></form></div>", False),
        ("<h2>Введите код из SMS</h2><input inputmode=none>", False),
        ("<span>Enter PIN</span><h2>Enter SMS code</h2><input inputmode=none>", False),
        ("<h2>Enter PIN</h2><form><input inputmode=none></form>", False),
        ("<h2>Enter PIN</h2><input inputmode=none autocomplete=one-time-code>", False),
        ("<h2>Enter PIN</h2><input inputmode=none><input inputmode=none>", False),
    ],
)
def test_restored_pay_session_can_start_at_keypad(
    chromium: Browser, monkeypatch: pytest.MonkeyPatch, surface: str, *, recognized: bool
) -> None:
    connector = YandexPayConnector({}, session={"cookies": [{"name": "fixture"}]})
    with chromium.new_context(offline=True, service_workers="block") as context:
        context.route(
            "**/*",
            lambda route: route.fulfill(
                content_type="text/html",
                body='<meta charset="utf-8">'
                + surface
                + """
                    <script>
                      document.addEventListener('input', e => {
                        if (e.target.value === '0123') {
                          history.replaceState(null, '', '/my/history');
                          document.body.innerHTML = '<main>history</main>';
                        }
                      });
                    </script>
                    """,
            ),
        )
        tab = context.new_page()
        monkeypatch.setattr(tab, "wait_for_timeout", lambda _: None)
        prompts: list[str] = []

        def answer(challenge: ConnectorChallenge) -> str:
            prompts.append(challenge.kind)
            assert challenge.kind == "pin"
            return "0123"

        monkeypatch.setattr(connector, "ask_sms", answer)
        if not recognized:
            tab.goto("https://bank.yandex.ru/_pay/login")
            assert not connector.drive_pin_step(tab)
            assert not prompts
            return
        connector.ensure_logged_in(tab)
        assert prompts == ["pin"]
        assert tab.locator("main").inner_text() == "history"


@pytest.mark.parametrize("fallback", [True, False])
def test_pay_scrolls_the_inner_list(
    chromium: Browser, week: PullPlan, monkeypatch: pytest.MonkeyPatch, *, fallback: bool
) -> None:
    monkeypatch.setenv("MONORI_YANDEX_TRANSACTIONS_PAGE", "1")
    monkeypatch.setattr(yandex_pay, "HISTORY_POLL_MS", (50, 100, 200))
    connector = YandexPayConnector({})
    start = (FIXTURES / "yandex_pay_week_start.html").read_text()
    end = (FIXTURES / "yandex_pay_week_end.html").read_text()
    script = """
    <style>main {height:100px; overflow:auto}</style>
    <script>
    const main = document.querySelector('main');
    main.querySelector('button').onclick = event => {
        event.target.setAttribute('aria-pressed', 'true');
        history.replaceState(null, '', '?selectedSourceFilterId=%3CSOURCE%3E%3A%3AWALLET_fixture');
    };
    main.onscroll = () => {
        main.onscroll = null;
        main.innerHTML = window.nextPage;
    };
    </script>
    """
    with chromium.new_context(offline=True, service_workers="block") as context:

        def serve(route: Route) -> None:
            html = start
            if route.request.url == connector.TRANSACTIONS_URL:
                html = html.replace('class="isActive"', 'aria-pressed="false"')
                if fallback:
                    html = html.replace("<a ", "<span ")
            else:
                assert route.request.url == connector.HISTORY_URL
            route.fulfill(
                content_type="text/html; charset=utf-8",
                body=html + script,
            )

        context.route("**/*", serve)
        tab = context.new_page()
        tab.add_init_script(f"window.nextPage = {end.split('<main>')[1].split('</main>')[0]!r}")
        batch = connector.download_period(tab, week)
        assert [row.amount for row in batch.rows] == [500, -200, -200]
        assert tab.url.partition("?")[0] == (
            connector.HISTORY_URL if fallback else connector.TRANSACTIONS_URL
        )
        assert tab.evaluate("window.scrollY") == 0
        assert connector.journey.last == "feed_nested_scroll"
        if not fallback:
            assert not yandex_pay.SplitConnector.account_filter_active(tab)
            tab.locator("main").evaluate(
                "main => main.insertAdjacentHTML('beforeend', '<button disabled>Split</button>')"
            )
            assert not connector.account_filter_active(tab)


def test_pay_sms_then_create_and_confirm_pin(
    chromium: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    connector = YandexPayConnector({})
    with chromium.new_context(offline=True, service_workers="block") as context:
        context.route(
            "**/*",
            lambda route: route.fulfill(
                content_type="text/html",
                body="""
                <meta charset=utf-8>
                <input autocomplete=one-time-code maxlength=4>
                <script>
                let step = 0;
                document.addEventListener('input', ({target}) => {
                    if (target.value.length !== 4) return;
                    if (++step === 3) {
                        history.replaceState(null, '', '/my/history');
                        document.body.innerHTML = '<main>history</main>';
                        return;
                    }
                    const verb = step === 1 ? 'Придумайте' : 'Повторите';
                    document.body.innerHTML = `<section><h1>Пэй</h1>
                        <p>${verb} <strong>код-пароль</strong></p><span>Забыли код?</span>
                        ${'<div>'.repeat(6)}<input inputmode=none></section>`;
                });
                </script>
                """,
            ),
        )
        tab = context.new_page()
        monkeypatch.setattr(tab, "wait_for_timeout", lambda _: None)
        prompts: list[str] = []

        def answer(challenge: ConnectorChallenge) -> str:
            prompts.append(challenge.prompt if challenge.kind == "pin" else challenge.kind)
            return "0123"

        monkeypatch.setattr(connector, "ask_sms", answer)
        connector.ensure_logged_in(tab)
        assert prompts == ["code", "Create a Yandex Pay PIN."]
        assert tab.locator("main").inner_text() == "history"


@pytest.mark.parametrize("layout", ["direct", "dropdown", "lost_range"])
def test_tbank_csv_controls(
    chromium: Browser, monkeypatch: pytest.MonkeyPatch, layout: str
) -> None:
    monkeypatch.setenv("MONORI_TBANK_RANGE_PILOT", "1")
    caps = range_pilot_capabilities()
    assert caps is not None
    plan = PullPlan.resolve("last_7_days", datetime(2024, 3, 2, tzinfo=UTC), caps)
    connector = TBankPlaywrightConnector({}, account_ref="fixture")
    monkeypatch.setattr(connector, "LOGIN_TIMEOUT_MS", 2000)
    surface = """
      <div data-qa-type="desktop-pumba-export-operations">
        <div data-qa-type="molecule-export-buttons-operations-button">Download</div>
        <button data-qa-type="molecule-export-buttons-operations-menuItem
          molecule-export-buttons-operations-menuItem-xlsx">Excel</button>
        <button data-qa-type="molecule-export-buttons-operations-menuItem
          molecule-export-buttons-operations-menuItem-csv" onclick="save()">CSV</button>
      </div>
    """
    if layout == "dropdown":
        surface = """
        <button data-qa-type="molecule-export-dropdown-operations-button"
          onclick="document.querySelector('#csv').hidden=false">Export</button>
        <button hidden id="csv" data-qa-type="molecule-export-dropdown-operations-menuItem-csv"
          onclick="save()">CSV</button>
        """
    else:
        query = "location.search" if layout == "direct" else "'?account=fixture'"
        surface += (
            f"<script>history.replaceState(null,'','/mybank/operations/feed/'+{query})</script>"
        )
    surface += """
        <script>function save() {
          const link = document.createElement('a');
          link.href = '/fixture.csv'; link.download = 'fixture.csv'; link.click();
        }</script>
    """
    with chromium.new_context(offline=True, service_workers="block") as context:
        data = base64.b64encode((FIXTURES / "tbank_period.csv").read_bytes()).decode()
        html = surface.replace("/fixture.csv", f"data:text/csv;base64,{data}")
        context.route("**/*", lambda route: route.fulfill(content_type="text/html", body=html))
        tab = context.new_page()
        downloads = []
        tab.on("download", downloads.append)
        if layout == "lost_range":
            with pytest.raises(PublicConnectorError, match="did not retain"):
                connector.download_period(tab, plan)
            assert not downloads
        else:
            batch = connector.download_period(tab, plan)
            assert batch.rows
            assert batch.status == "partial"
            assert len(downloads) == 1


def test_slow_pay_pin_transition_never_replays_answer(
    chromium: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    connector = YandexPayConnector({}, session={"cookies": [{"name": "fixture"}]})
    with chromium.new_context(offline=True, service_workers="block") as context:
        context.route(
            "**/*",
            lambda route: route.fulfill(
                content_type="text/html",
                body="<h2>Enter PIN</h2><input inputmode=none>",
            ),
        )
        tab = context.new_page()
        tab.goto("https://bank.yandex.ru/_pay/login")
        elapsed = 0
        prompts: list[str] = []

        def answer(challenge: ConnectorChallenge) -> str:
            prompts.append(challenge.kind)
            return "0123"

        def advance(delay: int) -> None:
            nonlocal elapsed
            elapsed += delay
            if elapsed >= 6500:
                assert tab.locator("input").input_value() == "0123"
                tab.set_content("<main>history</main>")

        monkeypatch.setattr(connector, "ask_sms", answer)
        monkeypatch.setattr(tab, "wait_for_timeout", advance)
        assert connector.drive_pin_step(tab)
        assert prompts == ["pin"]
        assert tab.locator("main").count() == 1


def _pin_fixture(case: str) -> str:
    caption = "Create PIN" if case == "create" else "Enter PIN"
    form = f"<h2>{caption}</h2><input inputmode=none>"
    if case == "dialog":
        form = f"<div role=dialog>{form}</div>"
    if case == "other_dialog":
        form += "<dialog open>Other confirmation</dialog>"
    if case == "blocked":
        form += "<div role=alert>Rejected</div>"
    return form


@pytest.mark.parametrize(
    "case",
    [
        "ready",
        "blocked",
        "login",
        "missing",
        "create",
        "redirect",
        "offline",
        "dialog",
        "other_dialog",
    ],
)
def test_stalled_pin_checks_history_once_without_another_login(
    chromium: Browser, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    connector = YandexPayConnector({}, session={"cookies": [{"name": "fixture"}]})
    prompts: list[str] = []
    requests: list[str] = []
    form = _pin_fixture(case)

    def answer(challenge: ConnectorChallenge) -> str:
        prompts.append(challenge.kind)
        return "0123"

    def bank(route: Route) -> None:
        requests.append(route.request.url)
        body = form
        if len(requests) > 1:
            if case == "offline":
                route.abort()
                return
            body = "<main><button>Pay card</button></main>"
            if case == "login":
                body += form
            if case == "missing":
                body = "<main>Not signed in</main>"
            if case == "redirect":
                body += "<script>history.replaceState(null, '', '/_pay/login')</script>"
        route.fulfill(content_type="text/html", body=body)

    with chromium.new_context(offline=True, service_workers="block") as context:
        context.route("**/*", bank)
        tab = context.new_page()
        monkeypatch.setattr(connector, "ask_sms", answer)
        monkeypatch.setattr(tab, "wait_for_timeout", lambda _: None)
        if case in ("ready", "dialog"):
            connector.ensure_logged_in(tab)
        else:
            with pytest.raises(PublicConnectorError, match="did not resend"):
                connector.ensure_logged_in(tab)
        assert prompts == ["pin"]
        assert requests == [connector.HISTORY_URL] * (
            1 if case in ("create", "blocked", "other_dialog") else 2
        )


@pytest.mark.parametrize("case", ["repeat", "reset", "filled", "alert", "changed", "stuck"])
def test_pay_reuses_create_pin_field(
    chromium: Browser, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    connector = YandexPayConnector({}, session={"cookies": [{"name": "fixture"}]})
    with chromium.new_context(offline=True, service_workers="block") as context:
        context.route(
            "**/*",
            lambda route: route.fulfill(
                content_type="text/html",
                body="""
            <meta charset=utf-8><h2>Придумайте код доступа</h2><p></p><input inputmode=none>
            <script>
              window.submissions = 0;
              document.querySelector('input').oninput = ({target}) => {
                if (target.value.length !== 4) return;
                window.submissions++;
                if ('CASE' === 'filled') return;
                target.value = '';
                if (window.submissions === 2 && 'CASE' !== 'stuck') {
                    document.body.innerHTML = '<main>history</main>';
                } else if ('CASE' === 'repeat') {
                    document.querySelector('p').textContent = 'Введите код ещё раз';
                } else if ('CASE' === 'alert') {
                    document.querySelector('p').outerHTML = '<p role=alert>Rejected</p>';
                }
              };
            </script>
            """.replace("CASE", case),
            ),
        )
        tab = context.new_page()
        monkeypatch.setattr(tab, "wait_for_timeout", lambda _: None)
        prompts: list[str] = []

        def answer(challenge: ConnectorChallenge) -> str:
            prompts.append(challenge.prompt)
            if len(prompts) == 2 and case == "changed":
                tab.locator("input").evaluate("el => el.outerHTML = el.outerHTML")
            return "0123"

        monkeypatch.setattr(connector, "ask_sms", answer)
        if case in ("repeat", "reset"):
            connector.ensure_logged_in(tab)
            assert tab.locator("main").count() == 1
        else:
            with pytest.raises(PublicConnectorError):
                connector.ensure_logged_in(tab)
        assert len(prompts) == (1 if case in ("filled", "alert", "repeat") else 2)
        if len(prompts) == 2:
            assert "Confirm" in prompts[1]
        assert tab.evaluate("window.submissions") == (
            2 if case in ("repeat", "reset", "stuck") else 1
        )


@pytest.mark.parametrize("label", ["Split", "Сплит"])
def test_split_history_menu(page: Page, label: str) -> None:
    page.set_content(f"""
    <main>
        <nav><button>{label}</button></nav>
        <button hidden>{label}</button>
        <button aria-disabled="true">{label}</button>
        <a href="#decoy">{label}</a>
        <button id="sources" hidden onclick="this.nextElementSibling.hidden=false">
            All cards and accounts
        </button>
        <button hidden onclick="this.setAttribute('aria-pressed','true')">{label}</button>
        <script>setTimeout(() => document.querySelector('#sources').hidden = false, 150)</script>
        <button>Pay card</button>
    </main>
    """)
    split = yandex_pay.SplitConnector
    assert not split.account_filter_active(page)
    split.select_account_filter(page)
    assert split.account_filter_active(page)
    assert not YandexPayConnector.account_filter_active(page)
    page.get_by_text("Pay card").evaluate("button => button.disabled = true")
    assert not split.account_filter_active(page)
    assert not YandexPayConnector.account_filter_active(page)


@pytest.mark.parametrize("label", ["Pay card", "Карта Пэй"])
def test_pay_prefers_card_over_navigation(page: Page, label: str) -> None:
    page.set_content(f"""
    <main>
        <nav><button disabled>Pay</button></nav>
        <div role="menu"><button disabled>Split</button></div>
        <button onclick="this.nextElementSibling.hidden=false">All cards and accounts</button>
        <button hidden onclick="this.setAttribute('aria-pressed','true')">{label}</button>
    </main>
    """)
    assert not YandexPayConnector.account_filter_active(page)
    assert not yandex_pay.SplitConnector.account_filter_active(page)
    YandexPayConnector.select_account_filter(page)
    assert YandexPayConnector.account_filter_active(page)
