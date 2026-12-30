# Copyright (c) 2026

import re
from datetime import UTC, date, datetime, timedelta, tzinfo
from pathlib import Path
from typing import TYPE_CHECKING, override
from unittest.mock import Mock, call, patch

import pytest

import monori.server.app.connectors.yandex_feed as feed_module
import monori.server.app.connectors.yandex_pay as yandex_pay_module
from monori.common import JsonValue
from monori.server.app.connectors.base import (
    CAPTCHA_REFRESH,
    ConnectorChallenge,
    ConnectorError,
    PublicConnectorError,
    SyncRow,
)
from monori.server.app.connectors.periods import PullPlan, SyncPeriod
from monori.server.app.connectors.playwright import PlaywrightConnector
from monori.server.app.connectors.tbank_playwright import (
    PlaywrightTimeoutError,
    TBankPlaywrightConnector,
)
from monori.server.app.connectors.yandex_cards import (
    _CARD_POLL_ATTEMPTS,
    _detail_card,
    _wait_for_card,
)
from monori.server.app.connectors.yandex_pay import (
    AUTH_REJECTED,
    CODE_RESEND,
    YandexPayConnector,
    _Feed,
    history_pilot_capabilities,
    history_years,
    parse_amount,
    parse_date,
    parse_history_html,
    parse_payment_item,
)
from monori.server.app.connectors.yandex_pin import PIN_CREATE

if TYPE_CHECKING:
    from collections.abc import Callable


class Locator:
    def __init__(self, *, present: bool = False, frame: "Frame | None" = None) -> None:
        self.present = present
        self.frame = frame
        self.filled: str | None = None
        self.clicked = False
        self.logins: list[str] = []
        self.on_click: Callable[[], None] | None = None

    @property
    def first(self) -> "Locator":
        return self

    def and_(self, _other: "Locator") -> "Locator":
        return self

    def element_handle(self, *, timeout: int) -> "Locator":
        assert timeout == 5000
        return self

    def is_visible(self) -> bool:
        return self.present

    def dispose(self) -> None:
        self.present = False

    def get_attribute(self, name: str) -> None:
        assert name == "maxlength"

    def nth(self, _index: int) -> "Locator":
        return self

    def all_inner_texts(self) -> list[str]:
        return self.logins

    def filter(self, *, has_text: re.Pattern[str]) -> "Locator":
        self.logins = [login for login in self.logins if has_text.search(login)]
        self.present = bool(self.logins)
        return self

    def count(self) -> int:
        return len(self.logins) or int(self.present)

    def click(self, *, timeout: int | None = None) -> None:
        assert timeout is not None
        if not self.present:
            msg = "not visible"
            raise PlaywrightTimeoutError(msg)
        self.clicked = True
        if self.on_click is not None:
            self.on_click()

    def fill(self, value: str, *, timeout: int | None = None) -> None:
        assert timeout is not None
        self.filled = value

    @property
    def content_frame(self) -> "Frame":
        assert self.frame is not None
        return self.frame


class Frame:
    def __init__(self, mode: str) -> None:
        self.mode = mode

    def locator(self, selector: str) -> Locator:
        return Locator(
            present=(
                (self.mode == "phone" and "tel" in selector)
                or (
                    self.mode == "password"
                    and "password" in selector
                    and "aria-invalid" not in selector
                )
                or (
                    self.mode == "password_error"
                    and "current-password" in selector
                    and "aria-invalid" in selector
                )
                or (self.mode == "code" and "inputmode" in selector)
            )
        )


class Page:
    def __init__(
        self,
        mode: str = "logged",
        *,
        payload: list[dict[str, JsonValue]] | None = None,
        filter_active: bool = True,
    ) -> None:
        self.mode = mode
        self.payload = (
            [{"titles": ["Merchant"], "amount": "-100 ₽", "date": "August 23"}]
            if payload is None
            else payload
        )
        self.filter_active = filter_active
        self.goto_calls = 0
        self.url = (
            "https://bank.yandex.ru/my/history"
            if mode == "logged"
            else (
                "https://passport.yandex.ru/pwl-yandex/auth/code"
                if mode == "code"
                else "https://bank.yandex.ru/_pay/login"
            )
        )
        self.keyboard = type(
            "Keyboard", (), {"press": lambda *_args: None, "type": lambda *_args: None}
        )()
        self.counts = [1, 1]

    def goto(self, url: str, *, wait_until: str | None = None) -> None:
        del wait_until
        self.goto_calls += 1
        self.url = (
            "https://bank.yandex.ru/_pay/login"
            if self.mode == "retry" and self.goto_calls == 1
            else url
        )

    def wait_for_timeout(self, _timeout: int) -> None:
        return

    def query_selector(self, selector: str) -> str | None:
        return "main" if selector == "main" and self.mode == "logged" else None

    def locator(self, selector: str) -> Locator:
        if (
            selector == "button.AccountSuggestList-select-button .UserLogin-loginElement"
            and self.mode == "suggest"
        ):
            locator = Locator()
            locator.logins = ["person@example.com"]

            def select_account() -> None:
                self.mode = "logged"
                self.url = YandexPayConnector.HISTORY_URL

            locator.on_click = select_account
            return locator
        if selector == "iframe":
            return Locator(
                present=self.mode
                in {
                    "phone",
                    "password",
                    "password_error",
                    "code",
                    "chooser",
                    "ypay_code_with_iframe",
                },
                frame=Frame(self.mode),
            )
        if selector == "main a[aria-haspopup='true']":
            return Locator(present=True)
        if selector == "button":
            return Locator(present=self.mode in {"suggest", "code"})
        present = (
            (selector == "input[placeholder='Enter the characters']" and self.mode == "captcha")
            or (
                "type='tel'" in selector
                and self.mode in {"ypay_code", "ypay_code_with_iframe"}
                and ":not" not in selector
            )
            or ("one-time-code" in selector and self.mode in {"ypay_code", "ypay_code_with_iframe"})
        )
        return Locator(present=present)

    def get_by_text(self, text: str, *, exact: bool = False) -> Locator:
        locator = Locator(
            present=(
                (self.mode == "chooser" and exact and text == "Get code via push")
                or (
                    self.mode == "chooser_ru"
                    and exact
                    and text == "Получить код по \u0421\u041c\u0421"
                )
                or (self.mode == "captcha" and exact and text == "Submit")
                or (self.mode == "captcha" and exact and text == "Another code")
                or (self.mode == "filter" and exact and text == "Pay card")
            )
        )
        if self.mode == "filter":
            locator.on_click = lambda: setattr(self, "filter_active", True)
        return locator

    def evaluate(self, expression: str, arg: str | None = None) -> JsonValue:
        if "some(button" in expression:
            assert arg is not None
            return self.filter_active
        if "window.scrollTo" in expression:
            return None
        if "Captcha-img" in expression:
            return "https://ext.captcha.yandex.net/image?key=test"
        return self.payload

    def content(self) -> str:
        parts = ["<main>"]
        for item in self.payload:
            parts.append(f"<h3>{item.get('date', '')}</h3><a aria-haspopup='true'>")
            parts.extend(f"<p>{title}</p>" for title in item.get("titles", []))
            parts.append(f"<p>{item.get('amount', '')}</p></a>")
        parts.append("</main>")
        return "".join(parts)


def test_parse_amount() -> None:
    assert parse_amount("\N{MINUS SIGN}1 234,50 ₽") == -123450
    assert parse_amount("+99,9 ₽") == 9990
    assert parse_amount("1 ₽") == 100
    assert parse_amount("1,2 ₽") == 120
    assert parse_amount("-0,5 ₽") == -50
    assert parse_amount("\N{MINUS SIGN}1\u00a0234,50 ₽") == -123450
    with pytest.raises(ConnectorError, match="amount is missing"):
        parse_amount("not an amount")
    assert parse_amount("90 071 992 547 409,91 ₽") == 2**53 - 1
    for invalid in (
        "90 071 992 547 409,92 ₽",
        "2,675 ₽",
        "1.23.45 ₽",
        "Card 1: 20 ₽",
        "20 ₽ bonus",
    ):
        with pytest.raises(ConnectorError, match="amount is missing"):
            parse_amount(invalid)


def test_parse_amount_keeps_amounts_without_the_currency_sign() -> None:
    assert parse_amount("\N{MINUS SIGN}1 234,50") == -123450
    assert parse_amount("+99,9") == 9990
    assert parse_amount("0,05") == 5


def test_browser_connectors_share_only_the_neutral_lifecycle() -> None:
    assert issubclass(YandexPayConnector, PlaywrightConnector)
    assert issubclass(TBankPlaywrightConnector, PlaywrightConnector)
    assert not issubclass(YandexPayConnector, TBankPlaywrightConnector)


class ConnectorWithCode(YandexPayConnector):
    def ask_sms(self, _challenge: ConnectorChallenge | None = None) -> str:
        return "123456"


class ConnectorWithAnswer(YandexPayConnector):
    def __init__(self, answer: str) -> None:
        super().__init__({"phone": "+70000000000", "password": "pw"})
        self.answer = answer
        self.messages: list[ConnectorChallenge] = []

    def ask_sms(self, challenge: ConnectorChallenge | None = None) -> str:
        assert challenge is not None
        self.messages.append(challenge)
        return self.answer


def test_parse_date() -> None:
    assert parse_date("25 августа 2026", year=2020) == "2026-08-25T00:00:00"
    assert parse_date("авг. •• 2026", year=2020) == "2026-08-01T00:00:00"
    assert parse_date("August 23", year=2026) == "2026-08-23T00:00:00"
    now = datetime.now(UTC).date()
    assert parse_date("today", year=2026) == f"{now.isoformat()}T00:00:00"
    assert parse_date("yesterday", year=2026) == f"{(now - timedelta(days=1)).isoformat()}T00:00:00"
    assert parse_date("сегодня", year=2026).startswith(f"{now.year}-")
    assert parse_date("вчера", year=2026) == f"{(now - timedelta(days=1)).isoformat()}T00:00:00"
    with pytest.raises(ConnectorError, match="date is missing"):
        parse_date("not a date", year=2026)


def test_history_years_handles_new_year_without_explicit_year() -> None:
    reference = date(2026, 9, 1)
    reference_year = reference.year
    assert history_years(
        ["January 2", "December 31"], year=reference_year, reference_date=reference
    ) == [
        reference_year,
        reference_year - 1,
    ]
    assert history_years(["25 августа 2025"], year=reference_year) == [2025]
    assert history_years(
        ["2 января", "31 декабря"], year=reference_year, reference_date=reference
    ) == [
        reference_year,
        reference_year - 1,
    ]
    assert history_years(["today", "yesterday"], year=reference_year, reference_date=reference) == [
        reference_year,
        reference_year,
    ]
    assert history_years(["August 23, 2026", "December 31, 2025"], year=2020) == [2026, 2025]
    assert history_years(
        ["today", "yesterday", "August 23"], year=2026, reference_date=reference
    ) == [2026, 2026, 2026]


