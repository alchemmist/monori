# Copyright (c) 2026
"""
Unit tests for the T-Bank Playwright connector's flow logic.

The real browser is replaced by a scripted fake page/context, so the login
sequence, selectors, quick-login-code handling, statement download and the
encrypted-profile round-trip are all exercised without Chromium or the bank.
"""

import base64
import io
import logging
import pathlib
import sys
import tarfile
import threading
import types
from collections import Counter
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from types import TracebackType
from typing import ClassVar, Literal, Self, override
from urllib.parse import parse_qs, urlsplit

import pytest

from monori.common import JsonObject
from monori.server.app.connectors import playwright as playwright_mod
from monori.server.app.connectors import tbank_feed, tbank_login
from monori.server.app.connectors import tbank_playwright as tbank_mod
from monori.server.app.connectors.base import (
    ConnectorChallenge,
    ConnectorError,
    PublicConnectorError,
    SmsRequiredError,
    SyncResult,
    SyncRow,
    get_connector_class,
)
from monori.server.app.connectors.fake import FIXTURE_ROWS, _rows
from monori.server.app.connectors.periods import PullPlan, SyncCapabilities, SyncPeriod
from monori.server.app.connectors.playwright import Locator
from monori.server.app.connectors.tbank_archive import _merge, _profile
from monori.server.app.connectors.tbank_feed import INITIAL_POLLS, POLL_MS
from monori.server.app.connectors.tbank_playwright import TBankPlaywrightConnector as TBankConnector
from monori.server.app.connectors.tbank_playwright import _attach_statement_links
from monori.server.app.importer import tx_hash

STATEMENT = (
    "05.01.2026 10:00:00\t05.01.2026\t*1\tOK\t-100,00\tRUB\t-100,00\tRUB\t\tSuper\t5411\t"
    "Lenta\t0\t0\t-100,00\n"
    "06.01.2026 11:00:00\t06.01.2026\t*1\tOK\t-200,00\tRUB\t-200,00\tRUB\t\tSuper\t5411\t"
    "Okey\t0\t0\t-200,00\n"
)

CREDS: JsonObject = {"phone": "+70000000000", "password": "pw", "code": "1234"}


@dataclass(frozen=True)
class PageEvent:
    kind: str
    argument: str | int
    value: str | None = None


class FakeLocator:
    def __init__(
        self,
        page: "FakePage",
        *,
        present: bool,
        on_click: Callable[[], None] | None = None,
    ) -> None:
        self.page = page
        self._present = present
        self._on_click = on_click

    @property
    def first(self) -> Self:
        return self

    def count(self) -> int:
        return 1 if self._present else 0

    def wait_for(self, *, state: Literal["visible"], timeout: int) -> None:
        self.page.log.append(PageEvent("ready", timeout, state))
        if not self._present:
            msg = "Export unavailable"
            raise tbank_mod.PlaywrightTimeoutError(msg)

    def click(self, timeout: int | None = None) -> None:
        if timeout is None:
            msg = "connector clicks must have a timeout"
            raise AssertionError(msg)

        if not self._present:
            msg = "locator not present"
            raise tbank_mod.PlaywrightTimeoutError(msg)
        if self._on_click:
            self._on_click()


class FakeKeyboard:
    def __init__(self, page: "FakePage") -> None:
        self.page = page

    def type(self, text: str) -> None:
        self.page.log.append(PageEvent("type", text))

        self.page.last_code = text
        if self.page.stage in self.page.PIN_STAGES:
            self.page.advance()


class FakeElement:
    def __init__(self, text: str) -> None:
        self._text = text

    def inner_text(self) -> str:
        return self._text


class FakeDownload:
    def __init__(self, text: str | bytes) -> None:
        self._text = text

    def save_as(self, path: str) -> None:
        if isinstance(self._text, bytes):
            pathlib.Path(path).write_bytes(self._text)
        else:
            pathlib.Path(path).write_text(self._text, encoding="utf-8")


class FakeDownloadExpectation:
    def __init__(self, page: "FakePage") -> None:
        self.page = page

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        _exc_type: type[BaseException] | None,
        _exc_value: BaseException | None,
        _traceback: TracebackType | None,
    ) -> Literal[False]:
        return False

    @property
    def value(self) -> FakeDownload:
        if not self.page.download_triggered:
            msg = "no download happened"
            raise RuntimeError(msg)
        return FakeDownload(self.page.csv)


class FakePage:
    """
    A scripted stand-in for a Playwright page driving the id.tbank.ru SSO.

    ``stage`` is the current step: phone → password → sms → setcode → in for a
    fresh login, ``quickcode`` for a trusted-device quick login, and in/ops/
    export_open for the post-login statement download. The SMS step is a single
    ``otp-input`` (auto-submits); the 4-box pin widget backs only the
    quick-login/set-code screens.
    """

    TITLES: ClassVar[dict[str, str]] = {
        "phone": "Sign in to T-Bank",
        "password": "Enter password",
        "sms": "Enter code",
        "setcode": TBankConnector.TITLE_SET_CODE,
        "quickcode": "Enter code",
    }
    PIN_STAGES = ("setcode", "quickcode")

    def __init__(
        self,
        *,
        scenario: str = "fresh",
        export_label: str = "CSV",
        csv_hook: bool = True,
        csv: str | bytes = STATEMENT,
        wrong_codes: set[str] | None = None,
    ) -> None:
        self.scenario = scenario
        self.export_label = export_label

        self.csv_hook = csv_hook
        self.csv = csv
        self.wrong_codes = wrong_codes or set()
        self.last_code: str | None = None
        self.url = ""
        self.log: list[PageEvent] = []
        self.keyboard = FakeKeyboard(self)
        self.download_triggered = False
        self.screenshots: list[tuple[str, bool]] = []
        self.load_timeout: int | None = None
        self.download_timeout: int | None = None
        self.launch_options: tuple[str, bool, str, bool, list[str]] | None = None
        self.nav_timeout: int | None = None
        self.action_timeout: int | None = None
        self.stage = {"logged_in": "in", "quick": "quickcode"}.get(scenario, "start")

    def set_default_navigation_timeout(self, ms: int) -> None:
        self.nav_timeout = ms

    def set_default_timeout(self, ms: int) -> None:
        self.action_timeout = ms

    def goto(self, url: str, wait_until: str | None = None) -> None:
        self.log.append(PageEvent("goto", url, wait_until))
        if url == TBankConnector.URL_HOME:
            if self.scenario == "logged_in" or self.stage == "in":
                self.stage, self.url = "in", TBankConnector.URL_HOME
            elif self.scenario == "quick":
                self.stage, self.url = "quickcode", TBankConnector.URL_LOGIN
            else:
                self.stage, self.url = "phone", TBankConnector.URL_LOGIN
        elif url == TBankConnector.URL_LOGIN:
            self.stage = "quickcode" if self.scenario == "quick" else "phone"
            self.url = TBankConnector.URL_LOGIN
        elif url.partition("?")[0] in (
            TBankConnector.URL_OPERATIONS,
            TBankConnector.URL_OPERATIONS + "feed/",
        ):
            self.stage, self.url = "ops", url

    def evaluate(self, _script: str) -> list[dict[str, str]]:
        return []

    def wait_for_timeout(self, ms: int) -> None:
        self.log.append(PageEvent("wait", ms))

    def wait_for_load_state(self, state: str, timeout: int | None = None) -> None:
        self.load_timeout = timeout
        self.log.append(PageEvent("load_state", state))

    def fill(self, selector: str, value: str) -> None:
        self.log.append(PageEvent("fill", selector, value))
        if selector == TBankConnector.SEL_OTP and self.stage == "sms":
            self.last_code = value
            self.advance()

    def query_selector(self, selector: str) -> FakeElement | None:
        self.log.append(PageEvent("query", selector))
        if (
            (selector == TBankConnector.SEL_PHONE and self.stage == "phone")
            or (selector == TBankConnector.SEL_CREDENTIAL_FIELD and self.stage == "password")
            or (selector == TBankConnector.SEL_OTP and self.stage == "sms")
            or (selector == TBankConnector.SEL_PIN and self.stage in self.PIN_STAGES)
        ):
            return FakeElement("")
        if selector == TBankConnector.SEL_FORM_TITLE and self.stage in self.TITLES:
            return FakeElement(self.TITLES[self.stage])
        return None

    def get_by_text(self, text: str, *, exact: bool = False) -> FakeLocator:
        matches_label = text == self.export_label if exact else text in self.export_label
        present = self.stage == "export_open" and not self.csv_hook and matches_label

        def on_click() -> None:
            if self.stage == "export_open":
                self.download_triggered = True

        return FakeLocator(self, present=present, on_click=on_click)

    def advance(self) -> None:
        if self.stage == "phone":
            self.stage = "password"
        elif self.stage == "password":
            self.stage = "sms"
        elif self.stage == "sms":
            self.stage = "sms" if self.last_code in self.wrong_codes else "setcode"
        elif self.stage in ("setcode", "quickcode"):
            self.stage, self.url = "in", TBankConnector.URL_HOME

    def _advance(self) -> None:
        self.advance()

    def locator(self, selector: str) -> FakeLocator:
        present = False
        on_click = None
        if (selector == TBankConnector.SEL_PHONE and self.stage == "phone") or (
            selector == TBankConnector.SEL_PIN and self.stage in self.PIN_STAGES
        ):
            present = True
        elif selector == TBankConnector.SEL_SUBMIT and self.stage in (
            *self.PIN_STAGES,
            "phone",
            "password",
        ):
            present = True

            if self.stage in ("phone", "password"):
                on_click = self.advance
        elif (
            selector in (TBankConnector.SEL_EXPORT_TRIGGER, TBankConnector.SEL_EXPORT_READY)
            and self.stage == "ops"
        ):
            present = True

            def on_click() -> None:
                self.stage = "export_open"

        elif (
            selector == TBankConnector.SEL_EXPORT_CSV
            and self.stage == "export_open"
            and self.csv_hook
        ):
            present = True

            def on_click() -> None:
                self.download_triggered = True

        return FakeLocator(self, present=present, on_click=on_click)

    def expect_download(self, timeout: int | None = None) -> FakeDownloadExpectation:
        self.download_timeout = timeout
        return FakeDownloadExpectation(self)

    def screenshot(self, *, path: str, full_page: bool = False) -> bytes:
        self.screenshots.append((path, full_page))
        return b""

    def content(self) -> str:
        return "<html></html>"