def test_history_years_uses_relative_year_across_new_year() -> None:
    assert history_years(
        ["Yesterday", "December 30"],
        year=2026,
        reference_date=date(2026, 1, 1),
    ) == [2025, 2025]


@pytest.mark.parametrize(
    ("heading", "expected"),
    [("сегодня", 2026), ("today", 2026), ("вчера", 2025), ("yesterday", 2025)],
)
def test_history_years_anchors_each_relative_heading(heading: str, expected: int) -> None:
    assert history_years([heading], year=1999, reference_date=date(2026, 1, 1)) == [expected]


def test_history_years_tracks_relative_and_unknown_boundaries() -> None:
    assert history_years(
        ["вчера", "yesterday"],
        year=1999,
        reference_date=date(2026, 1, 2),
    ) == [2026, 2026]
    assert history_years(
        ["today", "December 31"],
        year=1999,
        reference_date=date(2026, 1, 2),
    ) == [2026, 2025]
    assert history_years(["unknown", "January 1"], year=2026) == [2026, 2026]
    assert history_years(["January 1", "January 1"], year=2026) == [2026, 2026]


def test_relative_dates_use_utc(monkeypatch: pytest.MonkeyPatch) -> None:
    class Clock:
        @staticmethod
        def now(timezone: tzinfo | None) -> datetime:
            assert timezone is UTC
            return datetime(2026, 1, 2, tzinfo=UTC)

    monkeypatch.setattr(feed_module, "datetime", Clock)
    assert parse_date("today", year=1999) == "2026-01-02T00:00:00"
    assert history_years(["today"], year=1999) == [2026]


def test_connector_auth_steps_and_history() -> None:
    connector = ConnectorWithCode(
        {"phone": "+70000000000", "password": "pw", "yandex_account": "person@example.com"}
    )
    connector.ensure_logged_in(Page())
    assert connector.choose_code_method(Page("chooser"))
    assert connector.choose_code_method(Page("chooser_ru"))
    assert YandexPayConnector.CODE_METHOD_LABELS.index("Let's do SMS instead") < (
        YandexPayConnector.CODE_METHOD_LABELS.index("Get code via push")
    )
    suggest = Page("suggest")
    suggest.url = "https://passport.yandex.ru/pwl-yandex/auth/suggest"
    assert connector.choose_suggested_account(suggest)
    assert connector.journey.last == "account_picker"
    assert suggest.mode == "logged"
    assert {param.name for param in connector.connection_params} == {
        "phone",
        "yandex_account",
        "password",
    }
    with pytest.raises(PublicConnectorError, match="requested account"):
        connector.choose_suggested_account(Page())
    assert connector.drive_auth_step(Page("phone"))
    assert connector.journey.last == "phone"
    assert connector.drive_auth_step(Page("password"))
    assert connector.journey.last == "password"
    assert connector.drive_auth_step(Page("code"))
    pay_code = ConnectorWithAnswer("1234")
    assert pay_code.drive_auth_step(Page("ypay_code"))
    assert pay_code.messages == [
        ConnectorChallenge(
            kind="code",
            prompt="Enter the 4-digit code sent by Yandex Pay.",
            code_length=4,
        )
    ]
    pay_code_with_iframe = ConnectorWithAnswer("1234")
    assert pay_code_with_iframe.drive_auth_step(Page("ypay_code_with_iframe"))
    assert pay_code_with_iframe.messages == pay_code.messages
    assert connector.drive_auth_step(Page("captcha"))
    rows = connector.download_and_parse(Page(), None)
    assert len(rows) == 1
    assert not connector.choose_code_method(Page())
    with pytest.raises(ConnectorError, match="phone is missing"):
        YandexPayConnector({}).drive_auth_step(Page("phone"))
    with pytest.raises(ConnectorError, match="credential is missing"):
        YandexPayConnector({}).drive_auth_step(Page("password"))
    with pytest.raises(PublicConnectorError, match=AUTH_REJECTED):
        connector.drive_auth_step(Page("password_error"))
    with pytest.raises(ConnectorError, match="login did not reach"):
        connector.ensure_logged_in(Page("retry"))
    with pytest.raises(PublicConnectorError, match="login did not reach"):
        connector.ensure_logged_in(Page("chooser"))


def test_connector_handles_suggest_and_captcha_refresh() -> None:
    class SuggestPage(Page):
        def __init__(self) -> None:
            super().__init__("suggest")
            self.url = "https://passport.yandex.ru/pwl-yandex/auth/suggest"

        def goto(self, url: str, *, wait_until: str | None = None) -> None:
            del wait_until
            self.url = (
                url
                if self.mode == "logged"
                else "https://passport.yandex.ru/pwl-yandex/auth/suggest"
            )

    ConnectorWithCode(
        {"phone": "+70000000000", "password": "pw", "yandex_account": "person@example.com"}
    ).ensure_logged_in(SuggestPage())

    assert ConnectorWithAnswer(CAPTCHA_REFRESH).drive_auth_step(Page("captcha"))

    class InvalidCaptchaPage(Page):
        def evaluate(self, expression: str, arg: str | None = None) -> JsonValue:
            if "Captcha-img" in expression:
                return "https://example.com/not-yandex"
            return super().evaluate(expression, arg)

    captcha = ConnectorWithAnswer("answer")
    assert captcha.drive_auth_step(InvalidCaptchaPage("captcha"))
    assert captcha.messages == [
        ConnectorChallenge(kind="captcha", prompt="Enter the characters exactly as shown.")
    ]


def test_resend_clicks_the_control_inside_the_code_frame() -> None:
    class ResendFrame(Frame):
        def get_by_role(self, role: str, *, name: re.Pattern[str]) -> Locator:
            assert role == "button"
            assert name.pattern == r"resend|send.*again|отправить.*(?:ещ[её]|повторно|снова)"
            assert name.search("Send code again")
            assert name.search("Отправить код повторно")
            return resend

    class ResendPage(Page):
        def locator(self, selector: str) -> Locator:
            if selector == "iframe":
                return Locator(present=True, frame=ResendFrame("code"))
            return super().locator(selector)

    resend = Locator(present=True)
    page = ResendPage("code")
    page.wait_for_timeout = Mock()
    resend.click = Mock()
    assert ConnectorWithAnswer(CODE_RESEND).drive_auth_step(page)
    resend.click.assert_called_once_with(timeout=70000)
    page.wait_for_timeout.assert_called_once_with(1000)


def test_connector_waits_for_auth_dom_transition() -> None:
    class TransitionPage(Page):
        def __init__(self) -> None:
            super().__init__("phone")
            self.pending = False
            self.keyboard = type(
                "Keyboard",
                (),
                {
                    "press": lambda _keyboard, _key: setattr(self, "pending", True),
                    "type": lambda *_args: None,
                },
            )()

        def wait_for_timeout(self, _timeout: int) -> None:
            if self.pending:
                self.mode = "logged"
                self.url = YandexPayConnector.HISTORY_URL

    ConnectorWithCode({"phone": "+70000000000"}).ensure_logged_in(TransitionPage())


def test_connector_waits_for_delayed_yandex_pay_code() -> None:
    class DelayedPayCodePage(Page):
        def __init__(self) -> None:
            super().__init__("empty")
            self.url = "https://bank.yandex.ru/_pay/login"
            self.waits = 0
            self.code_typed = False
            self.keyboard = type(
                "Keyboard",
                (),
                {
                    "press": lambda *_args: None,
                    "type": lambda _keyboard, _value: setattr(self, "code_typed", True),
                },
            )()

        def goto(self, _url: str, *, wait_until: str | None = None) -> None:
            del wait_until
            if self.code_typed:
                self.mode = "logged"
                self.url = YandexPayConnector.HISTORY_URL
            else:
                self.url = "https://bank.yandex.ru/_pay/login"

        def wait_for_timeout(self, _timeout: int) -> None:
            self.waits += 1
            if self.code_typed:
                self.mode = "logged"
                self.url = YandexPayConnector.HISTORY_URL
            elif self.waits >= 2:
                self.mode = "ypay_code"

    connector = ConnectorWithAnswer("1234")
    connector.ensure_logged_in(DelayedPayCodePage())
    assert connector.messages == [
        ConnectorChallenge(
            kind="code",
            prompt="Enter the 4-digit code sent by Yandex Pay.",
            code_length=4,
        )
    ]


def test_yandex_pay_connector_preserves_browser_profile(tmp_path: Path) -> None:
    source = tmp_path / "source"
    cookies = source / "Default" / "Cookies"
    cookies.parent.mkdir(parents=True)
    cookies.write_text("authenticated")
    archived = YandexPayConnector({}).archive_profile(str(source))

    restored = tmp_path / "restored"
    restored.mkdir()
    YandexPayConnector({}, session={"profile": archived}).restore_profile(str(restored))

    assert (restored / "Default" / "Cookies").read_text() == "authenticated"


def test_connector_filter_requires_active_selection() -> None:
    page = Page()
    assert YandexPayConnector.account_filter_active(page)
    YandexPayConnector.select_account_filter(Page("filter", filter_active=False))
    with pytest.raises(PublicConnectorError, match="filter is unavailable"):
        YandexPayConnector.select_account_filter(Page("empty", filter_active=False))


def test_connector_rejects_empty_or_incomplete_history() -> None:
    connector = YandexPayConnector({})
    with pytest.raises(PublicConnectorError, match="history format changed"):
        connector.download_and_parse(
            Page(payload=[{"titles": ["Merchant"], "amount": "", "date": ""}]), None
        )
    with pytest.raises(PublicConnectorError, match="no transactions"):
        connector.download_and_parse(Page(payload=[]), None)


def test_parse_payment_item() -> None:
    row = parse_payment_item(
        ["Merchant", "\N{MINUS SIGN}1 234,50 ₽"], ["25 августа 2026"], year=2026
    )
    assert row.date == "2026-08-25T00:00:00"
    assert row.amount == -123450
    assert row.description == "Merchant"
    assert row.bank_category == ""
    assert row.mcc == ""
    assert row.card == ""


def test_parse_redacted_history_fixture() -> None:
    fixture = Path(__file__).parents[1] / "fixtures" / "yandex_pay_history.html"
    assert parse_history_html(fixture.read_text()) == [
        {
            "titles": ["Redacted merchant"],
            "amount": "\N{MINUS SIGN}1 234,50 ₽",
            "date": "August 25, 2026",
        }
    ]


def test_parse_payment_item_rejects_missing_fields() -> None:
    with pytest.raises(ConnectorError, match="unexpected structure"):
        parse_payment_item(["Merchant"], ["25 августа 2026"], year=2026)


def test_first_yearless_payment_cannot_be_in_the_future() -> None:
    assert history_years(["December 31"], year=2026, reference_date=date(2026, 1, 2)) == [2025]


@pytest.mark.parametrize("merchant", ["Store 24", "Airport 3,5", "Taxi +100"])
@pytest.mark.parametrize(
    ("amount", "expected"), [("\N{MINUS SIGN} 1 234,50 ₽", -123450), ("+100 ₽", 10000)]
)
def test_merchant_digits_are_not_an_amount(merchant: str, amount: str, expected: int) -> None:
    page = Page(payload=[{"titles": [merchant], "amount": amount, "date": "August 23, 2025"}])
    (row,) = YandexPayConnector({}).download_and_parse(page, None)
    assert row.description == merchant
    assert row.amount == expected


@pytest.mark.parametrize("heading", ["February 31", "unknown"])
def test_unparseable_history_date_is_a_safe_public_error(heading: str) -> None:
    page = Page(payload=[{"titles": ["Merchant"], "amount": "-100 ₽", "date": heading}])
    with pytest.raises(PublicConnectorError, match="history format changed"):
        YandexPayConnector({}).download_and_parse(page, None)


@pytest.mark.parametrize(
    "account", ["Person", "person@ya.ru", "PERSON@yandex.ru", "PERSON@YANDEX.COM"]
)
def test_suggest_matches_only_a_unique_yandex_login(account: str) -> None:
    class AccountPage(Page):
        def locator(self, selector: str) -> Locator:
            locator = super().locator(selector)
            locator.logins = logins
            return locator

    connector = ConnectorWithCode({"yandex_account": account})
    logins = ["person2", "another", " person "]
    page = AccountPage("suggest")
    assert connector.choose_suggested_account(page)
    assert page.mode == "logged"
    logins = ["person", "person@yandex.ru"]
    with pytest.raises(PublicConnectorError, match="requested account"):
        connector.choose_suggested_account(AccountPage("suggest"))


def test_select_suggested_account_in_monori() -> None:
    selected: list[int] = []

    class Cards(Locator):
        def all_inner_texts(self) -> list[str]:
            return ["first\nFirst", "Second", ""]

        def nth(self, index: int) -> Locator:
            card = Locator(present=True)
            card.on_click = lambda: selected.append(index)
            return card

    class Suggestions(Page):
        def locator(self, selector: str) -> Locator:
            if selector == "button.AccountSuggestList-select-button":
                return Cards()
            return super().locator(selector)

    page = Suggestions("suggest")
    connector = ConnectorWithAnswer("2")
    assert connector.choose_suggested_account(page)
    assert connector.messages == [
        ConnectorChallenge(
            kind="account",
            prompt="Select your Yandex account.",
            accounts=["first First", "Second", "Account 3"],
        )
    ]
    assert selected == [1]
    for answer in ("0", "4", "-1", "first"):
        with pytest.raises(PublicConnectorError, match="requested account"):
            ConnectorWithAnswer(answer).choose_suggested_account(page)
    assert selected == [1]


def test_pin_uses_bank_keypad_and_preserves_leading_zero() -> None:
    clicks: list[str] = []

    class Keypad(Locator):
        def all_inner_texts(self) -> list[str]:
            return ["1", "2 ABC", *"34567890", "Delete"]

        def nth(self, index: int) -> Locator:
            digit = self.all_inner_texts()[index].split()[0]
            key = Locator(present=True)
            key.on_click = lambda: clicks.append(digit)
            return key

    class PinPage(Page):
        def locator(self, selector: str) -> Locator:
            assert selector.startswith(YandexPayConnector.PIN_PANEL)
            if selector.endswith("button:visible"):
                return Keypad()
            locator = Locator(present=True)
            locator.logins = ["Enter your PIN"]
            return locator

    page = PinPage("pin")
    connector = ConnectorWithAnswer("0212")
    assert connector.drive_pin_step(page)
    assert connector.journey.last == "pin"
    assert connector.messages == [
        ConnectorChallenge(kind="pin", prompt="Enter your PIN", code_length=4)
    ]
    assert clicks == list("0212")
    with pytest.raises(PublicConnectorError, match="PIN must contain exactly four digits"):
        ConnectorWithAnswer("abcd").drive_pin_step(page)
    page.url = "https://example.com/"
    assert not connector.drive_pin_step(page)
    assert clicks == list("0212")


def test_desktop_pin_uses_keyboard_when_only_help_button_is_visible() -> None:
    typed: list[str] = []

    class PinField(Locator):
        def press_sequentially(self, text: str, *, delay: float, timeout: float) -> None:
            assert delay == 100
            assert timeout == 5000
            typed.append(text)

    class DesktopPage(Page):
        def locator(self, selector: str) -> Locator:
            if selector.endswith("input[inputmode='none']:visible"):
                return PinField(present=True)
            locator = Locator(present=True)
            locator.logins = ["Forgot PIN" if selector.endswith("button:visible") else "Enter PIN"]
            return locator

    assert ConnectorWithAnswer("0212").drive_pin_step(DesktopPage("pin"))
    assert typed == ["0212"]


@pytest.mark.parametrize(
    ("mode", "selector", "value"),
    [
        (
            "phone",
            "input[type='tel']:not([autocomplete='one-time-code']), input[name='login']",
            "+70000000000",
        ),
        ("password", "input[type='password'], input[autocomplete='current-password']", "pw"),
    ],
)
def test_yandex_id_fills_only_the_requested_frame_field(
    mode: str, selector: str, value: str
) -> None:
    page = Page(mode)
    page.keyboard = Mock()
    frame = Frame(mode)
    field = Mock()
    frame.locator = Mock(side_effect=lambda query: field if query == selector else Locator())
    original = page.locator
    page.locator = Mock(
        side_effect=lambda query: (
            Locator(present=True, frame=frame) if query == "iframe" else original(query)
        )
    )
    assert ConnectorWithAnswer("unused").drive_auth_step(page)
    frame.locator.assert_any_call("input[autocomplete='current-password'][aria-invalid='true']")
    field.first.fill.assert_called_once_with(value, timeout=5000)
    page.keyboard.press.assert_called_once_with("Enter")


@pytest.mark.parametrize("maximum", [None, "6"])
def test_sms_challenge_types_into_frame_and_confirms_with_enter(maximum: str | None) -> None:
    page = Page("code")
    page.keyboard = Mock()
    connector = ConnectorWithAnswer("023456")
    connector.shot = Mock()
    field = Mock()
    field.first.element_handle.return_value.get_attribute.return_value = maximum
    frame = Frame("code")
    frame.locator = Mock(return_value=field)
    assert connector.drive_code_step(page, frame)
    frame.locator.assert_called_once_with("input[autocomplete='one-time-code']:visible")
    assert connector.messages == [
        ConnectorChallenge(
            kind="code",
            prompt="Enter the code sent by Yandex via SMS.",
            code_length=6,
            can_resend=True,
        )
    ]
    connector.shot.assert_called_once_with(page, "code")
    field.first.element_handle.return_value.click.assert_called_once_with(timeout=5000)
    assert page.keyboard.method_calls == [call.type("023456"), call.press("Enter")]


@pytest.mark.parametrize("answer", [CAPTCHA_REFRESH, "a-32"])
def test_captcha_shows_the_image_and_refresh_never_submits(answer: str) -> None:
    page = Page("captcha")
    page.evaluate = Mock(wraps=page.evaluate)
    page.wait_for_timeout = Mock()
    field = Mock()
    original = page.locator
    page.locator = Mock(
        side_effect=lambda selector: (
            field if selector == "input[placeholder='Enter the characters']" else original(selector)
        )
    )
    page.get_by_text = Mock()
    connector = ConnectorWithAnswer(answer)
    connector.shot = Mock()
    assert connector.drive_auth_step(page)
    page.evaluate.assert_called_once_with("document.querySelector('img.Captcha-img')?.src || ''")
    assert connector.messages == [
        ConnectorChallenge(
            kind="captcha",
            prompt="Enter the characters exactly as shown.",
            image_url="https://ext.captcha.yandex.net/image?key=test",
        )
    ]
    page.get_by_text.return_value.first.click.assert_called_once_with(timeout=5000)
    if answer == CAPTCHA_REFRESH:
        page.get_by_text.assert_called_once_with("Another code", exact=True)
        field.first.fill.assert_not_called()
        connector.shot.assert_not_called()
        page.wait_for_timeout.assert_called_once_with(1000)
    else:
        page.get_by_text.assert_called_once_with("Submit", exact=True)
        field.first.fill.assert_called_once_with(answer, timeout=5000)
        assert connector.shot.call_args_list == [
            call(page, "captcha-before"),
            call(page, "captcha-after"),
        ]
        page.wait_for_timeout.assert_called_once_with(1500)


def test_relative_payment_uses_the_sync_date_not_the_wall_clock() -> None:
    row = parse_payment_item(
        ["Shop", "-1 ₽"], ["Yesterday"], year=2025, reference_date=date(2026, 1, 1)
    )
    assert row.date == "2025-12-31T00:00:00"
    assert history_years(["December 31"], year=2024, reference_date=date(2026, 1, 1)) == [2024]


def test_pin_dialog_must_finish_before_reading_history() -> None:
    page = Page()
    page.wait_for_timeout = Mock()
    connector = YandexPayConnector({})
    connector.drive_pin_step = Mock(side_effect=[True, False])
    connector.ensure_logged_in(page)
    assert connector.drive_pin_step.call_args_list == [call(page), call(page)]
    assert page.wait_for_timeout.call_args_list == [call(1500), call(1500)]


def test_pin_requires_a_prompt_and_a_trusted_origin_after_user_input() -> None:
    page = Page("pin")
    field = Mock()
    field.count.return_value = 1
    field.all_inner_texts.return_value = [" "]
    page.locator = Mock(return_value=field)
    connector = ConnectorWithAnswer("0212")
    assert not connector.drive_pin_step(page)
    assert not connector.messages
    field.all_inner_texts.return_value = ["Confirm PIN"]

    def redirect(_challenge: ConnectorChallenge) -> str:
        page.url = "https://example.com/"
        return "0212"

    connector.ask_sms = Mock(side_effect=redirect)
    with pytest.raises(PublicConnectorError, match="PIN input is unavailable"):
        connector.drive_pin_step(page)
    field.press_sequentially.assert_not_called()