def _connector(
    creds: JsonObject | None = None,
    session: JsonObject | None = None,
) -> TBankConnector:
    return TBankConnector(creds if creds is not None else dict(CREDS), session)


def test_headless_default_and_headed_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MONORI_CONNECTOR_HEADED", raising=False)
    assert TBankConnector.headless() is True
    monkeypatch.setenv("MONORI_CONNECTOR_HEADED", "1")
    assert TBankConnector.headless() is False


def test_debug_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MONORI_CONNECTOR_DEBUG", raising=False)
    assert TBankConnector.debug_on() is False
    monkeypatch.setenv("MONORI_CONNECTOR_DEBUG", "1")
    assert TBankConnector.debug_on() is True


def test_is_logged_in_is_true_only_on_mybank() -> None:
    c = _connector()
    page = FakePage(scenario="logged_in")
    page.stage, page.url = "in", TBankConnector.URL_HOME
    assert c.is_logged_in(page) is True

    page.url = TBankConnector.URL_LOGIN
    assert c.is_logged_in(page) is False


def test_is_logged_in_false_when_a_code_prompt_is_reparked_over_mybank() -> None:
    c = _connector()
    page = FakePage(scenario="fresh")

    page.stage, page.url = "setcode", TBankConnector.URL_HOME
    assert c.is_logged_in(page) is False


def test_form_title_reads_heading_or_empty() -> None:
    c = _connector()
    page = FakePage(scenario="fresh")
    page.stage = "password"
    assert c.form_title(page) == "Enter password"
    page.stage = "in"
    assert c.form_title(page) == ""


def test_click_export_format_uses_stable_hook() -> None:
    c = _connector()
    page = FakePage(csv_hook=True)
    page.stage = "export_open"
    assert c.click_export_format(page) is True
    assert page.download_triggered is True


def test_click_export_format_falls_back_to_label() -> None:
    c = _connector()

    page = FakePage(csv_hook=False, export_label="Download CSV")
    page.stage = "export_open"
    assert c.click_export_format(page) is True
    assert page.download_triggered is True


def test_click_export_format_none_present() -> None:
    c = _connector()
    page = FakePage(csv_hook=False, export_label="nope")
    page.stage = "export_open"
    assert c.click_export_format(page) is False
    assert page.download_triggered is False


def test_already_logged_in_skips_login() -> None:
    c = _connector()
    page = FakePage(scenario="logged_in")
    c.ensure_logged_in(page)

    assert not any(
        event.kind == "goto" and event.argument == TBankConnector.URL_LOGIN for event in page.log
    )
    assert not any(event.kind == "fill" for event in page.log)