def test_pin_timeout_does_not_expose_playwright_input() -> None:
    page = Page("pin")
    field = Mock()
    field.count.return_value = 1
    field.all_inner_texts.return_value = ["Enter PIN"]
    field.press_sequentially.side_effect = yandex_pay_module.PlaywrightError("sensitive input")
    page.locator = Mock(return_value=field)
    with pytest.raises(PublicConnectorError, match="PIN input is unavailable") as exc:
        ConnectorWithAnswer("0212").drive_pin_step(page)
    assert "sensitive input" not in str(exc.value)


@pytest.mark.parametrize("disappeared", [True, False])
def test_stale_pin_is_not_entered_into_a_different_step(*, disappeared: bool) -> None:
    page = Page("pin")
    field = Mock()
    field.count.side_effect = [1, 0 if disappeared else 1]
    field.all_inner_texts.side_effect = [["Enter PIN"], ["Confirm PIN"]]
    page.locator = Mock(return_value=field)
    assert not ConnectorWithAnswer("0212").drive_pin_step(page)
    field.press_sequentially.assert_not_called()


class FeedPage(Page):
    """One read per polling cycle; equal-size viewports can recycle all their nodes."""

    def __init__(self, *views: str) -> None:
        super().__init__()
        self.views = list(views)
        self.scrolls = 0
        self.reads = 0
        self.waits: list[int] = []

    @override
    def wait_for_timeout(self, ms: int) -> None:
        self.waits.append(ms)

    @override
    def evaluate(self, expression: str, arg: str | None = None) -> JsonValue:
        if "window.scrollTo" in expression:
            assert "document.scrollingElement" in expression
            self.scrolls += 1
        return super().evaluate(expression, arg)

    @override
    def content(self) -> str:
        self.reads += 1
        return self.views.pop(0) if len(self.views) > 1 else self.views[0]


def _view(*items: tuple[str, str]) -> str:
    parts = ["<main>"]
    for key, heading in items:
        if heading:
            parts.append(f"<h3>{heading}</h3>")
        parts.append(f'<a aria-haspopup="true" href="{key}"><p>Shop</p><p>-100 ₽</p></a>')
    return "".join(parts) + "</main>"


@pytest.fixture
def week(monkeypatch: pytest.MonkeyPatch) -> PullPlan:
    monkeypatch.setenv("MONORI_YANDEX_HISTORY_PILOT", "1")
    caps = history_pilot_capabilities()
    assert caps is not None
    return PullPlan.resolve("last_7_days", datetime(2024, 3, 6, 12, tzinfo=UTC), caps)


@pytest.fixture
def march_week(week: PullPlan, monkeypatch: pytest.MonkeyPatch) -> PullPlan:
    clock = Mock()
    clock.now.return_value = week.snapshot_at.astimezone(week.capabilities.timezone)
    monkeypatch.setattr(yandex_pay_module, "datetime", clock)
    return week


@pytest.mark.parametrize(("amount", "expected"), [("-150", -15000), ("-5", -500), ("0,05", 5)])
def test_history_accepts_amounts_without_the_currency_sign(
    week: PullPlan, amount: str, expected: int
) -> None:
    html = _view(("one", "March 5, 2024"), ("old", "February 28, 2024")).replace("-100 ₽", amount)
    batch = YandexPayConnector({}).download_period(FeedPage(html), week)
    assert [row.amount for row in batch.rows] == [expected]


def test_history_keeps_masked_card(week: PullPlan) -> None:
    html = _view(("one", "March 5, 2024"), ("old", "February 28, 2024"))
    page = FeedPage(html.replace("</a>", "<p>Pay •• 0012</p></a>"))
    batch = YandexPayConnector({}).download_period(page, week)
    assert [(row.currency, row.card) for row in batch.rows] == [("RUB", "*0012")]


def test_history_pilot_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MONORI_YANDEX_HISTORY_PILOT", raising=False)
    assert history_pilot_capabilities() is None


def test_recycled_lower_day_ties_and_delayed_page(week: PullPlan) -> None:
    first = _view(("new", "March 7, 2024"), ("one", "February 29, 2024"))
    page = FeedPage(
        first,
        first,
        first,
        _view(("one", ""), ("two", "")),
        _view(("two", ""), ("three", "")),
        _view(("three", ""), ("old", "February 28, 2024")),
        _view(("unused", "October 1, 2020")),
    )
    batch = YandexPayConnector({}).download_period(page, week)
    assert [row.date for row in batch.rows] == ["2024-02-29T00:00:00"] * 3
    assert batch.status == "partial"
    assert batch.verified is None
    assert page.scrolls == 3
    assert page.reads == 6
    assert page.waits[1:4] == [150, 300, 600]
    assert len(page.views) == 1


def test_more_than_sixty_recycled_views(week: PullPlan) -> None:
    views = [_view((str(i), "February 29, 2024"), (str(i + 1), "")) for i in range(70)]
    page = FeedPage(*views, _view(("70", ""), ("end", "February 28, 2024")))
    batch = YandexPayConnector({}).download_period(page, week)
    assert len(batch.rows) == 71
    assert page.scrolls == 70
    assert batch.status == "partial"


def test_multi_year_gap_uses_explicit_years(week: PullPlan) -> None:
    period = SyncPeriod(start=date(2020, 12, 31), end=date(2021, 1, 1))
    plan = PullPlan.resolve(period, week.snapshot_at, week.capabilities)
    page = FeedPage(
        _view(("a", "January 1, 2024"), ("b", "January 1, 2021")),
        _view(("b", "January 1, 2021"), ("c", "December 31, 2020"), ("d", "December 30, 2020")),
    )
    batch = YandexPayConnector({}).download_period(page, plan)
    assert [row.date[:10] for row in batch.rows] == ["2021-01-01", "2020-12-31"]
    assert page.scrolls == 1


def test_source_stall_withholds_open_day(week: PullPlan, caplog: pytest.LogCaptureFixture) -> None:
    page = FeedPage(_view(("secret-link", "March 2, 2024"), ("other", "March 1, 2024")))
    caplog.set_level("INFO")
    batch = YandexPayConnector({}).download_period(page, week)
    assert [row.date[:10] for row in batch.rows] == ["2024-03-02"]
    assert batch.status == "partial"
    assert "Yandex Pay history: source_stalled" in caplog.messages
    assert "secret-link" not in caplog.text
    assert "Shop" not in caplog.text
    assert page.scrolls == 1


@pytest.mark.parametrize(
    "view",
    [
        "<main></main>",
        "<main><p>No operations</p></main>",
        _view(("one", "February 29")),
        _view(("one", "")),
        _view(("one", "February 28, 2024"), ("two", "February 29, 2024")),
        _view(("one", "March 3, 2099")),
    ],
)
def test_unverified_empty_or_uncertain_date_never_certifies_history(
    march_week: PullPlan, view: str
) -> None:
    batch = YandexPayConnector({}).download_period(FeedPage(view), march_week)
    assert not batch.rows
    assert batch.status == "partial"


@pytest.mark.parametrize(
    "view",
    [
        _view(("a", "February 31, 2024")),
        '<main><h3>March 1, 2024</h3><a aria-haspopup="true"><p>Private</p></a></main>',
        '<main><a aria-haspopup="true"><p>Private</p>',
    ],
)
def test_period_invalid_markup_is_redacted(week: PullPlan, view: str) -> None:
    with pytest.raises(PublicConnectorError, match="history format changed") as error:
        YandexPayConnector({}).download_period(FeedPage(view), week)
    assert "Private" not in str(error.value)


@pytest.mark.parametrize(
    "next_view",
    [
        _view(("different", "March 1, 2024"), ("old", "February 28, 2024")),
        _view(("a", "March 1, 2024"), ("a", "March 1, 2024")),
        _view(("a", "March 2, 2024"), ("old", "February 28, 2024")),
    ],
)
def test_ambiguous_overlap_does_not_merge_identical_payments(
    week: PullPlan, next_view: str
) -> None:
    page = FeedPage(_view(("a", "March 1, 2024")), next_view)
    batch = YandexPayConnector({}).download_period(page, week)
    assert batch.status == "partial"
    assert not batch.rows
    assert page.scrolls == 1


@pytest.mark.parametrize("lost", ["filter", "session"])
def test_filter_or_session_loss_on_scroll(week: PullPlan, lost: str) -> None:
    class LostPage(FeedPage):
        @override
        def evaluate(self, expression: str, arg: str | None = None) -> JsonValue:
            if "window.scrollTo" in expression:
                if lost == "filter":
                    self.filter_active = False
                else:
                    self.url = "https://passport.yandex.ru/"
            return super().evaluate(expression, arg)

    page = LostPage(_view(("a", "March 5, 2024"), ("b", "March 4, 2024")))
    with pytest.raises(PublicConnectorError, match=r"filter|login"):
        YandexPayConnector({}).download_period(page, week)
    assert page.reads == 1


@pytest.mark.parametrize(("today", "yesterday"), [("Today", "Yesterday"), ("Сегодня", "Вчера")])
def test_relative_days_use_the_bank_calendar_across_new_year(
    week: PullPlan, monkeypatch: pytest.MonkeyPatch, today: str, yesterday: str
) -> None:
    snapshot = datetime(2023, 12, 31, 22, tzinfo=UTC)
    plan = PullPlan.resolve("last_7_days", snapshot, week.capabilities)
    clock = Mock()
    clock.now.return_value = snapshot.astimezone(plan.capabilities.timezone)
    monkeypatch.setattr(yandex_pay_module, "datetime", clock)
    page = FeedPage(_view(("a", today), ("b", yesterday), ("old", "December 25, 2023")))
    batch = YandexPayConnector({}).download_period(page, plan)
    assert batch.rows == (
        SyncRow("2024-01-01T00:00:00", -10000, "Shop", "", "", "", currency="RUB"),
        SyncRow("2023-12-31T00:00:00", -10000, "Shop", "", "", "", currency="RUB"),
    )
    assert page.reads == 1
    assert page.scrolls == 0


@pytest.mark.parametrize("anchor", ["", "#"])
def test_placeholder_link_cannot_close_a_recycled_day(week: PullPlan, anchor: str) -> None:
    page = FeedPage(
        _view((anchor, "March 1, 2024")),
        _view((anchor, "March 1, 2024"), ("old", "February 28, 2024")),
    )
    batch = YandexPayConnector({}).download_period(page, week)
    assert batch.status == "partial"
    assert not batch.rows
    assert page.scrolls == 1