def test_login_waits_for_existing_auth_redirect() -> None:
    class RedirectingPage(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            self.log.append(PageEvent("goto", url, wait_until))
            if url == TBankConnector.URL_HOME and self.stage == "start":
                self.stage = "redirecting"
                self.url = "https://www.tbank.ru/auth/login/?redirectTo=%2Fmybank%2F"
                return
            if url == TBankConnector.URL_LOGIN:
                message = "competing login navigation"
                raise RuntimeError(message)
            super().goto(url, wait_until)

        @override
        def wait_for_timeout(self, ms: int) -> None:
            super().wait_for_timeout(ms)
            if self.stage == "redirecting" and ms == TBankConnector.STEP_PAUSE_MS:
                self.stage = "phone"
                self.url = "https://id.tbank.ru/auth/step?cid=test"

    connector = _connector()
    connector.to_worker.put(("sms", "9999"))
    page = RedirectingPage()

    connector.ensure_logged_in(page)

    assert connector.is_logged_in(page) is True
    assert not any(
        event.kind == "goto" and event.argument == TBankConnector.URL_LOGIN for event in page.log
    )


def test_login_fails_when_auth_expires_while_waiting_for_sms(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector = _connector()
    page = FakePage()

    def receive_sms(_message: str) -> str:
        page.stage = "error"
        page.url = "https://id.tbank.ru/auth/error?cid=test"
        return "9999"

    monkeypatch.setattr(connector, "ask_sms", receive_sms)

    with pytest.raises(ConnectorError, match="login session expired"):
        connector.ensure_logged_in(page)

    assert not any(
        event.kind == "fill" and event.argument == TBankConnector.SEL_OTP for event in page.log
    )


def test_quick_login_uses_stored_code() -> None:
    c = _connector()
    page = FakePage(scenario="quick")
    c.ensure_logged_in(page)
    assert PageEvent("type", "1234") in page.log

    assert not any(event.kind == "fill" for event in page.log)


def test_full_login_enters_phone_password_otp_then_sets_code() -> None:
    c = _connector()
    c.to_worker.put(("sms", "9999"))
    page = FakePage(scenario="fresh")
    c.ensure_logged_in(page)
    fills = [event for event in page.log if event.kind == "fill"]
    assert PageEvent("fill", TBankConnector.SEL_PHONE, "+70000000000") in fills
    assert PageEvent("fill", TBankConnector.SEL_CREDENTIAL_FIELD, "pw") in fills

    assert PageEvent("fill", TBankConnector.SEL_OTP, "9999") in fills
    assert [event.argument for event in page.log if event.kind == "type"] == ["1234"]
    assert c.is_logged_in(page) is True


def test_wrong_otp_reprompts_with_rejection_message() -> None:
    c = _connector()
    c.to_worker.put(("sms", "1111"))
    c.to_worker.put(("sms", "2222"))
    page = FakePage(scenario="fresh", wrong_codes={"1111"})
    c.ensure_logged_in(page)
    otp_fills = [
        event.value
        for event in page.log
        if event.kind == "fill" and event.argument == TBankConnector.SEL_OTP
    ]
    assert "1111" in otp_fills
    assert "2222" in otp_fills
    messages: list[str] = []
    while not c.from_worker.empty():
        kind, payload = c.from_worker.get()
        if kind == "sms_required":
            assert isinstance(payload, ConnectorChallenge)
            messages.append(payload.prompt)
    assert messages == [
        "enter the code sent by the bank",
        "the bank rejected the code — check it and try again",
    ]


class _BlockedPage(FakePage):
    """
    The bank shows its 'Access blocked' popup over the phone screen —.

    the driver must fail fast with that message, not loop re-entering the phone.
    """

    @override
    def query_selector(self, selector: str) -> FakeElement | None:
        if selector == TBankConnector.SEL_ACCESS_DENIED:
            return FakeElement("")
        if selector == TBankConnector.SEL_ACCESS_DENIED_TITLE:
            return FakeElement("Access blocked")
        if selector == TBankConnector.SEL_ACCESS_DENIED_DESC:
            return FakeElement("Try again later")
        return super().query_selector(selector)


def test_access_denied_popup_fails_fast_without_bank_text() -> None:
    c = _connector()
    page = _BlockedPage(scenario="fresh")
    with pytest.raises(
        PublicConnectorError,
        match=r"^T-Bank blocked sign-in\. Check access in the bank app before retrying\.$",
    ):
        c.ensure_logged_in(page)
    assert c.journey.last == "access_blocked"

    assert not any(event.kind == "fill" for event in page.log)


class _SubmitClickPage:
    """
    A page whose submit-button click raises a chosen error — used to check.

    that _submit swallows a missing-button timeout but surfaces a real failure.
    """

    def __init__(self, error: Exception) -> None:
        self._error = error

    def locator(self, selector: str) -> Locator:
        assert selector == TBankConnector.SEL_SUBMIT
        error = self._error

        class L:
            @property
            def first(self) -> Self:
                return self

            def click(self, timeout: int | None = None) -> None:
                assert timeout == 5_000
                raise error

        return L()


def test_submit_skips_missing_button_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeTimeoutError(Exception):
        pass

    monkeypatch.setattr(tbank_login, "PlaywrightTimeoutError", FakeTimeoutError)

    _connector().submit(_SubmitClickPage(FakeTimeoutError("no submit button")))


def test_submit_propagates_real_click_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeTimeoutError(Exception):
        pass

    monkeypatch.setattr(tbank_login, "PlaywrightTimeoutError", FakeTimeoutError)

    with pytest.raises(RuntimeError, match="click intercepted"):
        _connector().submit(_SubmitClickPage(RuntimeError("click intercepted")))


def test_operations_url_scopes_to_account_when_set() -> None:
    c = _connector({**CREDS, "account": "5858870594"})
    assert c.operations_url() == TBankConnector.URL_OPERATIONS + "?account=5858870594"


def test_operations_url_defaults_to_all_feed_when_account_absent_or_blank() -> None:
    assert _connector(dict(CREDS)).operations_url() == TBankConnector.URL_OPERATIONS
    assert _connector({**CREDS, "account": ""}).operations_url() == TBankConnector.URL_OPERATIONS

    assert _connector({**CREDS, "account": "   "}).operations_url() == TBankConnector.URL_OPERATIONS
    assert _connector({**CREDS, "account": None}).operations_url() == TBankConnector.URL_OPERATIONS


def test_operations_url_encodes_the_account() -> None:
    c = _connector({**CREDS, "account": "a b&x"})
    assert c.operations_url() == TBankConnector.URL_OPERATIONS + "?account=a%20b%26x"


def test_download_and_parse_returns_rows() -> None:
    c = _connector()
    page = FakePage(scenario="logged_in", export_label="CSV")
    page.stage = "in"
    rows = c.download_and_parse(page, None)
    assert [row.description for row in rows] == ["Lenta", "Okey"]


def test_download_waits_for_the_account_feed_to_settle_before_export() -> None:

    c = _connector()
    page = FakePage(scenario="logged_in", export_label="CSV")
    page.stage = "in"
    c.download_and_parse(page, None)
    assert [event for event in page.log if event.kind == "goto"] == [
        PageEvent("goto", TBankConnector.URL_OPERATIONS, "domcontentloaded"),
        PageEvent("goto", TBankConnector.URL_OPERATIONS + "feed/", "domcontentloaded"),
        PageEvent("goto", TBankConnector.URL_OPERATIONS, "domcontentloaded"),
    ]
    settled = [event for event in page.log if event.kind == "load_state"]
    assert settled == [PageEvent("load_state", "networkidle")]
    assert page.load_timeout == TBankConnector.LOGIN_TIMEOUT_MS
    assert page.download_timeout == TBankConnector.LOGIN_TIMEOUT_MS


def test_download_without_export_option_raises() -> None:
    c = _connector()

    page = FakePage(scenario="logged_in", csv_hook=False, export_label="missing")
    page.stage = "in"
    with pytest.raises(ConnectorError):
        c.download_and_parse(page, None)


def test_ask_sms_returns_code_and_signals() -> None:
    c = _connector()
    c.to_worker.put(("sms", "4321"))
    assert c.ask_sms() == "4321"
    assert c.from_worker.get()[0] == "sms_required"


def test_ask_sms_cancel_aborts() -> None:
    c = _connector()
    c.to_worker.put(("cancel", None))
    with pytest.raises(ConnectorError):
        c.ask_sms()


def test_await_worker_dispatch() -> None:
    c = _connector()
    from_worker = c.from_worker
    await_worker = c.await_worker

    from_worker.put(("error", "boom"))
    with pytest.raises(ConnectorError):
        await_worker()
    from_worker.put(("sms_required", ConnectorChallenge(kind="code", prompt="x")))
    with pytest.raises(SmsRequiredError):
        await_worker()

    sentinel = SyncResult([])
    from_worker.put(("result", sentinel))
    assert await_worker() is sentinel


def test_resume_sync_without_worker_errors() -> None:
    c = _connector()
    with pytest.raises(ConnectorError):
        c.resume_sync("0000")


def test_close_without_worker_is_noop() -> None:
    _connector().close()


def test_profile_archive_restore_roundtrip(tmp_path: Path) -> None:
    src = tmp_path / "profile"
    (src / "Default").mkdir(parents=True)
    (src / "Default" / "Cookies").write_text("secret-cookie")
    c = _connector()
    blob = c.archive_profile(str(src))
    assert isinstance(blob, str)

    dst = tmp_path / "restored"
    dst.mkdir()
    restored = _connector(session={"profile": blob})
    restored.restore_profile(str(dst))
    assert (dst / "Default" / "Cookies").read_text() == "secret-cookie"


def test_restore_profile_without_session_is_noop(tmp_path: Path) -> None:
    dst = tmp_path / "empty"
    dst.mkdir()
    _connector(session=None).restore_profile(str(dst))
    assert list(dst.iterdir()) == []


def test_prune_cache_drops_junk_dirs(tmp_path: Path) -> None:
    root = tmp_path / "p"
    (root / "Default" / "Cache").mkdir(parents=True)
    (root / "Default" / "Cache" / "x").write_text("junk")
    (root / "GPUCache").mkdir()
    (root / "Default" / "Local Storage").mkdir(parents=True)
    TBankConnector.prune_cache(str(root))
    assert not (root / "Default" / "Cache").exists()
    assert not (root / "GPUCache").exists()
    assert (root / "Default" / "Local Storage").exists()


def test_archive_excludes_cache(tmp_path: Path) -> None:
    src = tmp_path / "profile"
    (src / "Cache").mkdir(parents=True)
    (src / "Cache" / "big").write_text("x" * 100)
    (src / "keep.txt").write_text("keep")
    blob = _connector().archive_profile(str(src))
    with tarfile.open(fileobj=io.BytesIO(base64.b64decode(blob)), mode="r:gz") as tar:
        names = tar.getnames()
    assert any(n.endswith("keep.txt") for n in names)
    assert not any("Cache" in n for n in names)


def _install_fake_playwright(monkeypatch: pytest.MonkeyPatch, page: FakePage) -> None:
    class FakeContext:
        def cookies(self) -> list[JsonObject]:
            return []

        def __init__(self) -> None:
            self.pages = [page]

        def new_page(self) -> FakePage:
            return page

        def close(self) -> None:
            pass

    class FakeChromium:
        def launch_persistent_context(
            self,
            work_dir: str,
            *,
            headless: bool,
            user_agent: str,
            accept_downloads: bool,
            args: list[str],
        ) -> FakeContext:
            page.launch_options = (work_dir, headless, user_agent, accept_downloads, args)
            return FakeContext()

    class FakeP:
        chromium = FakeChromium()

    class FakeCtxMgr:
        def __enter__(self) -> FakeP:
            return FakeP()

        def __exit__(
            self,
            _exc_type: type[BaseException] | None,
            _exc_value: BaseException | None,
            _traceback: TracebackType | None,
        ) -> Literal[False]:
            return False

    module = types.ModuleType("playwright.sync_api")
    module.__dict__["sync_playwright"] = FakeCtxMgr
    monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", module)


def test_run_two_phase_produces_rows_and_session(monkeypatch: pytest.MonkeyPatch) -> None:
    page = FakePage(scenario="fresh", export_label="CSV")
    _install_fake_playwright(monkeypatch, page)
    c = _connector()
    with pytest.raises(SmsRequiredError):
        c.sync()
    result = c.resume_sync("5555")
    assert [row.description for row in result.rows] == ["Lenta", "Okey"]
    assert isinstance(result.session, dict)
    assert "profile" in result.session

    assert page.nav_timeout == TBankConnector.LOGIN_TIMEOUT_MS
    assert page.action_timeout == TBankConnector.LOGIN_TIMEOUT_MS
    assert page.launch_options is not None
    work_dir, headless, user_agent, accept_downloads, args = page.launch_options
    assert pathlib.Path(work_dir).name.startswith("tbank-profile-")
    assert headless is True
    assert user_agent == playwright_mod.USER_AGENT
    assert accept_downloads is True
    assert "--disk-cache-size=1" in args


def test_download_and_parse_accepts_utf16_statement() -> None:
    page = FakePage(scenario="logged_in", csv=STATEMENT.encode("utf-16"))

    rows = _connector().download_and_parse(page, None)

    assert [row.description for row in rows] == ["Lenta", "Okey"]


def test_download_and_parse_rejects_invalid_statement() -> None:
    page = FakePage(scenario="logged_in", csv="garbage line\n")

    with pytest.raises(
        ConnectorError,
        match=r"could not be parsed.*expected >=12 columns, got 1: 1",
    ):
        _connector().download_and_parse(page, None)


def test_download_and_parse_reports_header_without_transaction_data() -> None:
    text = (
        "Account;Operation date;Payment amount;Description;Extra;A;B;C;D;E;F;G\n"
        "ref;05.07.2026;-20,00;Secret merchant;0;0;0;0;0;0;0;0\n"
    )
    page = FakePage(scenario="logged_in", csv=text)

    with pytest.raises(ConnectorError) as caught:
        _connector().download_and_parse(page, None)

    message = str(caught.value)
    assert "Columns: Account | Operation date | Payment amount | Description" in message
    assert "Secret merchant" not in message


def test_download_and_parse_rejects_empty_statement() -> None:
    header = (
        "Operation date;Payment date;Card number;Status;Operation amount;"
        "Transaction currency;Payment amount;Payment currency;Cashback;"
        "Category;MCC;Description\n"
    )
    page = FakePage(scenario="logged_in", csv=header)

    with pytest.raises(ConnectorError, match="returned an empty statement"):
        _connector().download_and_parse(page, None)


def test_run_missing_playwright_reports_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    c = _connector()
    with pytest.raises(ConnectorError) as e:
        c.sync()
    assert "playwright" in str(e.value).lower()


def test_run_playwright_error_reports_connector_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakePlaywrightError(Exception):
        pass

    class AbortedPage(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            message = "Page.goto: net::ERR_ABORTED"
            raise FakePlaywrightError(message)

    monkeypatch.setattr(playwright_mod, "PlaywrightError", FakePlaywrightError)
    _install_fake_playwright(monkeypatch, AbortedPage())
    connector = _connector()
    errors: list[ConnectorError] = []
    finished = threading.Event()

    def run() -> None:
        try:
            connector.sync()
        except ConnectorError as error:
            errors.append(error)
        finally:
            finished.set()

    threading.Thread(target=run, daemon=True).start()

    assert finished.wait(1), "connector remained blocked after its worker failed"
    assert len(errors) == 1
    assert "net::ERR_ABORTED" in str(errors[0])


def test_run_worker_without_message_reports_connector_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(TBankConnector, "_run", lambda _self, _since: None)

    with pytest.raises(ConnectorError, match="worker stopped without a result"):
        _connector().sync()


def test_shot_writes_when_debug_on(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MONORI_CONNECTOR_DEBUG", "1")
    monkeypatch.chdir(tmp_path)
    page = FakePage(scenario="logged_in")
    TBankConnector.shot(page, "step")
    assert page.screenshots
    screenshot_path, full_page = page.screenshots[0]
    assert screenshot_path.endswith("tbank-step.png")
    assert full_page is True
    assert (tmp_path / "data" / "tbank-step.html").exists()


def test_fake_connector_rows_are_fresh_copies() -> None:
    rows = _rows()
    assert len(rows) == len(FIXTURE_ROWS) == 2
    assert [row.description for row in rows] == ["Lenta", "Salary"]
    assert rows[0] is not FIXTURE_ROWS[0]


def test_get_connector_class_lookup_and_unknown() -> None:
    assert get_connector_class("fake", "fake").__name__ == "FakeConnector"
    with pytest.raises(ConnectorError):
        get_connector_class("nope", "nope")


RANGE_HEADER = (
    "Operation date;Payment date;Card number;Status;Operation amount;"
    "Transaction currency;Payment amount;Payment currency;Cashback;Category;MCC;Description\n"
)
DEBIT = "29.02.2024 00:00:00;01.03.2024;*1;OK;-2,00;RUB;-2,00;RUB;;Food;5411;Cafe\n"
CREDIT = "29.02.2024 23:59:59;01.03.2024;*1;OK;5,00;RUB;5,00;RUB;;Other;0000;Refund\n"
SNAPSHOT = datetime(2024, 3, 1, 10, 16, 23, 456789, tzinfo=UTC)
LEAP_DAY = SyncPeriod(start=date(2024, 2, 29), end=date(2024, 2, 29))


@pytest.fixture
def pilot(monkeypatch: pytest.MonkeyPatch) -> SyncCapabilities:
    monkeypatch.setenv("MONORI_TBANK_RANGE_PILOT", "1")
    monkeypatch.delenv("MONORI_CONNECTOR_DEBUG", raising=False)
    monkeypatch.delenv("MONORI_CONNECTOR_HEADED", raising=False)
    caps = tbank_mod.range_pilot_capabilities()
    assert caps is not None
    monkeypatch.setattr(TBankConnector, "capabilities", caps)
    return caps


def test_pilot_is_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MONORI_TBANK_RANGE_PILOT", raising=False)
    assert tbank_mod.range_pilot_capabilities() is None


def test_range_url_includes_whole_local_day_and_only_selected_account(
    pilot: SyncCapabilities,
) -> None:
    connector = TBankConnector({**CREDS, "account": "other"}, account_ref="a b&x")
    plan = PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
    start = int(datetime(2024, 2, 28, 21, tzinfo=UTC).timestamp()) * 1000
    end = int(datetime(2024, 2, 29, 21, tzinfo=UTC).timestamp()) * 1000 - 1
    assert (
        connector.operations_url(plan)
        == TBankConnector.URL_OPERATIONS + f"?account=a%20b%26x&rangeStart={start}&rangeEnd={end}"
    )
    with pytest.raises(
        ConnectorError, match=r"^T-Bank period export requires an account and a finite start$"
    ):
        _connector({**CREDS, "account": "legacy"}).operations_url(plan)


def test_adjacent_windows_have_no_gap(pilot: SyncCapabilities) -> None:
    connector = TBankConnector(CREDS, account_ref="test")
    left = PullPlan.resolve(
        SyncPeriod(start=date(2023, 12, 25), end=date(2023, 12, 31)), SNAPSHOT, pilot
    )
    right = PullPlan.resolve(
        SyncPeriod(start=date(2024, 1, 1), end=date(2024, 1, 31)), SNAPSHOT, pilot
    )
    previous = parse_qs(urlsplit(connector.operations_url(left)).query)
    following = parse_qs(urlsplit(connector.operations_url(right)).query)
    assert int(previous["rangeEnd"][0]) + 1 == int(following["rangeStart"][0])


def test_period_survives_otp_and_clips_today_at_snapshot(
    pilot: SyncCapabilities, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = FakePage(csv=(RANGE_HEADER + DEBIT + CREDIT).encode("utf-16"))
    _install_fake_playwright(monkeypatch, page)
    plan = PullPlan.resolve("last_7_days", SNAPSHOT, pilot)
    connector = TBankConnector(CREDS, account_ref="test")
    with pytest.raises(SmsRequiredError):
        connector.pull(plan, plan.period)
    with pytest.raises(ConnectorError, match="Unexpected browser"):
        connector.resume_pull(PullPlan.resolve("last_month", SNAPSHOT, pilot), "wrong")
    batch = connector.resume_pull(plan, "0000")
    assert [row.amount for row in batch.rows] == [-200, 500]
    assert batch.status == "partial"
    assert batch.verified is None
    assert connector.session
    assert "profile" in connector.session
    assert parse_qs(urlsplit(page.url).query) == {
        "account": ["test"],
        "rangeStart": [str(int(datetime(2024, 2, 23, 21, tzinfo=UTC).timestamp()) * 1000)],
        "rangeEnd": [str(int(SNAPSHOT.timestamp()) * 1000 + 456)],
    }
    assert page.log[-1] == PageEvent("ready", TBankConnector.LOGIN_TIMEOUT_MS, "visible")
    assert page.download_triggered


@pytest.mark.parametrize("delimiter", ["\t", ",", ";"])
def test_range_export_delimiters_preserve_amounts_and_descriptions(
    pilot: SyncCapabilities, delimiter: str
) -> None:
    text = (RANGE_HEADER + DEBIT + CREDIT).replace(",00", ".00").replace(";", delimiter)
    page = FakePage(scenario="logged_in", csv=text)
    batch = TBankConnector(CREDS, account_ref="test").download_period(
        page, PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
    )
    assert [(row.amount, row.description) for row in batch.rows] == [
        (-200, "Cafe"),
        (500, "Refund"),
    ]
    assert batch.status == "partial"


def test_range_filters_by_operation_day_without_collapsing_ties(
    pilot: SyncCapabilities, caplog: pytest.LogCaptureFixture
) -> None:
    text = (
        RANGE_HEADER
        + DEBIT.replace("29.02", "28.02")
        + DEBIT
        + DEBIT
        + CREDIT
        + CREDIT.replace("29.02", "01.03")
    )
    page = FakePage(scenario="logged_in", csv=text)
    connector = TBankConnector(CREDS, account_ref="private-ref")
    batch = connector.download_period(page, PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot))
    assert [row.amount for row in batch.rows] == [-200, -200, 500]
    assert batch.status == "partial"
    assert "T-Bank returned rows outside the requested period" in caplog.messages
    assert "private-ref" not in caplog.text
    assert "Cafe" not in caplog.text
    assert [event.argument for event in page.log if event.kind == "wait"] == [POLL_MS] * (
        2 * (INITIAL_POLLS - 1)
    )


@pytest.mark.parametrize(
    "bad",
    [
        RANGE_HEADER.replace("Status", "Missing") + DEBIT,
        RANGE_HEADER.replace("Operation date", '"Operation, date"') + DEBIT,
        RANGE_HEADER + DEBIT.replace(",00", ".00").replace(";", ","),
        RANGE_HEADER + DEBIT + "private-merchant\n" + CREDIT,
        RANGE_HEADER + DEBIT + DEBIT.replace("Cafe", '"broken'),
        RANGE_HEADER + DEBIT + RANGE_HEADER + CREDIT,
        RANGE_HEADER + DEBIT + CREDIT.replace("5,00", "invalid"),
        "<html>private-merchant</html>",
        DEBIT,
    ],
)
def test_bad_export_never_returns_good_subset(pilot: SyncCapabilities, bad: str) -> None:
    page = FakePage(scenario="logged_in", csv=bad)
    with pytest.raises(ConnectorError) as error:
        TBankConnector(CREDS, account_ref="test").download_period(
            page, PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
        )
    assert str(error.value) == tbank_mod.STATEMENT_INVALID


def test_header_only_is_not_verified_empty(pilot: SyncCapabilities) -> None:
    page = FakePage(scenario="logged_in", csv=RANGE_HEADER)
    batch = TBankConnector(CREDS, account_ref="test").download_period(
        page, PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
    )
    assert not batch.rows
    assert batch.status == "partial"


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("private-ref", "other"),
        ("https://", "http://"),
        ("www.tbank.ru", "www.tbank.ru.invalid"),
        ("operations/", "operations/feed/other/"),
        ("operations/?", "operations/feed/?extra=&"),
        ("rangeEnd=", "rangeEnd=0&rangeEnd="),
    ],
)
def test_changed_scope_aborts_before_download(
    pilot: SyncCapabilities, before: str, after: str
) -> None:
    class Redirect(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            super().goto(url, wait_until)
            self.url = url.replace(before, after)

    page = Redirect(scenario="logged_in", csv=RANGE_HEADER + DEBIT)
    with pytest.raises(
        ConnectorError, match=r"^T-Bank did not retain the requested account and dates\.$"
    ) as error:
        TBankConnector(CREDS, account_ref="private-ref").download_period(
            page, PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
        )
    assert not page.download_triggered
    assert "private-ref" not in str(error.value)
    assert sum(event.kind == "goto" for event in page.log) == 1


def test_period_rejects_debug_capture_and_changed_plan(
    pilot: SyncCapabilities, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
    connector = TBankConnector(CREDS, account_ref="test")
    with pytest.raises(ConnectorError, match="Unsupported browser"):
        connector.pull(plan, PullPlan.resolve("last_month", SNAPSHOT, pilot).period)
    monkeypatch.setenv("MONORI_CONNECTOR_DEBUG", "1")
    with pytest.raises(ConnectorError, match="debug captures"):
        connector.pull(plan, plan.period)


def test_oversized_download_is_partial_without_parsing(
    pilot: SyncCapabilities, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tbank_mod, "MAX_BATCH_BYTES", 1)
    page = FakePage(scenario="logged_in", csv="not a csv")
    plan = PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
    batch = TBankConnector(CREDS, account_ref="test").download_period(page, plan)
    assert batch.rows == ()
    assert batch.status == "partial"


def test_period_navigation_failure_redacts_url(
    pilot: SyncCapabilities, monkeypatch: pytest.MonkeyPatch
) -> None:
    class TimeoutPage(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            if "rangeStart" in url:
                raise tbank_mod.PlaywrightTimeoutError(url)
            super().goto(url, wait_until)

    page = TimeoutPage(scenario="logged_in")
    _install_fake_playwright(monkeypatch, page)
    plan = PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
    with pytest.raises(ConnectorError) as error:
        TBankConnector(CREDS, account_ref="private-ref").pull(plan, plan.period)
    assert (
        str(error.value) == "T-Bank could not open the operations export. Check the linked account."
    )
    assert not page.download_triggered


def test_redirect_after_download_discards_csv(
    pilot: SyncCapabilities, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = FakePage(scenario="logged_in", csv=RANGE_HEADER + DEBIT)
    save = FakeDownload.save_as

    def redirected(download: FakeDownload, path: str) -> None:
        save(download, path)
        page.url = TBankConnector.URL_OPERATIONS

    monkeypatch.setattr(FakeDownload, "save_as", redirected)
    with pytest.raises(
        ConnectorError, match=r"^T-Bank did not retain the requested account and dates\.$"
    ):
        TBankConnector(CREDS, account_ref="test").download_period(
            page, PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
        )
    assert page.download_triggered


def test_legacy_result_cannot_satisfy_period_request(
    pilot: SyncCapabilities, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
    connector = TBankConnector(CREDS, account_ref="test")
    monkeypatch.setattr(connector, "_start", lambda _request: SyncResult([]))
    with pytest.raises(ConnectorError, match="Missing browser sync batch"):
        connector.pull(plan, plan.period)
    with pytest.raises(NotImplementedError):
        playwright_mod.PlaywrightConnector({}).download_period(FakePage(), plan)


def test_period_rejects_visible_browser(
    pilot: SyncCapabilities, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MONORI_CONNECTOR_HEADED", "1")
    plan = PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
    with pytest.raises(ConnectorError, match="headless"):
        TBankConnector(CREDS, account_ref="test").pull(plan, plan.period)


def test_legacy_export_keeps_both_dates_across_since() -> None:
    page = FakePage(scenario="logged_in", csv=STATEMENT)
    page.stage = "in"
    rows = _connector().download_and_parse(page, "2026-01-06T00:00:00")
    assert [row.date[:10] for row in rows] == ["2026-01-05", "2026-01-06"]


@pytest.mark.parametrize(("delimiter", "embedded"), [(";", "\t"), (",", ";"), (",", "\t")])
def test_quoted_separators_never_override_export_dialect(
    pilot: SyncCapabilities, delimiter: str, embedded: str
) -> None:
    header = (
        RANGE_HEADER.replace("Operation date", '"Operation date"')
        .replace(";", delimiter)
        .replace("Cashback", f'"Other{embedded}field"')
    )
    row = (
        DEBIT.replace(",00", ".00").replace(";", delimiter).replace("Cafe", f'"Cafe{embedded}East"')
    )
    page = FakePage(scenario="logged_in", csv=header + row)
    batch = TBankConnector(CREDS, account_ref="test").download_period(
        page, PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
    )
    assert [(item.description, item.amount) for item in batch.rows] == [
        (f"Cafe{embedded}East", -200)
    ]
    assert batch.status == "partial"


def test_stalled_login_does_not_expose_screen_text(monkeypatch: pytest.MonkeyPatch) -> None:
    page = FakePage()
    monkeypatch.setattr(TBankConnector, "LOGIN_STEPS", 0)
    connector = _connector()
    with pytest.raises(PublicConnectorError) as failed:
        connector.ensure_logged_in(page)
    assert connector.journey.last == "login_exhausted"
    assert (
        str(failed.value)
        == "T-Bank sign-in did not reach the account page. Check your login and try again."
    )


def test_access_denied_on_operations_page_stops_before_export(pilot: SyncCapabilities) -> None:
    page = _BlockedPage(scenario="logged_in")
    with pytest.raises(PublicConnectorError, match="T-Bank blocked sign-in"):
        TBankConnector(CREDS, account_ref="private-ref").download_period(
            page, PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
        )
    assert not page.download_triggered


@pytest.mark.parametrize("during_wait", [False, True])
def test_export_auth_failure_before_or_during_navigation(
    pilot: SyncCapabilities, *, during_wait: bool
) -> None:
    class ExpiredPage(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            self.url = "https://id.tbank.ru/auth/error?private"
            if during_wait:
                raise tbank_mod.PlaywrightTimeoutError(url)

    page = ExpiredPage()
    with pytest.raises(PublicConnectorError) as failed:
        TBankConnector(CREDS, account_ref="private-ref").download_period(
            page, PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
        )
    assert str(failed.value) == tbank_mod.LOGIN_EXPIRED
    assert not page.download_triggered


@pytest.mark.parametrize(
    "entry", [TBankConnector.URL_LOGIN, TBankConnector.URL_HOME, "https://id.tbank.ru/auth/"]
)
def test_tbank_rendered_login_survives_late_load_timeout(
    entry: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="uvicorn.error.monori")

    class LatePage(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            super().goto(url, wait_until)
            self.url = entry
            raise tbank_mod.PlaywrightTimeoutError(url)

    page = LatePage()
    connector = _connector()
    connector.to_worker.put(("sms", "9999"))
    connector.ensure_logged_in(page)
    assert connector.is_logged_in(page)
    assert [
        line.split(" stage=")[1].split()[0]
        for line in caplog.messages
        if line.startswith("bank_sync ")
    ] == ["navigation_timeout", "sso", "phone", "password", "confirmation", "answer", "pin"]
    assert len([event for event in page.log if event.kind == "goto"]) == 1


@pytest.mark.parametrize("entry", ["https://id.tbank.ru.invalid/auth/", TBankConnector.URL_HOME])
def test_no_login_after_untrusted_or_empty_timeout(entry: str) -> None:
    class LatePage(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            self.url = entry
            if entry != TBankConnector.URL_HOME:
                self.stage = "phone"
            raise tbank_mod.PlaywrightTimeoutError(url)

    page = LatePage()
    with pytest.raises(PublicConnectorError, match="T-Bank sign-in"):
        _connector().ensure_logged_in(page)
    assert not any(event.kind == "fill" for event in page.log)


def test_fallback_login_opens_sso_once_and_records_transitions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class LandingPage(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            super().goto(url, wait_until)
            if url == TBankConnector.URL_HOME:
                self.url = "https://www.tbank.ru/"
                self.stage = "start"

    page = LandingPage()
    connector = _connector()
    connector.to_worker.put(("sms", "9999"))
    shots: list[str] = []

    def record(target: FakePage, name: str) -> None:
        assert target is page
        shots.append(name)

    monkeypatch.setattr(connector, "shot", record)
    connector.ensure_logged_in(page)
    assert [event for event in page.log if event.kind == "goto"] == [
        PageEvent("goto", TBankConnector.URL_HOME, "domcontentloaded"),
        PageEvent("goto", TBankConnector.URL_LOGIN, "domcontentloaded"),
    ]
    assert [event.argument for event in page.log if event.kind == "wait"][:2] == [1500, 1500]
    assert shots[:2] == ["01-open", "02-login"]
    assert shots[-1] == "09-logged-in"


def test_blocked_form_on_navigation_timeout_never_submits() -> None:
    class BlockedTimeout(_BlockedPage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            super().goto(url, wait_until)
            raise tbank_mod.PlaywrightTimeoutError(url)

    page = BlockedTimeout()
    with pytest.raises(PublicConnectorError, match="T-Bank blocked sign-in"):
        _connector().ensure_logged_in(page)
    assert not any(event.kind == "fill" for event in page.log)


def test_period_worker_redacts_unexpected_browser_failure(
    pilot: SyncCapabilities, monkeypatch: pytest.MonkeyPatch
) -> None:
    class BrokenPage(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            raise RuntimeError(url)

    _install_fake_playwright(monkeypatch, BrokenPage())
    plan = PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
    with pytest.raises(ConnectorError) as failed:
        TBankConnector(CREDS, account_ref="private-ref").pull(plan, plan.period)
    assert str(failed.value) == "Browser period sync failed"


@pytest.mark.parametrize(
    ("reason", "stage", "calls"),
    [
        ("ERR_CONNECTION_RESET", "connection_reset", 2),
        ("ERR_EMPTY_RESPONSE", "connection_reset", 2),
        ("ERR_CONNECTION_CLOSED", "connection_reset", 2),
        ("ERR_ABORTED", "navigation_interrupted", 2),
        ("ERR_NAME_NOT_RESOLVED", "dns_failure", 1),
        ("ERR_CERT_DATE_INVALID", "tls_date", 1),
        ("ERR_CERT_AUTHORITY_INVALID", "tls_untrusted", 1),
        ("ERR_CERT_COMMON_NAME_INVALID", "tls_hostname", 1),
        ("ERR_CERT_REVOKED", "tls_revoked", 1),
        ("ERR_CERT_PRIVATE", "tls_certificate", 1),
        ("ERR_SSL_PROTOCOL_ERROR", "tls_protocol", 1),
        ("ERR_SSL_VERSION_OR_CIPHER_MISMATCH", "tls_version", 1),
        ("ERR_SSL_PRIVATE", "tls_failure", 1),
        ("ERR_ABORTED_EXTRA", "entry_failed", 1),
        ("unknown", "entry_failed", 1),
    ],
)
def test_entry_failure_is_bounded_and_private(
    reason: str, stage: str, calls: int, caplog: pytest.LogCaptureFixture
) -> None:
    class Unavailable(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            self.log.append(PageEvent("goto", url, wait_until))
            self.url = "chrome-error://chromewebdata/"
            msg = f"Page.goto: net::{reason} at private.example/?private"
            raise tbank_mod.PlaywrightError(msg)

    caplog.set_level(logging.INFO, logger="uvicorn.error.monori")
    page = Unavailable()
    connector = _connector()
    with pytest.raises(PublicConnectorError) as failed:
        connector.ensure_logged_in(page)
    if stage.startswith("tls_"):
        assert str(failed.value).startswith("T-Bank secure connection failed: ")
        assert "private" not in str(failed.value).lower()
    else:
        assert str(failed.value) == "T-Bank sign-in page could not be opened. Try again later."
    assert connector.journey.last == stage
    assert "private" not in caplog.text
    assert [event for event in page.log if event.kind == "goto"] == [
        PageEvent("goto", TBankConnector.URL_HOME, "domcontentloaded")
    ] * calls
    assert not any(event.kind == "fill" for event in page.log)


@pytest.mark.parametrize(
    "landing",
    [
        "about:blank",
        TBankConnector.URL_HOME,
        "https://id.tbank.ru/auth/",
        TBankConnector.URL_LOGIN,
        "https://id.tbank.ru.invalid/auth/",
    ],
)
def test_interrupted_entry_recovers_without_replaying_authentication(landing: str) -> None:
    class Interrupted(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            first = not self.log
            super().goto(url, wait_until)
            if first:
                self.url = landing
                msg = "net::ERR_ABORTED"
                raise tbank_mod.PlaywrightError(msg)

    page = Interrupted()
    connector = _connector()
    connector.to_worker.put(("sms", "9999"))
    if ".invalid" in landing:
        with pytest.raises(PublicConnectorError, match="could not be opened"):
            connector.ensure_logged_in(page)
        assert not any(event.kind == "fill" for event in page.log)
        return
    connector.ensure_logged_in(page)
    assert connector.is_logged_in(page)
    expected = 2 if landing in {"about:blank", TBankConnector.URL_HOME} else 1
    assert len([event for event in page.log if event.kind == "goto"]) == expected
    assert [event.argument for event in page.log if event.kind == "fill"] == [
        TBankConnector.SEL_PHONE,
        TBankConnector.SEL_CREDENTIAL_FIELD,
        TBankConnector.SEL_OTP,
    ]


@pytest.mark.parametrize("host", ["id.tbank.ru.invalid", "www.tbank.ru.evil.tld"])
def test_origin_change_while_waiting_does_not_receive_otp(
    monkeypatch: pytest.MonkeyPatch, host: str
) -> None:
    page = FakePage()
    connector = _connector()

    def switch(_challenge: ConnectorChallenge) -> str:
        page.url = f"https://{host}/auth/"
        return "9999"

    monkeypatch.setattr(connector, "ask_sms", switch)
    with pytest.raises(PublicConnectorError, match="could not be opened"):
        connector.ensure_logged_in(page)
    assert PageEvent("fill", TBankConnector.SEL_OTP, "9999") not in page.log


@pytest.mark.parametrize("rendered", [True, False])
def test_entry_retry_timeout_checks_the_rendered_form(*, rendered: bool) -> None:
    class Interrupted(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            if not self.log:
                self.log.append(PageEvent("goto", url, wait_until))
                self.url = "about:blank"
                msg = "net::ERR_CONNECTION_RESET"
                raise tbank_mod.PlaywrightError(msg)
            super().goto(url, wait_until)
            if not rendered:
                self.url = "about:blank"
            raise tbank_mod.PlaywrightTimeoutError(url)

    page = Interrupted()
    connector = _connector()
    connector.to_worker.put(("sms", "9999"))
    if rendered:
        connector.ensure_logged_in(page)
        assert connector.is_logged_in(page)
    else:
        with pytest.raises(PublicConnectorError, match="could not be opened"):
            connector.ensure_logged_in(page)
        assert connector.journey.last == "navigation_timeout"
        assert not any(event.kind == "fill" for event in page.log)
    assert [event for event in page.log if event.kind == "goto"] == [
        PageEvent("goto", TBankConnector.URL_HOME, "domcontentloaded")
    ] * 2


def test_header_like_description_is_data(pilot: SyncCapabilities) -> None:
    label = "дата операции"
    text = RANGE_HEADER + DEBIT.replace("Cafe", '"' + label.replace(" ", "\n") + '"')
    page = FakePage(scenario="logged_in", csv=text)
    connector = TBankConnector(CREDS, account_ref="test")
    batch = connector.download_period(page, PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot))
    assert [row.description for row in batch.rows] == ["дата операции"]


def test_quoted_multiline_statement(pilot: SyncCapabilities) -> None:
    text = "sep=;\r\n" + RANGE_HEADER + "\n" + DEBIT.replace("Cafe", '"Cafe;\r\nShop"') + CREDIT
    page = FakePage(scenario="logged_in", csv=text)
    connector = TBankConnector(CREDS, account_ref="test")
    batch = connector.download_period(page, PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot))
    assert [row.amount for row in batch.rows] == [-200, 500]
    assert batch.rows[0].description == "Cafe; Shop"
    legacy = connector.download_and_parse(FakePage(scenario="logged_in", csv=text), None)
    assert [tx_hash(1, row.date, row.amount, row.description) for row in legacy] == [
        tx_hash(1, row.date, row.amount, row.description) for row in batch.rows
    ]


@pytest.mark.parametrize(
    ("text", "stage"),
    [
        ("", "csv_empty"),
        ("private", "csv_header"),
        (RANGE_HEADER.replace("Operation amount", "private"), "csv_amount"),
        (RANGE_HEADER.replace("Status", "private"), "csv_status"),
        (RANGE_HEADER.replace(";MCC", ""), "csv_short"),
        (RANGE_HEADER + DEBIT + "private", "csv_width"),
        (RANGE_HEADER + RANGE_HEADER, "csv_repeated"),
        (RANGE_HEADER + DEBIT.replace("Cafe", '"private'), "csv_quoting"),
        (RANGE_HEADER + DEBIT.replace("-2,00", "private"), "csv_value"),
        (RANGE_HEADER + DEBIT.replace("29.02", "31.02"), "csv_value"),
    ],
)
def test_private_csv_failure_stage(pilot: SyncCapabilities, text: str, stage: str) -> None:
    connector = TBankConnector(CREDS, account_ref="test")
    with pytest.raises(PublicConnectorError, match="could not be parsed"):
        connector.download_period(
            FakePage(scenario="logged_in", csv=text), PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
        )
    assert connector.journey.last == stage


@pytest.mark.parametrize("error", [ValueError, OverflowError])
def test_statement_parser_failure_hides_private_values(
    pilot: SyncCapabilities, monkeypatch: pytest.MonkeyPatch, error: type[Exception]
) -> None:
    def fail_parse(text: str, *, delimiter: str | None = None) -> None:
        assert delimiter == ";"
        raise error(text)

    monkeypatch.setattr("monori.server.app.connectors.tbank_statement.parse_statement", fail_parse)
    connector = TBankConnector(CREDS, account_ref="test")
    page = FakePage(scenario="logged_in", csv=RANGE_HEADER + DEBIT)
    with pytest.raises(PublicConnectorError, match="could not be parsed") as exc:
        connector.download_period(page, PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot))
    assert "Cafe" not in str(exc.value)
    assert connector.journey.last == "csv_value"


@pytest.mark.parametrize("label", ["Transaction date", "Дата и время операции", "Operation date"])
def test_date_column_need_not_be_first(pilot: SyncCapabilities, label: str) -> None:
    header = RANGE_HEADER.replace("Operation date;Payment date", f'Payment date;"{label}"')
    debit = DEBIT.replace("29.02.2024 00:00:00;01.03.2024", "01.03.2024;29.02.2024 00:00:00")
    connector = TBankConnector(CREDS, account_ref="test")
    page = FakePage(scenario="logged_in", csv=header + debit)
    batch = connector.download_period(page, PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot))
    assert [row.amount for row in batch.rows] == [-200]


def test_dismissed_interstitials_wait_for_the_page() -> None:
    class InterstitialPage(FakePage):
        @override
        def locator(self, selector: str) -> FakeLocator:
            if selector == "text=Пропустить":
                return FakeLocator(self, present=True, on_click=self.advance)
            return super().locator(selector)

    page = InterstitialPage(scenario="quick")
    connector = TBankConnector({"phone": "+70000000000"}, account_ref="test")
    connector.ensure_logged_in(page)
    assert PageEvent("wait", 1000) in page.log
    assert page.stage == "in"


@pytest.mark.parametrize("separator", [";", ","])
def test_date_last_preserves_rows_and_rejects_repeated_header(
    pilot: SyncCapabilities, separator: str
) -> None:
    def reorder(line: str) -> str:
        fields = line.strip().replace(",00", ".00").split(";")
        fields[4], fields[11] = fields[11], fields[4]
        fields.append(fields.pop(0))
        return separator.join(fields) + "\n"

    connector = TBankConnector(CREDS, account_ref="test")
    plan = PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
    header = reorder(RANGE_HEADER)
    text = f"sep={separator}\n\n" + header + reorder(DEBIT) + reorder(CREDIT)
    page = FakePage(scenario="logged_in", csv=text)
    rows = connector.download_period(page, plan).rows
    assert [(row.amount, row.description) for row in rows] == [(-200, "Cafe"), (500, "Refund")]
    with pytest.raises(PublicConnectorError):
        connector.download_period(FakePage(scenario="logged_in", csv=text + header), plan)
    assert connector.journey.last == "csv_repeated"


@pytest.mark.parametrize("feed", ["operations/feed/?", "operations/feed?"])
def test_direct_feed_csv_does_not_open_dropdown(pilot: SyncCapabilities, feed: str) -> None:
    class Feed(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            super().goto(url, wait_until)
            self.url = url.replace("operations/?", feed)

        @override
        def locator(self, selector: str) -> FakeLocator:
            assert selector != TBankConnector.SEL_EXPORT_TRIGGER
            if selector in (TBankConnector.SEL_DIRECT_CSV, TBankConnector.SEL_EXPORT_READY):
                return FakeLocator(self, present=True)
            if selector == TBankConnector.SEL_EXPORT_CSV:
                return FakeLocator(self, present=True, on_click=self.download_csv)
            return super().locator(selector)

        def download_csv(self) -> None:
            self.download_triggered = True

    page = Feed(scenario="logged_in", csv=RANGE_HEADER + DEBIT)
    plan = PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
    batch = TBankConnector(CREDS, account_ref="fixture").download_period(page, plan)
    assert page.download_triggered
    assert [row.amount for row in batch.rows] == [-200]
    assert batch.status == "partial"


@pytest.mark.parametrize("when", ["navigation", "download"])
def test_standard_direct_export_rejects_lost_account(
    when: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Feed(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            super().goto(url, wait_until)
            if when == "navigation":
                self.url = TBankConnector.URL_OPERATIONS + "feed/"

        @override
        def locator(self, selector: str) -> FakeLocator:
            if selector == TBankConnector.SEL_DIRECT_CSV:
                self.stage = "export_open"
                return FakeLocator(self, present=True)
            return super().locator(selector)

    page = Feed(scenario="logged_in", csv=RANGE_HEADER + DEBIT)
    save = FakeDownload.save_as

    def redirected(download: FakeDownload, path: str) -> None:
        save(download, path)
        page.url = TBankConnector.URL_OPERATIONS + "feed/?account=other"

    monkeypatch.setattr(FakeDownload, "save_as", redirected)
    with pytest.raises(ConnectorError, match="did not retain"):
        TBankConnector(CREDS, account_ref="fixture").download_and_parse(page, None)
    assert page.download_triggered == (when == "download")


def test_direct_button_remount_does_not_wait_for_missing_menu(pilot: SyncCapabilities) -> None:
    class Remount(FakePage):
        @override
        def locator(self, selector: str) -> FakeLocator:
            if selector == TBankConnector.SEL_EXPORT_TRIGGER:
                self.stage = "export_open"
                return FakeLocator(self, present=False)
            if selector == TBankConnector.SEL_DIRECT_CSV:
                return FakeLocator(self, present=self.stage == "export_open")
            return super().locator(selector)

    page = Remount(scenario="logged_in", csv=RANGE_HEADER + DEBIT)
    plan = PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
    batch = TBankConnector(CREDS, account_ref="fixture").download_period(page, plan)
    assert [row.amount for row in batch.rows] == [-200]
    assert page.download_triggered


def test_entry_timeout_does_not_query_a_stalled_document() -> None:
    class StalledPage(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            self.url = url
            raise tbank_mod.PlaywrightTimeoutError(url)

        @override
        def query_selector(self, selector: str) -> FakeElement | None:
            pytest.fail("A timed-out document must pass a bounded readiness check first")

    page = StalledPage()
    with pytest.raises(PublicConnectorError, match="could not be opened"):
        _connector().ensure_logged_in(page)
    assert PageEvent("ready", 3000, "visible") in page.log


def test_stuck_timeout_recovery_releases_caller_and_never_submits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = threading.Event()

    class FrozenPage(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            super().goto(url, wait_until)
            raise tbank_mod.PlaywrightTimeoutError(url)

        @override
        def query_selector(self, selector: str) -> FakeElement | None:
            release.wait(timeout=2)
            return super().query_selector(selector)

    page = FrozenPage()
    _install_fake_playwright(monkeypatch, page)
    connector = _connector()
    monkeypatch.setattr(playwright_mod, "monotonic", lambda: float("inf"))
    try:
        with pytest.raises(PublicConnectorError, match="sign-in timed out"):
            connector.sync()
        assert connector.cancelled.is_set()
    finally:
        release.set()
        connector.close()
    assert not any(event.kind == "fill" for event in page.log)


@pytest.mark.parametrize(
    "landing",
    [
        TBankConnector.URL_HOME,
        TBankConnector.URL_HOME + "dashboard/",
        "https://www.tbank.ru/",
        TBankConnector.URL_OPERATIONS,
        TBankConnector.URL_OPERATIONS + "feed/?account=test",
    ],
)
def test_period_reopens_missing_scope_once(pilot: SyncCapabilities, landing: str) -> None:
    class Redirect(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            super().goto(url, wait_until)
            if len(self.log) == 1:
                self.url = landing

    page = Redirect(scenario="logged_in", csv=RANGE_HEADER + DEBIT)
    connector = TBankConnector(CREDS, account_ref="test")
    plan = PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
    assert len(connector.download_period(page, plan).rows) == 1
    url = connector.operations_url(plan)
    expected = [url, url, url.replace("operations/?", "operations/feed/?"), url]
    assert [event.argument for event in page.log if event.kind == "goto"] == expected


@pytest.mark.parametrize(
    "landing", [TBankConnector.URL_OPERATIONS, TBankConnector.URL_HOME + "dashboard/"]
)
def test_period_stops_after_second_missing_scope(pilot: SyncCapabilities, landing: str) -> None:
    class Redirect(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            super().goto(url, wait_until)
            self.url = landing

    page = Redirect(scenario="logged_in", csv=RANGE_HEADER + DEBIT)
    connector = TBankConnector(CREDS, account_ref="test")
    with pytest.raises(PublicConnectorError, match="did not retain"):
        connector.download_period(page, PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot))
    assert sum(event.kind == "goto" for event in page.log) == 2
    assert not page.download_triggered


@pytest.mark.parametrize("persistent", [False, True])
def test_period_restarts_after_late_filter_reset(
    pilot: SyncCapabilities, *, persistent: bool
) -> None:
    class Redirect(FakePage):
        reset = False

        @override
        def evaluate(self, _script: str) -> list[dict[str, str]]:
            if persistent or not self.reset:
                self.reset = True
                self.url = TBankConnector.URL_OPERATIONS
            return []

    page = Redirect(scenario="logged_in", csv=RANGE_HEADER + DEBIT)
    connector = TBankConnector(CREDS, account_ref="test")
    plan = PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
    if persistent:
        with pytest.raises(PublicConnectorError, match="did not retain"):
            connector.download_period(page, plan)
        assert not page.download_triggered
    else:
        assert len(connector.download_period(page, plan).rows) == 1
    url = connector.operations_url(plan)
    expected = [url, url, url.replace("operations/?", "operations/feed/?"), url]
    if persistent:
        expected = [url, url]
    assert [event.argument for event in page.log if event.kind == "goto"] == expected


def test_period_auth_redirect_never_reopens_or_submits(pilot: SyncCapabilities) -> None:
    class Redirect(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            super().goto(url, wait_until)
            self.url = TBankConnector.URL_LOGIN

    page = Redirect(scenario="logged_in", csv=RANGE_HEADER + DEBIT)
    connector = TBankConnector(CREDS, account_ref="test")
    with pytest.raises(PublicConnectorError) as error:
        connector.download_period(page, PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot))
    assert str(error.value) == tbank_mod.LOGIN_EXPIRED
    assert sum(event.kind == "goto" for event in page.log) == 1
    assert not any(event.kind == "fill" for event in page.log)
    assert not page.download_triggered


def test_direct_feed_cannot_change_account_before_export(pilot: SyncCapabilities) -> None:
    class Redirect(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            super().goto(url, wait_until)
            if "/operations/feed/" in url:
                self.url = url.replace("account=test", "account=other")

    page = Redirect(scenario="logged_in", csv=RANGE_HEADER + DEBIT)
    connector = TBankConnector(CREDS, account_ref="test")
    with pytest.raises(PublicConnectorError, match="did not retain"):
        connector.download_period(page, PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot))
    assert not page.download_triggered


def test_stale_tbank_landing_reopens_home_before_credentials() -> None:
    class Stale(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            super().goto(url, wait_until)
            if sum(event.kind == "goto" for event in self.log) == 1:
                self.url = "https://id.tbank.ru/auth/error?return=/mybank/"

    page = Stale(scenario="logged_in")
    TBankConnector(CREDS).ensure_logged_in(page)
    assert [event.argument for event in page.log if event.kind == "goto"] == [
        TBankConnector.URL_HOME,
        TBankConnector.URL_HOME,
    ]
    assert not any(event.kind == "fill" for event in page.log)


def test_period_waits_for_bank_sso_return(
    pilot: SyncCapabilities, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Redirect(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            super().goto(url, wait_until)
            self.url = TBankConnector.URL_LOGIN

    page = Redirect(scenario="logged_in")
    connector = TBankConnector(CREDS, account_ref="test")
    url = connector.operations_url(PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot))
    monkeypatch.setattr(connector, "pause", lambda page, _ms: setattr(page, "url", url))
    monkeypatch.setattr(tbank_mod, "read_feed", lambda *_args: [])
    connector.download_period(page, PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot))
    assert page.url == url
    assert not any(event.kind == "fill" for event in page.log)


@pytest.mark.parametrize("phase", ["landing", "read", "persistent"])
def test_retry_interrupted_operations_before_export(
    phase: str, pilot: SyncCapabilities, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
    connector = TBankConnector(CREDS, account_ref="fixture")
    expected = connector.operations_url(plan)
    visits: list[str] = []

    class Interrupted(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            super().goto(url, wait_until)
            visits.append(url)
            if phase == "persistent" or (phase == "landing" and len(visits) == 1):
                msg = "Page.goto: net::ERR_ABORTED at private-url"
                raise tbank_mod.PlaywrightError(msg)

    def read(*_args: object) -> list[SyncRow]:
        if phase == "read" and len(visits) == 1:
            msg = "Page.evaluate: Execution context was destroyed, most likely navigation"
            raise tbank_mod.PlaywrightError(msg)
        return []

    monkeypatch.setattr(tbank_mod, "read_feed", read)
    page = Interrupted(scenario="logged_in")
    if phase == "persistent":
        with pytest.raises(PublicConnectorError, match="interrupted"):
            connector.download_period(page, plan)
    else:
        connector.download_period(page, plan)
    assert visits == [expected, expected]
    assert not page.download_triggered


@pytest.mark.parametrize("failure", ["redirect", "interrupted_sso", "home"])
def test_operations_redirect_can_start_skipped_login_once(
    pilot: SyncCapabilities, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    plan = PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot)
    connector = TBankConnector(CREDS, account_ref="test")
    url = connector.operations_url(plan)
    visits: list[str] = []

    class Redirect(FakePage):
        @override
        def goto(self, dest: str, wait_until: str | None = None) -> None:
            super().goto(dest, wait_until)
            if dest == url:
                visits.append(dest)
                if len(visits) == 1:
                    super().goto(
                        TBankConnector.URL_HOME if failure == "home" else TBankConnector.URL_LOGIN,
                        wait_until,
                    )
                    if failure != "redirect":
                        msg = "Page.goto: private browser failure"
                        raise tbank_mod.PlaywrightError(msg)

    page = Redirect(scenario="logged_in")
    connector.to_worker.put(("sms", "9999"))
    monkeypatch.setattr(tbank_mod, "read_feed", lambda *_args: [])
    connector.ensure_logged_in(page)
    connector.download_period(page, plan)
    assert visits == [url, url]
    assert page.url == url


@pytest.mark.parametrize("stop", ["mid_view", "between_views", "view_limit", "idle"])
def test_archive_uses_whole_statement_and_preserves_resolved_details(
    pilot: SyncCapabilities, monkeypatch: pytest.MonkeyPatch, stop: str
) -> None:
    period = SyncPeriod(start=date(2000, 1, 1), end=LEAP_DAY.end)
    plan = PullPlan.resolve(period, SNAPSHOT, pilot)
    connector = TBankConnector(CREDS, account_ref="fixture")
    page = FakePage(scenario="logged_in", csv=RANGE_HEADER + DEBIT + DEBIT + CREDIT)
    refund = SyncRow("2024-02-29T00:00:00", 500, "Refund", "", "", "", currency="RUB")
    cafe = SyncRow("2024-02-29T00:00:00", -200, "Cafe", "", "", "", currency="RUB")
    view = {"anonymous:detail:0": refund, "anonymous:detail:1": cafe}
    clock = [0.0]
    ref = "tbank:detail:99:1709240399000"

    def detail(_page: object, key: str) -> str:
        if key.endswith(":0"):
            if stop == "mid_view":
                clock[0] += 121
            return ref
        if stop == "between_views":
            clock[0] += 121
        return "tbank:detail:11:1709154000000"

    if stop == "view_limit":
        monkeypatch.setattr(tbank_feed, "MAX_VIEWS", 1)
    monkeypatch.setattr(tbank_feed, "monotonic", lambda: clock[0])
    monkeypatch.setattr(tbank_feed, "_detail_ref", detail)
    monkeypatch.setattr(tbank_feed, "_read_view", lambda *_args: view.copy())
    batch = connector.download_period(page, plan)
    assert batch.window == period
    assert batch.evidence is None
    assert page.download_triggered
    assert [row.amount for row in batch.rows] == [-200, -200, 500]
    assert [row.bank_operation for row in batch.rows] == [None, None, ref]
    assert page.url == connector.operations_url(plan)


def test_all_time_statement_uses_archive_detail(
    pilot: SyncCapabilities, monkeypatch: pytest.MonkeyPatch
) -> None:
    period = SyncPeriod(start=tbank_mod.ALL_TIME_START, end=LEAP_DAY.end)
    plan = PullPlan.resolve(period, SNAPSHOT, pilot)
    connector = TBankConnector(CREDS, account_ref="fixture")
    page = FakePage(scenario="logged_in", csv=RANGE_HEADER + DEBIT + CREDIT)
    stamp = int(datetime(2024, 2, 29, 20, 59, 59, tzinfo=UTC).timestamp()) * 1000
    ref = f"tbank:detail:99:{stamp}"
    refund = SyncRow("2024-02-29T23:59:59", 500, "Refund", "", "", "", bank_operation=ref)
    monkeypatch.setattr(tbank_mod, "archive_links", lambda *_: nullcontext(lambda: (refund,)))

    batch = connector.download_period(page, plan)

    assert batch.window == period
    assert [row.bank_operation for row in batch.rows] == [None, ref]


def test_detail_deadline_exports_large_history_once(
    pilot: SyncCapabilities, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = PullPlan.resolve(SyncPeriod(start=date(2000, 1, 1), end=LEAP_DAY.end), SNAPSHOT, pilot)
    connector = TBankConnector(CREDS, account_ref="fixture")
    page = FakePage(scenario="logged_in", csv=RANGE_HEADER + DEBIT * 7999 + CREDIT)
    monkeypatch.setattr(tbank_feed, "MAX_SECONDS", 0)
    batch = connector.download_period(page, plan)
    assert len(batch.rows) == 8000
    assert batch.rows[-1].description == "Refund"
    assert batch.status == "partial"


def test_standard_detail_limit_keeps_statement_and_exact_link(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector = TBankConnector(CREDS, account_ref="fixture")
    page = FakePage(scenario="logged_in", csv=RANGE_HEADER + DEBIT + CREDIT)
    ref = "tbank:detail:99:1709240399000"
    refund = SyncRow("2024-02-29T23:59:59", 500, "Refund", "", "", "", bank_operation=ref)

    def limit(*_args: object) -> None:
        raise tbank_feed.FeedLimitError({"refund": refund})

    monkeypatch.setattr(tbank_mod, "read_feed", limit)
    rows = connector.download_and_parse(page, None)
    assert [r.bank_operation for r in rows] == [None, ref]


def test_all_time_matches_large_nested_archive_without_reusing_conflicting_links() -> None:
    count = 8000
    rows: dict[str, SyncRow | None] = {}
    stats: Counter[str] = Counter()
    statement: list[SyncRow] = []
    item: dict[str, object] = {}
    for index in range(count):
        stamp = 1709154000000 + index * 1000
        item = {
            "operationId": str(index),
            "accountId": "fixture",
            "status": "OK",
            "type": "Debit",
            "amount": {"value": "2.00", "currency": "RUB"},
            "operationTime": stamp,
            "description": "Cafe",
        }
        _merge(rows, [{"payload": {"items": [item, item]}}], "fixture", stats)
        statement.append(
            SyncRow(
                f"2024-02-29T{index // 3600:02}:{index // 60 % 60:02}:{index % 60:02}",
                -200,
                "Cafe",
                "",
                "",
                "",
            )
        )
    _merge(
        rows,
        [{**item, "accountId": "other"}, {**item, "description": "Different"}],
        "fixture",
        stats,
    )
    _attach_statement_links(tuple(statement), tuple(row for row in rows.values() if row))
    assert stats["account"] == stats["conflicts"] == 1
    assert statement[-1].bank_operation is None
    assert [row.bank_operation for row in statement[:-1]] == [
        f"tbank:detail:{i}:{1709154000000 + i * 1000}" for i in range(count - 1)
    ]


def test_archive_diagnostics_count_format_without_returning_unknown_keys_or_values() -> None:
    stats: Counter[str] = Counter()
    for _ in range(78):
        data = {"resultCode": "ERROR", "private-key": [{"operationId": "private-value"}]}
        _profile(data, stats)
        _merge({}, data, "account", stats)
    assert stats == {"field_operationId": 78, "rejected_envelopes": 78}


def test_invalid_archive_timestamp_is_not_a_bank_reference() -> None:
    rows: dict[str, SyncRow | None] = {}
    stats: Counter[str] = Counter()
    item: JsonObject = {
        "account": "fixture",
        "status": "OK",
        "operationTime": {"milliseconds": "invalid"},
        "operationId": "123",
        "id": "456",
        "amount": {"currency": "RUB", "value": "2.00"},
    }
    alternate: set[str] = set()
    _merge(rows, [item], "fixture", stats, alternate)
    assert not rows
    assert not alternate
    assert stats["invalid_reference"] == stats["invalid_time"] == 1


def test_archive_samples_anonymous_detail_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    page = FakePage()
    page.url = "https://www.tbank.ru/mybank/operations/?account=fixture"
    row = SyncRow("2024-02-29T00:00:00", 500, "Refund", "", "", "", currency="RUB")
    key = "anonymous:detail:0"
    stamp = int(datetime(2024, 2, 29, tzinfo=UTC).timestamp() * 1000)
    ref = f"tbank:detail:99:{stamp}"
    monkeypatch.setattr(tbank_feed, "_read_view", lambda *_args: {key: row})

    def detail(current: FakePage, selected: str) -> str:
        assert current is page
        assert selected == key
        return ref

    monkeypatch.setattr(tbank_feed, "_detail_ref", detail)
    assert tbank_feed.sample_detail_refs(page, page.url) == {ref}


def test_retry_login_requires_a_verified_account_page(
    monkeypatch: pytest.MonkeyPatch, pilot: SyncCapabilities
) -> None:
    class Interrupted(FakePage):
        @override
        def goto(self, url: str, wait_until: str | None = None) -> None:
            self.url = "chrome-error://chromewebdata/"
            msg = "interrupted navigation"
            raise tbank_mod.PlaywrightError(msg)

    connector = TBankConnector(CREDS, account_ref="test")
    monkeypatch.setattr(connector, "_skipped_sign_in", True)
    monkeypatch.setattr(connector, "_login", lambda _page: None)
    with pytest.raises(PublicConnectorError, match="did not reach the account page"):
        connector.download_period(Interrupted(), PullPlan.resolve(LEAP_DAY, SNAPSHOT, pilot))