def test_period_midnight_reopens_without_moving_end(
    week: PullPlan, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Mock()
    clock.now.side_effect = [
        datetime(2024, 3, day, tzinfo=week.capabilities.timezone) for day in (6, 7, 7, 7)
    ]
    monkeypatch.setattr(yandex_pay_module, "datetime", clock)
    page = FeedPage(
        _view(("a", "Today")),
        _view(("new", "Today"), ("a", "Yesterday"), ("end", "February 28, 2024")),
    )
    page.goto = Mock(wraps=page.goto)
    batch = YandexPayConnector({}).download_period(page, week)
    page.goto.assert_called_once_with(YandexPayConnector.HISTORY_URL, wait_until="domcontentloaded")
    assert page.goto_calls == 1
    assert [row.date[:10] for row in batch.rows] == ["2024-03-06"]
    assert batch.window.end == date(2024, 3, 6)
    assert clock.now.call_args_list == [call(week.capabilities.timezone)] * 4


def test_stop_on_cancellation(week: PullPlan) -> None:
    page = FeedPage(_view(("a", "March 6, 2024")))
    connector = YandexPayConnector({})
    connector.close()
    with pytest.raises(ConnectorError, match=r"^History sync cancelled$"):
        connector.download_period(page, week)
    assert page.reads == 0


def test_ambiguous_link_reuse_within_day_is_not_a_second_payment(week: PullPlan) -> None:
    page = FeedPage(
        _view(("a", "March 4, 2024"), ("b", "March 4, 2024")),
        _view(("b", "March 4, 2024"), ("a", "March 4, 2024"), ("older", "February 28, 2024")),
    )
    batch = YandexPayConnector({}).download_period(page, week)
    assert batch.rows == ()
    assert batch.status == "partial"


@pytest.mark.parametrize("budget", ["rows", "views", "time"])
def test_feed_budget_cannot_close_a_day(
    week: PullPlan, monkeypatch: pytest.MonkeyPatch, budget: str
) -> None:
    page = FeedPage(
        _view(("a", "March 3, 2024"), ("b", "March 2, 2024")),
        _view(("b", "March 2, 2024"), ("c", "March 2, 2024"), ("older", "February 28, 2024")),
    )
    if budget == "rows":
        monkeypatch.setattr(feed_module, "MAX_BATCH_ROWS", 2)
    elif budget == "views":
        monkeypatch.setattr(yandex_pay_module, "HISTORY_VIEW_LIMIT", 1)
    else:
        monkeypatch.setattr(yandex_pay_module, "monotonic", Mock(side_effect=[0, 0, 120]))
    batch = YandexPayConnector({}).download_period(page, week)
    assert batch.status == "partial"
    assert [row.date[:10] for row in batch.rows] == ["2024-03-03"]


def test_busy_feed_waits_before_reading(week: PullPlan) -> None:
    class LoadingPage(FeedPage):
        @override
        def locator(self, selector: str) -> Locator:
            assert selector == "main [aria-busy='true']"
            return Locator(present=len(self.waits) < 3)

    page = LoadingPage(_view(("one", "March 5, 2024"), ("old", "February 28, 2024")))
    batch = YandexPayConnector({}).download_period(page, week)
    assert len(batch.rows) == 1
    assert page.reads == 1
    assert page.waits == [150, 300, 600]


def test_unstable_display_day_does_not_shift_dates(
    week: PullPlan, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Mock()
    clock.now.side_effect = [datetime(2024, 3, day, tzinfo=UTC) for day in (6, 7, 7, 8)]
    monkeypatch.setattr(yandex_pay_module, "datetime", clock)
    page = FeedPage(_view(("a", "Today"), ("b", "Yesterday")))
    batch = YandexPayConnector({}).download_period(page, week)
    assert page.goto_calls == 1
    assert batch.rows == ()
    assert batch.status == "partial"


def test_period_rejects_non_payment_number(week: PullPlan) -> None:
    page = FeedPage(_view(("one", "March 4, 2024")).replace("-100 ₽", "Card 1234"))
    with pytest.raises(PublicConnectorError, match="history format changed"):
        YandexPayConnector({}).download_period(page, week)


def test_legacy_recycled_feed_only_reads_last_viewport(monkeypatch: pytest.MonkeyPatch) -> None:
    newest: dict[str, JsonValue] = {"titles": ["New"], "amount": "-100 ₽", "date": "March 3, 2025"}
    boundary: dict[str, JsonValue] = {
        "titles": ["Edge"],
        "amount": "-200 ₽",
        "date": "March 2, 2025",
    }
    oldest: dict[str, JsonValue] = {"titles": ["Old"], "amount": "-300 ₽", "date": "March 1, 2025"}
    page = Page(payload=[newest, boundary])
    evaluate = page.evaluate

    def recycle(expression: str, arg: str | None = None) -> JsonValue:
        if "window.scrollTo" in expression:
            page.payload = [boundary, oldest]
        return evaluate(expression, arg)

    monkeypatch.setattr(page, "evaluate", recycle)
    rows = YandexPayConnector({}).download_and_parse(page, "2025-03-02T00:00:00")
    assert [row.description for row in rows] == ["Edge", "Old"]


def test_shared_anchor_carries_heading_to_next_unlinked_payment(week: PullPlan) -> None:
    page = FeedPage(
        _view(("shared", "February 29, 2024")),
        _view(("shared", ""), ("", ""), ("old", "February 28, 2024")),
    )
    batch = YandexPayConnector({}).download_period(page, week)
    assert [row.date for row in batch.rows] == ["2024-02-29T00:00:00"] * 2
    assert batch.status == "partial"


def test_second_midnight_stops_without_a_third_read(
    week: PullPlan, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Mock()
    clock.now.side_effect = [
        datetime(2024, 3, day, tzinfo=week.capabilities.timezone) for day in (6, 7, 7, 8)
    ]
    monkeypatch.setattr(yandex_pay_module, "datetime", clock)
    page = FeedPage(_view(("a", "Today")), _view(("a", "Yesterday")))
    batch = YandexPayConnector({}).download_period(page, week)
    assert page.goto_calls == 1
    assert batch.window == week.period
    assert batch.rows == ()
    assert batch.status == "partial"


@pytest.mark.parametrize("mode", ["code", "empty"])
def test_login_navigation_failure_does_not_expose_browser_details(mode: str) -> None:
    page = Page(mode)
    if mode == "empty":
        page.url = YandexPayConnector.HISTORY_URL
    page.goto = Mock(side_effect=PlaywrightTimeoutError("private browser details"))
    with pytest.raises(PublicConnectorError) as failed:
        YandexPayConnector({}).ensure_logged_in(page)
    assert str(failed.value) == "Yandex ID login did not reach payment history"


@pytest.mark.parametrize("answer", [CODE_RESEND, "012345"])
def test_removed_code_field_never_receives_an_answer(answer: str) -> None:
    page = Page("code")
    page.keyboard = Mock()
    field = Mock()
    field.first.element_handle.return_value.is_visible.return_value = False
    page.locator = Mock(return_value=field)
    connector = ConnectorWithAnswer(answer)
    assert connector.drive_code_step(page, page)
    assert connector.journey.last == "code_changed"
    field.first.element_handle.return_value.click.assert_not_called()
    assert not page.keyboard.method_calls


@pytest.mark.parametrize("phase", ["click", "typing", "typing_with_query", "timeout"])
def test_code_submission_races_history_navigation(phase: str) -> None:
    page = Page("code")
    page.keyboard = Mock()
    field = Mock()
    page.locator = Mock(return_value=field)
    connector = ConnectorWithAnswer("012345")

    def navigate() -> None:
        page.url = YandexPayConnector.HISTORY_URL
        if phase == "typing_with_query":
            page.url += "?from=login"

    if phase == "click":
        field.first.element_handle.return_value.click.side_effect = lambda **_kwargs: navigate()
        assert connector.drive_code_step(page, page)
        assert not page.keyboard.method_calls
    elif phase.startswith("typing"):

        def transition(_value: str) -> None:
            navigate()
            msg = "private browser details"
            raise PlaywrightTimeoutError(msg)

        page.keyboard.type.side_effect = transition
        assert connector.drive_code_step(page, page)
        page.keyboard.type.assert_called_once_with("012345")
        page.keyboard.press.assert_not_called()
    else:
        field.first.element_handle.return_value.click.side_effect = PlaywrightTimeoutError(
            "private browser details"
        )
        with pytest.raises(PublicConnectorError) as failed:
            connector.drive_code_step(page, page)
        assert (
            str(failed.value) == "Yandex Pay confirmation is no longer available. Restart sign-in."
        )
        assert not page.keyboard.method_calls


def test_history_read_rechecks_filter_after_transition(week: PullPlan) -> None:
    page = FeedPage(_view(("old", "February 28, 2024")))
    page.content = Mock(side_effect=[PlaywrightTimeoutError("private"), page.content()])
    assert YandexPayConnector({}).download_period(page, week).status == "partial"
    assert page.content.call_count == 2
    page.content = Mock(side_effect=PlaywrightTimeoutError("private"))
    with pytest.raises(PublicConnectorError) as failed:
        YandexPayConnector({}).download_period(page, week)
    assert (
        str(failed.value)
        == "Yandex Pay could not read the history page. Retry the requested period."
    )
    assert page.content.call_count == 2


def test_login_waits_for_document_and_bounds_idle_polling() -> None:
    page = Page("retry")
    page.goto = Mock(wraps=page.goto)
    page.wait_for_timeout = Mock()
    with pytest.raises(PublicConnectorError, match="login did not reach"):
        YandexPayConnector({}).ensure_logged_in(page)
    page.goto.assert_called_once_with(YandexPayConnector.HISTORY_URL, wait_until="domcontentloaded")
    assert page.wait_for_timeout.call_args_list == [call(1500)] * 31


def test_login_continues_after_method_selection_and_waits_after_input() -> None:
    page = Page("chooser")
    page.wait_for_timeout = Mock()
    page.query_selector = Mock(side_effect=[None, None, "main"])
    connector = YandexPayConnector({})
    connector.choose_code_method = Mock(side_effect=[True, False])
    connector.drive_auth_step = Mock(return_value=True)
    connector.ensure_logged_in(page)
    connector.drive_auth_step.assert_called_once_with(page)
    assert page.wait_for_timeout.call_args_list == [call(1500), call(1500)]


@pytest.mark.parametrize("mode", ["ypay_code", "code"])
def test_otp_auto_submit_never_confirms_the_next_screen(mode: str) -> None:
    page = Page(mode)
    page.keyboard = Mock()
    if mode == "code":
        page.keyboard.type.side_effect = lambda _: setattr(
            page, "url", YandexPayConnector.HISTORY_URL
        )
    value = "012345" if mode == "code" else "0123"
    assert ConnectorWithAnswer(value).drive_auth_step(page)
    page.keyboard.type.assert_called_once_with(value)
    page.keyboard.press.assert_not_called()


@pytest.mark.parametrize("transition", ["busy", "busy_after_error", "uncertain"])
def test_history_observation_control_signals(week: PullPlan, transition: str) -> None:
    page = FeedPage(_view(("a", "Unknown date")))
    page.locator = Mock(side_effect=[Locator(present=transition == "busy"), Locator(present=True)])
    page.content = Mock(wraps=page.content)
    if transition == "busy_after_error":
        page.content.side_effect = PlaywrightTimeoutError("private")

    class Observer(YandexPayConnector):
        def observe(self) -> str:
            zone = week.capabilities.timezone
            return self._observe_history(page, feed, datetime.now(zone).date(), zone)

    feed = _Feed(week.period)
    signal = Observer({}).observe()
    assert signal == ("stop" if transition == "uncertain" else "wait")
    assert page.content.call_count == (0 if transition == "busy" else 1)
    assert feed.rows == []


def test_history_retry_never_reads_a_redirected_login_page(week: PullPlan) -> None:
    page = FeedPage()

    def redirect() -> str:
        page.url = "https://bank.yandex.ru/_pay/login"
        msg = "navigation interrupted the read"
        raise PlaywrightTimeoutError(msg)

    page.content = Mock(side_effect=redirect)
    connector = YandexPayConnector({})
    with pytest.raises(PublicConnectorError, match="login did not reach"):
        connector.download_period(page, week)
    assert connector.journey.last == "history_lost"
    page.content.assert_called_once_with()


@pytest.mark.parametrize("maximum", ["4", None])
def test_pay_code_inside_id_frame_never_presses_enter(maximum: str | None) -> None:
    page = Page("code")
    page.keyboard = Mock()
    field = Mock()
    field.first.element_handle.return_value.get_attribute.return_value = maximum
    frame = Frame("code")
    frame.locator = Mock(return_value=field)
    connector = ConnectorWithAnswer("0123")
    assert connector.drive_code_step(page, frame)
    field.first.element_handle.assert_called_once_with(timeout=5000)
    field.first.element_handle.return_value.dispose.assert_called_once_with()
    assert connector.messages == [
        ConnectorChallenge(
            kind="code",
            prompt="Enter the 4-digit code sent by Yandex Pay."
            if maximum
            else "Enter the code sent by Yandex via SMS.",
            code_length=4 if maximum else 6,
            can_resend=not maximum,
        )
    ]
    assert page.keyboard.method_calls == [call.type("0123")]


def test_recycled_numeric_field_defers_prompt_to_next_login_poll() -> None:
    page = Page("code")
    page.keyboard = Mock()
    field = Mock()
    field.first.element_handle.return_value.get_attribute.side_effect = PlaywrightTimeoutError(
        "private"
    )
    page.locator = Mock(side_effect=[Locator(), field])
    connector = ConnectorWithAnswer("0123")
    assert connector.drive_code_step(page, page)
    assert page.locator.call_args_list == [
        call("input[autocomplete='one-time-code']:visible"),
        call("input[inputmode='numeric']:visible, input[type='number']:visible"),
    ]
    assert not connector.messages
    field.first.element_handle.return_value.click.assert_not_called()
    assert not page.keyboard.method_calls


def test_otp_field_detaches_before_capture() -> None:
    page = Page("code")
    field = Mock()
    field.first.element_handle.side_effect = PlaywrightTimeoutError("private")
    page.locator = Mock(return_value=field)
    connector = ConnectorWithAnswer("0123")
    assert connector.drive_code_step(page, page)
    assert not connector.messages


@pytest.mark.parametrize("phase", ["answer", "focus", "enter"])
def test_otp_field_changes_length_at_same_url(phase: str) -> None:
    page = Page("code")
    page.keyboard = Mock()
    field = Mock()
    page.locator = Mock(return_value=field)
    handle = field.first.element_handle.return_value
    handle.get_attribute.side_effect = ["6"] * {"answer": 1, "focus": 2, "enter": 3}[phase] + ["4"]
    assert ConnectorWithAnswer("012345").drive_code_step(page, page)
    assert handle.click.called == (phase != "answer")
    assert page.keyboard.type.called == (phase == "enter")
    page.keyboard.press.assert_not_called()
    handle.dispose.assert_called_once_with()


@pytest.mark.parametrize("answer", [CODE_RESEND, "012345"])
@pytest.mark.parametrize("probe", ["visibility", "length"])
def test_frame_loss_during_revalidation_discards_the_answer(answer: str, probe: str) -> None:
    page = Page("code")
    page.keyboard = Mock()
    field = Mock()
    page.locator = Mock(return_value=field)
    page.get_by_role = Mock()
    handle = field.first.element_handle.return_value
    lost = PlaywrightTimeoutError("private")
    if probe == "visibility":
        handle.is_visible.side_effect = lost
    else:
        handle.get_attribute.side_effect = ["6", lost]
    connector = ConnectorWithAnswer(answer)
    assert connector.drive_code_step(page, page)
    assert len(connector.messages) == 1
    page.get_by_role.assert_not_called()
    handle.click.assert_not_called()
    handle.dispose.assert_called_once_with()
    assert not page.keyboard.method_calls


def test_login_timeout_after_history_render_does_not_repeat_navigation() -> None:
    page = Page()
    page.url += "?private"
    page.goto = Mock(side_effect=PlaywrightTimeoutError("late subresource"))
    connector = YandexPayConnector({})
    connector.ensure_logged_in(page)
    assert connector.journey.last == "navigation_timeout"
    page.goto.assert_called_once_with(YandexPayConnector.HISTORY_URL, wait_until="domcontentloaded")


@pytest.mark.parametrize("landing", ["/", "/my", "/my/"])
@pytest.mark.parametrize("stuck", [True, False])
def test_login_recovers_bank_landing_only_once(landing: str, *, stuck: bool) -> None:
    page = Page()
    destination = f"https://bank.yandex.ru{landing}"
    if landing != "/":
        destination += "?private"

    def navigate(url: str, *, wait_until: str) -> None:
        assert url == YandexPayConnector.HISTORY_URL
        assert wait_until == "domcontentloaded"
        page.url = destination if stuck or page.goto_calls == 0 else url
        page.goto_calls += 1
        if page.goto_calls == 2 and landing == "/my/":
            raise PlaywrightTimeoutError(url)

    page.goto = Mock(side_effect=navigate)
    connector = YandexPayConnector({})
    if stuck:
        with pytest.raises(PublicConnectorError, match="login did not reach"):
            connector.ensure_logged_in(page)
    else:
        connector.ensure_logged_in(page)
    assert page.goto_calls == 2
    if not stuck and landing != "/my/":
        assert connector.journey.last == "history_redirect"


def test_login_timeout_rejects_foreign_document_even_with_main() -> None:
    page = Page()
    page.url = "https://example.invalid/my/history"
    page.goto = Mock(side_effect=PlaywrightTimeoutError(page.url))
    with pytest.raises(PublicConnectorError, match="login did not reach"):
        YandexPayConnector({}).ensure_logged_in(page)


def test_pay_recovery_waits_for_three_consecutive_idle_polls() -> None:
    class Landing(Page):
        def __init__(self) -> None:
            super().__init__("ypay_code")
            self.keyboard = Mock()
            self.keyboard.type.side_effect = lambda _: setattr(self, "mode", "idle")
            self.polls = 0

        @override
        def goto(self, url: str, *, wait_until: str | None = None) -> None:
            assert url == YandexPayConnector.HISTORY_URL
            self.goto_calls += 1
            if self.goto_calls == 2:
                self.url = url
                self.mode = "logged"
                self.get_by_text = Mock(return_value=Locator(present=True))

        @override
        def locator(self, selector: str) -> Locator:
            if selector.startswith("input:visible,"):
                self.polls += 1
                return Locator(present=self.polls == 3)
            return super().locator(selector)

    page = Landing()
    connector = ConnectorWithAnswer("0123")
    connector.ensure_logged_in(page)
    assert page.goto_calls == 2
    assert page.polls == 6
    assert len(connector.messages) == 1
    assert connector.journey.last == "pay_reopen"


def test_pay_typing_does_not_skip_enter_for_next_id_code() -> None:
    page = Page("code")
    page.keyboard = Mock()
    connector = ConnectorWithAnswer("0123")
    assert connector.drive_code_step(page, Frame("code"))
    connector.answer = "012345"
    assert connector.drive_code_step(page, Frame("code"))
    assert page.keyboard.method_calls == [
        call.type("0123"),
        call.type("012345"),
        call.press("Enter"),
    ]


def test_login_resets_prior_pay_answer_before_polling() -> None:
    connector = ConnectorWithAnswer("0123")
    page = Page("code")
    page.keyboard = Mock()
    assert connector.drive_code_step(page, Frame("code"))
    idle = Page("retry")
    idle.url = "https://bank.yandex.ru/_pay/login"
    idle.goto = Mock()
    with pytest.raises(PublicConnectorError, match="login did not reach"):
        connector.ensure_logged_in(idle)
    idle.goto.assert_called_once_with(connector.HISTORY_URL, wait_until="domcontentloaded")


def test_yearless_heading_closes_previous_day_without_a_prompt(march_week: PullPlan) -> None:
    page = FeedPage(_view(("a", "March 5, 2024"), ("b", "March 4, 2024"), ("c", "March 3")))
    connector = YandexPayConnector({})
    batch = connector.download_period(page, march_week)
    assert batch.status == "partial"
    assert [row.date[:10] for row in batch.rows] == ["2024-03-05", "2024-03-04"]
    assert page.scrolls


@pytest.mark.parametrize(
    ("stamp", "stage"),
    [("2024-03-05", None), ("2024-03-04", "feed_date_conflict"), ("", None)],
)
def test_heading_time_must_confirm_visible_date(
    march_week: PullPlan, stamp: str, stage: str | None
) -> None:
    page = FeedPage(
        _view(("a", f'<time datetime="{stamp}">5 марта</time>'), ("b", "February 28, 2024"))
    )
    connector = YandexPayConnector({})
    batch = connector.download_period(page, march_week)
    assert batch.status == "partial"
    assert [row.date[:10] for row in batch.rows] == ([] if stage else ["2024-03-05"])
    assert connector.journey.last == stage


@pytest.mark.parametrize(
    "case",
    [
        "expired",
        "rejected",
        "changed",
        "hidden",
        "dismissed",
        "detached",
        "generic",
        "correct",
        "stop",
    ],
)
def test_pay_recovery_after_submitting_code(case: str) -> None:
    page = Mock(url=YandexPayConnector.HISTORY_URL)
    connector = ConnectorWithAnswer("0123")
    alerts, code, button = Mock(), Mock(), Mock()
    field = code.first.element_handle.return_value
    field.get_attribute.return_value = "4"
    code.count.return_value = 1
    message = "Invalid code" if case in ("rejected", "correct") else "Code expired"
    if case == "generic":
        message = "Enter code"
    alerts.filter.side_effect = lambda *, has_text: Mock(
        count=lambda: bool(has_text.search(message))
    )
    alerts.count.side_effect = (
        [1, 1, 0, 0]
        if case == "correct"
        else (
            [1, int(case != "changed"), 0]
            if case not in ("hidden", "generic", "dismissed")
            else [1, 0]
        )
    )
    control = Mock()
    control.count.return_value = 1
    control.element_handle.return_value = button
    button.is_visible.return_value = case != "hidden"
    absent = Mock(count=lambda: 0)

    def locate(selector: str) -> Mock:
        if "aria-live" in selector:
            return alerts
        return code if selector.startswith("input[autocomplete='one-time-code']") else absent

    def open_form(*_args: str, **_kwargs: str) -> None:
        assert connector.drive_code_step(page, page)
        if case != "dismissed":
            connector.answer = CODE_RESEND if case != "correct" else "4321"

    page.goto.side_effect = open_form
    page.locator.side_effect = locate
    page.get_by_role.side_effect = lambda role, **_: (
        control if role == "button" and case not in ("correct", "stop") else absent
    )
    if case == "detached":
        button.click.side_effect = yandex_pay_module.PlaywrightError("gone")
        with pytest.raises(PublicConnectorError, match=yandex_pay_module.PAY_RESEND_FAILED):
            connector.ensure_logged_in(page)
    elif case in ("stop", "dismissed"):
        with pytest.raises(PublicConnectorError, match=yandex_pay_module.PAY_EXPIRED):
            connector.ensure_logged_in(page)
    else:
        connector.ensure_logged_in(page)
    if case in ("changed", "hidden", "dismissed", "generic", "correct", "stop"):
        button.click.assert_not_called()
    else:
        button.click.assert_called_once()
        assert connector.messages[1].can_resend
    if case == "correct":
        field.fill.assert_called_once_with("", timeout=5000)
        assert page.keyboard.type.call_args_list == [call("0123"), call("4321")]
    assert len(connector.messages) == (1 if case in ("generic", "stop") else 2)


@pytest.mark.parametrize(
    "case",
    [
        "keyboard",
        "buttons",
        "missing",
        "ambiguous",
        "changed",
        "hidden",
        "invalid",
        "broken",
        "stuck",
        "removed",
    ],
)
def test_restored_keypad_checks_prompt_and_original_input(case: str) -> None:
    page = Mock(url=YandexPayConnector.HISTORY_URL)
    field, buttons = Mock(), Mock()
    field.count.return_value = 1
    page.evaluate.return_value = None if case in ("missing", "ambiguous") else "enter"
    node = field.element_handle.return_value
    node.get_attribute.return_value = "numeric" if case == "changed" else "none"
    node.is_visible.return_value = case != "hidden"
    node.is_visible.side_effect = {
        "buttons": lambda: buttons.filter.return_value.click.call_count < 4,
        "keyboard": lambda: not node.type.called,
        "removed": lambda: not buttons.all_inner_texts.called,
    }.get(case)
    if case == "broken":
        node.type.side_effect = yandex_pay_module.PlaywrightError("detached")
    buttons.all_inner_texts.return_value = (
        list("0123456789") if case in ("buttons", "removed") else []
    )

    def locate(selector: str) -> Mock:
        if selector.startswith(YandexPayConnector.PIN_PANEL):
            return Mock(count=lambda: 0)
        return buttons if "button:visible" in selector else field

    page.locator.side_effect = locate
    connector = ConnectorWithAnswer("bad" if case == "invalid" else "0212")
    connector.session = {"cookies": [{"name": "fixture"}]}
    events = Mock()
    connector.journey = events
    if case in ("invalid", "broken", "stuck"):
        expected = {"invalid": "PIN", "broken": "input is unavailable", "stuck": "did not resend"}
        with pytest.raises(PublicConnectorError, match=expected[case]):
            connector.drive_pin_step(page)
    elif case in ("missing", "ambiguous"):
        assert not connector.drive_pin_step(page)
        assert not connector.messages
    else:
        assert connector.drive_pin_step(page)
    if case in ("keyboard", "buttons", "broken", "stuck"):
        method = "pay_pin_buttons" if case == "buttons" else "pay_pin_keyboard"
        outcome = "pay_pin_browser_error" if case == "broken" else "pay_pin_wait"
        stages = [call("pin"), call(method), call(outcome)]
        if case == "stuck":
            stages.append(call("pay_pin_unchanged"))
            assert page.wait_for_timeout.call_args_list == [call(500)] * 40
        assert events.mark.call_args_list == stages
    if case in ("keyboard", "stuck"):
        assert len(connector.messages) == 1
        node.type.assert_called_once_with("0212", delay=100, timeout=5000)
    elif case != "broken":
        node.type.assert_not_called()
    digits = [args.kwargs["has_text"].pattern for args in buttons.filter.call_args_list]
    assert digits == ([rf"^\s*{digit}\s*$" for digit in "0212"] if case == "buttons" else [])


@pytest.mark.parametrize(
    "case", ["redirect", "foreign", "unfiltered", "selected", "changed", "lost"]
)
def test_transactions_surface_selection(
    monkeypatch: pytest.MonkeyPatch, week: PullPlan, case: str
) -> None:
    monkeypatch.setenv("MONORI_YANDEX_TRANSACTIONS_PAGE", "1")
    connector = YandexPayConnector({})
    page = Mock(url=connector.TRANSACTIONS_URL + "?selectedSourceFilterId=wallet")
    page.evaluate.return_value = case != "unfiltered"
    page.locator.return_value.count.return_value = 1
    if case == "lost":
        page.query_selector.return_value = None
        with pytest.raises(PublicConnectorError, match=yandex_pay_module.LOGIN_FAILED):
            connector.download_period(page, week)
        return
    if case == "foreign":
        page.url = "https://example.com/"
        with pytest.raises(PublicConnectorError, match=yandex_pay_module.HISTORY_READ_FAILED):
            connector.download_period(page, week)
        return
    if case == "unfiltered":
        with pytest.raises(PublicConnectorError, match=yandex_pay_module.FILTER_MISSING):
            connector.download_period(page, week)
        return
    if case == "redirect":
        page.url = connector.HISTORY_URL
    if case == "changed":
        page.evaluate.side_effect = [True, True]
        page.wait_for_timeout.side_effect = lambda delay: (
            setattr(page, "url", connector.TRANSACTIONS_URL) if delay != 1500 else None
        )
        with pytest.raises(PublicConnectorError, match=yandex_pay_module.FILTER_MISSING):
            connector.download_period(page, week)
        return
    monkeypatch.setattr(connector, "_read_period", Mock())
    connector.download_period(page, week)
    assert connector.journey.last == (
        "feed_history_fallback" if case == "redirect" else "feed_transactions"
    )


def test_older_yearless_date_below_range_stops_read(week: PullPlan) -> None:
    feed = _Feed(week.period)
    html = _view(("a", "March 5, 2024"), ("b", "February 28, 2024"), ("c", "February 27"))
    assert feed.observe(html, date(2024, 3, 6)) == "stop"
    assert [row.date[:10] for row in feed.result().rows] == ["2024-03-05"]


@pytest.mark.parametrize(
    "case", ["ready", "blocked", "login", "missing", "offline", "foreign", "create"]
)
def test_stalled_pin_session_probe(case: str, monkeypatch: pytest.MonkeyPatch) -> None:
    connector = ConnectorWithAnswer("0123")
    page = Mock(url="https://other.invalid/" if case == "foreign" else connector.HISTORY_URL)
    page.locator.return_value.count.side_effect = [int(case == "blocked")] * 5 + [
        int(case == "login")
    ] * 10
    page.locator.return_value.all_inner_texts.return_value = (
        [] if case == "missing" else ["Pay card"]
    )
    page.evaluate.return_value = "create" if case == "create" else "enter"
    if case == "offline":
        page.goto.side_effect = yandex_pay_module.PlaywrightError("offline")
    login = Mock(side_effect=yandex_pay_module.StalledPinError("stalled"))
    monkeypatch.setattr(connector, "_login", login)
    if case == "ready":
        connector.ensure_logged_in(page)
    else:
        with pytest.raises(PublicConnectorError, match="did not resend"):
            connector.ensure_logged_in(page)
    login.assert_called_once_with(page)
    assert not connector.messages
    if case in ("blocked", "foreign", "create"):
        page.goto.assert_not_called()
    else:
        page.goto.assert_called_once_with(connector.HISTORY_URL, wait_until="domcontentloaded")
    if case == "missing":
        assert page.wait_for_timeout.call_args_list == [call(300)] * 10


@pytest.mark.parametrize("case", ["confirmed", "changed", "alert", "filled", "stuck"])
def test_create_pin_reset_requires_a_fresh_answer(case: str) -> None:
    page = Mock(url=YandexPayConnector.HISTORY_URL)
    connector = ConnectorWithAnswer("0123")
    connector.session = {"cookies": [{"name": "fixture"}]}
    field = Mock()
    field.count.return_value = 1
    node = field.element_handle.return_value
    node.get_attribute.return_value = "none"
    node.is_visible.side_effect = lambda: node.type.call_count < 2 or case == "stuck"
    buttons = Mock()
    buttons.all_inner_texts.return_value = []

    def locate(selector: str) -> Mock:
        if selector.startswith("input["):
            return field
        if selector.startswith("button"):
            return buttons
        return Mock(count=lambda: int(case == "alert" and "aria-invalid" in selector))

    def evaluate(script: str) -> str | bool:
        if "field.closest" in script:
            return "create"
        return case != "filled" and not (case == "changed" and len(connector.messages) == 2)

    page.locator.side_effect = locate
    page.evaluate.side_effect = evaluate
    if case == "confirmed":
        assert connector.drive_pin_step(page)
        assert page.wait_for_timeout.call_args_list == [call(500)] * 7
    else:
        with pytest.raises(PublicConnectorError):
            connector.drive_pin_step(page)
    assert len(connector.messages) == (1 if case in ("alert", "filled") else 2)
    assert connector.messages[0].prompt == "Create a Yandex Pay PIN."
    if len(connector.messages) == 2:
        assert "Confirm" in connector.messages[1].prompt
    assert node.type.call_count == (2 if case in ("confirmed", "stuck") else 1)
    node.dispose.assert_called_once_with()


@pytest.mark.parametrize(
    "case", ["enter", "create", "rejected", "repeat", "different", "blocked", "invalid"]
)
def test_opt_in_pin_requires_authenticated_history(case: str) -> None:
    page = Mock(url=YandexPayConnector.HISTORY_URL)
    connector = ConnectorWithAnswer("remember:0123")
    connector.session = {"cookies": [{"name": "fixture"}]}
    if case not in ("create", "repeat", "different"):
        connector.session["pay_pin"] = "bad" if case == "invalid" else "0123"
    field = Mock()
    field.count.return_value = 1
    node = field.element_handle.return_value
    node.get_attribute.return_value = "none"
    node.is_visible.return_value = True
    buttons = Mock()
    buttons.all_inner_texts.return_value = []
    card = Mock()
    card.all_inner_texts.return_value = ["Pay card"]
    other = Mock()
    other.count.return_value = 0
    action = "create" if case in ("create", "repeat", "different") else "enter"

    def locate(selector: str) -> Mock:
        if selector.startswith("input[inputmode='none']:visible:") and action:
            return field
        if selector.startswith("button"):
            return buttons
        return {"main:visible button:visible": card}.get(selector, other)

    def typed(value: str, **_kwargs: int) -> None:
        nonlocal action
        assert value == "0123"
        if case == "rejected":
            node.is_visible.return_value = False
        elif action == "create" and case == "create":
            action = "confirm"
        elif action == "create" and case in ("repeat", "different") and node.type.call_count == 1:
            connector.answer = "0123" if case == "repeat" else "1234"
        else:
            action = ""

    node.type.side_effect = typed
    page.locator.side_effect = locate
    page.evaluate.side_effect = lambda script: (
        action if "field.closest" in script else case != "blocked"
    )
    if case in ("rejected", "different"):
        with pytest.raises(PublicConnectorError):
            connector.ensure_logged_in(page)
        assert "pay_pin" not in connector.session
    else:
        connector.ensure_logged_in(page)
        assert connector.session["pay_pin"] == "0123"
    assert node.type.call_count == (2 if case in ("create", "repeat") else 1)
    questions = {"enter": 0, "rejected": 0, "repeat": 2, "different": 2}
    assert len(connector.messages) == questions.get(case, 1)


@pytest.mark.parametrize("redirect", ["before", "during"])
def test_legacy_rejects_redirects(redirect: str) -> None:
    page = Page("retry" if redirect == "before" else "logged")
    connector = YandexPayConnector({})
    with (
        patch.object(
            connector, "_scroll_feed", side_effect=lambda tab: setattr(tab, "url", "about:blank")
        ),
        pytest.raises(PublicConnectorError, match=yandex_pay_module.LOGIN_FAILED),
    ):
        connector.download_and_parse(page, None)


def test_split_rejects_wallet_page_and_lost_history_filter() -> None:
    connector = yandex_pay_module.SplitConnector({})
    page = Page("logged")
    page.url = connector.TRANSACTIONS_URL
    assert not connector.account_filter_active(page)
    with (
        patch.object(
            connector, "_scroll_feed", side_effect=lambda tab: setattr(tab, "filter_active", False)
        ),
        pytest.raises(PublicConnectorError, match=yandex_pay_module.FILTER_MISSING),
    ):
        connector.download_and_parse(page, None)


@pytest.mark.parametrize("label", ["Split", "Сплит"])
def test_split_menu_uses_exact_labels(label: str) -> None:
    page = Mock(url=YandexPayConnector.HISTORY_URL)
    menu, option = Mock(), Mock()
    menu.and_.return_value = menu
    option.and_.return_value = option

    def locate(text: str, *, exact: bool) -> Mock | Locator:
        assert exact
        return {"All cards and accounts": menu, label: option}.get(text, Locator(present=False))

    page.get_by_text.side_effect = locate
    page.evaluate.side_effect = [False, True]
    yandex_pay_module.SplitConnector.select_account_filter(page)
    menu.first.click.assert_called_once_with(timeout=1_250)
    option.first.click.assert_called_once_with(timeout=2_500)
    page.get_by_text.assert_called_with(label, exact=True)


@pytest.mark.parametrize("connector", [YandexPayConnector, yandex_pay_module.SplitConnector])
def test_pin_checkpoint_requires_the_requested_product(connector: type[YandexPayConnector]) -> None:
    instance = connector({})
    page = Mock(url=connector.HISTORY_URL)
    controls = page.locator.return_value
    controls.count.return_value = 0
    for label in ["All cards and accounts", connector.OTHER_LABELS[0], connector.FILTER_LABELS[0]]:
        controls.all_inner_texts.return_value = [label]
        with (
            patch.object(instance, "_authenticate"),
            patch.object(instance, "_pending_pin", "0123"),
        ):
            instance.ensure_logged_in(page)
        expected = "0123" if label == connector.FILTER_LABELS[0] else None
        assert (instance.session or {}).get("pay_pin") == expected


def test_rejects_amount_outside_native_integer_range() -> None:
    with pytest.raises(ConnectorError, match="amount is missing"):
        parse_amount("92233720368547758.08 ₽")


def test_history_card_outside_paragraphs(week: PullPlan) -> None:
    html = _view(("one", "March 5, 2024"), ("old", "February 28, 2024"))
    page = FeedPage(html.replace("</a>", '<span aria-label="Visa ·· 0012"></span></a>'))
    batch = YandexPayConnector({}).download_period(page, week)
    assert batch.rows[0].card == "*0012"


@pytest.mark.parametrize("modal", ["other", "expected"])
def test_card_detail_requires_exact_modal_and_return(modal: str) -> None:
    page = Mock()
    start = YandexPayConnector.HISTORY_URL + "?filterId=test"
    page.url = start

    def evaluate(_script: str, target: str | None = None) -> str:
        if target:
            page.url = start + "&modal=" + modal
            return "opened"
        return "*1234"

    page.evaluate.side_effect = evaluate
    with pytest.raises(PublicConnectorError, match="could not read the history page"):
        _detail_card(page, "yandex_pay:history:test:expected")
    if modal == "other":
        page.keyboard.press.assert_not_called()
    else:
        page.keyboard.press.assert_called_once_with("Escape")


def test_busy_card_detail_does_not_retry_after_navigation() -> None:
    page = Mock(url=YandexPayConnector.HISTORY_URL)
    page.evaluate.return_value = "busy"
    page.wait_for_timeout.side_effect = lambda _: setattr(page, "url", "about:blank")

    with pytest.raises(PublicConnectorError, match=yandex_pay_module.HISTORY_READ_FAILED):
        _detail_card(page, "yandex_pay:history:test:expected")
    page.evaluate.assert_called_once()


@pytest.mark.parametrize(
    ("status", "stage"),
    [("busy", "pay_card_busy"), ("scope", "pay_card_scope"), ("links", "pay_card_link")],
)
def test_card_detail_diagnoses_skipped_link_without_dismissing_dialog(
    status: str, stage: str
) -> None:
    page = Mock(url=YandexPayConnector.HISTORY_URL)
    page.evaluate.return_value = status
    assert _detail_card(page, "yandex_pay:history:test:expected") == ("", stage)
    assert page.evaluate.call_count == (2 if status == "busy" else 1)
    page.keyboard.press.assert_not_called()


@pytest.mark.parametrize(
    ("value", "card", "stage"),
    [
        ("*1234", "*1234", "pay_card_found"),
        ("unmasked", "", "pay_card_missing"),
        ("no_source", "", "pay_card_no_source"),
        (None, "", "pay_card_no_dialog"),
    ],
)
def test_wait_for_card_maps_dialog_states_to_diagnostic_stages(
    value: str | None, card: str, stage: str
) -> None:
    before = YandexPayConnector.HISTORY_URL + "?filterId=test"
    page = Mock(url=before + "&modal=expected")
    page.evaluate.return_value = value
    ref = "yandex_pay:history:test:expected"
    assert _wait_for_card(page, before, ref) == (card, stage)
    if card:
        page.wait_for_timeout.assert_called_once()
    else:
        assert page.wait_for_timeout.call_count == _CARD_POLL_ATTEMPTS


@pytest.mark.parametrize("saved", [True, False])
def test_desktop_pin_panel_remembers_or_reuses_pin(*, saved: bool) -> None:
    page = Mock(url=YandexPayConnector.HISTORY_URL)
    connector = ConnectorWithAnswer("remember:0123")
    connector.session = {"pay_pin": "0123"} if saved else {}
    field = Mock()
    field.count.return_value = 1
    field.all_inner_texts.return_value = ["Enter your PIN"]
    other = Mock()
    other.count.return_value = 0
    page.locator.side_effect = lambda selector: (
        field if selector.startswith(YandexPayConnector.PIN_PANEL) else other
    )
    page.evaluate.side_effect = lambda script: "enter" if "field.closest" in script else True
    assert connector.drive_pin_step(page)
    assert len(connector.messages) == (0 if saved else 1)
    field.press_sequentially.assert_called_once_with("0123", delay=100, timeout=5000)
    assert "pay_pin" not in connector.session
    other.all_inner_texts.return_value = [connector.FILTER_LABELS[0]]
    with patch.object(connector, "_authenticate"):
        connector.ensure_logged_in(page)
    assert connector.session["pay_pin"] == "0123"


def test_desktop_pin_panel_records_created_pin_for_confirmation() -> None:
    page = Mock(url=YandexPayConnector.HISTORY_URL)
    connector = ConnectorWithAnswer("0347")
    field = Mock()
    field.count.return_value = 1
    field.all_inner_texts.return_value = ["Create your PIN"]
    other = Mock()
    other.count.return_value = 0
    page.locator.side_effect = lambda selector: (
        field if selector.startswith(YandexPayConnector.PIN_PANEL) else other
    )
    page.evaluate.side_effect = lambda script: "create" if "field.closest" in script else True
    assert connector.drive_pin_step(page)
    assert connector.messages == [ConnectorChallenge(kind="pin", prompt=PIN_CREATE, code_length=4)]
    assert connector.journey.last == "pin"
    field.press_sequentially.assert_called_once_with("0347", delay=100, timeout=5000)
