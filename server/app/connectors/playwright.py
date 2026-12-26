# Copyright (c) 2026

"""
Shared Playwright connector lifecycle and browser interfaces.
"""

import base64
import contextlib
import importlib
import io
import logging
import os
import pathlib
import queue
import re
import shutil
import tarfile
import tempfile
import threading
from time import monotonic
from types import TracebackType
from typing import Literal, Protocol, Self, override, runtime_checkable

from monori.common import JsonObject, JsonValue
from monori.server.app.connectors.base import (
    Connector,
    ConnectorChallenge,
    ConnectorError,
    PublicConnectorError,
    SmsRequiredError,
    SyncResult,
    SyncRow,
)
from monori.server.app.connectors.diagnostics import Journey
from monori.server.app.connectors.periods import PullPlan, SyncBatch, SyncPeriod
from monori.server.app.connectors.preview import Preview, preview_key
from monori.server.app.sync_protocol import PeriodResult


class MissingPlaywrightError(Exception):
    """
    Stand in for Playwright errors when the optional dependency is absent.
    """


class MissingPlaywrightTimeoutError(MissingPlaywrightError):
    """
    Stand in for Playwright timeout errors when the dependency is absent.
    """


PlaywrightError: type[Exception]
PlaywrightTimeoutError: type[Exception]

try:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
except ImportError:
    PlaywrightError = MissingPlaywrightError
    PlaywrightTimeoutError = MissingPlaywrightTimeoutError


class _Locator(Protocol):
    """
    Locator operations used by browser connectors.
    """

    @property
    def first(self) -> Self: ...

    def nth(self, index: int) -> Self: ...

    def and_(self, other: Self) -> Self: ...

    def all_inner_texts(self) -> list[str]: ...

    def press_sequentially(self, text: str, *, delay: float, timeout: float) -> None: ...

    def filter(self, *, has_text: re.Pattern[str]) -> Self: ...

    def wait_for(self, *, state: Literal["visible"], timeout: int) -> None: ...

    def click(self, *, timeout: int | None = None) -> None: ...

    def count(self) -> int: ...

    def element_handle(self, *, timeout: int) -> "_Element": ...

    def fill(self, value: str, *, timeout: int | None = None) -> None: ...

    @property
    def content_frame(self) -> "_FrameLocator": ...


class _FrameLocator(Protocol):
    """
    Frame operations used by browser connectors.
    """

    def get_by_role(self, role: str, *, name: re.Pattern[str]) -> _Locator: ...

    def locator(self, selector: str) -> _Locator: ...


class _Keyboard(Protocol):
    """
    Keyboard operations used by browser connectors.
    """

    def type(self, text: str) -> None: ...

    def press(self, key: str) -> None: ...


class _Element(Protocol):
    """
    Element operations used by browser connectors.
    """

    def inner_text(self) -> str: ...

    def get_attribute(self, name: str) -> str | None: ...

    def is_visible(self) -> bool: ...

    def click(self, *, timeout: int) -> None: ...

    def fill(self, value: str, *, timeout: int) -> None: ...

    def type(self, text: str, *, delay: float, timeout: float) -> None: ...

    def dispose(self) -> None: ...


class _Download(Protocol):
    """
    Downloaded file exposed by Playwright.
    """

    def save_as(self, path: str) -> None: ...


class _DownloadExpectation(Protocol):
    """
    Context manager exposing a completed download.
    """

    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        _exc_type: type[BaseException] | None,
        _exc_value: BaseException | None,
        _traceback: TracebackType | None,
    ) -> bool | None: ...

    @property
    def value(self) -> _Download: ...


class _Page(Protocol):
    """
    Browser page interface shared by bank adapters.
    """

    @property
    def url(self) -> str: ...

    @property
    def keyboard(self) -> _Keyboard: ...

    def set_default_navigation_timeout(self, timeout: int) -> None: ...

    def set_default_timeout(self, timeout: int) -> None: ...

    def goto(
        self,
        url: str,
        *,
        wait_until: Literal["commit", "domcontentloaded", "load", "networkidle"] | None = None,
    ) -> None: ...

    def wait_for_timeout(self, timeout: int) -> None: ...

    def wait_for_load_state(
        self,
        state: Literal["domcontentloaded", "load", "networkidle"],
        *,
        timeout: int | None = None,
    ) -> None: ...

    def fill(self, selector: str, value: str) -> None: ...

    def query_selector(self, selector: str) -> _Element | None: ...

    def get_by_text(self, text: str, *, exact: bool = False) -> _Locator: ...

    def get_by_role(self, role: str, *, name: re.Pattern[str]) -> _Locator: ...

    def locator(self, selector: str) -> _Locator: ...

    def expect_download(self, *, timeout: int | None = None) -> _DownloadExpectation: ...

    @property
    def frames(self) -> list[_FrameLocator]: ...

    def screenshot(
        self,
        *,
        path: str | None = None,
        full_page: bool = False,
        mask: list[_Locator] | None = None,
        style: str | None = None,
        timeout: int = 0,
    ) -> bytes: ...

    def content(self) -> str: ...

    def evaluate(self, expression: str, arg: str | None = None) -> JsonValue: ...


class _BrowserContext(Protocol):
    """
    Persistent browser context used by the lifecycle.
    """

    @property
    def pages(self) -> list[_Page]: ...

    def cookies(self) -> list[JsonObject]: ...

    def add_cookies(self, cookies: list[JsonObject]) -> None: ...

    def new_page(self) -> _Page: ...

    def close(self) -> None: ...


class _Chromium(Protocol):
    """
    Chromium launcher used by the lifecycle.
    """

    def launch_persistent_context(
        self,
        user_data_dir: str,
        *,
        headless: bool,
        user_agent: str,
        accept_downloads: bool,
        args: list[str],
    ) -> _BrowserContext: ...


class _Playwright(Protocol):
    """
    Playwright entry point used by the lifecycle.
    """

    @property
    def chromium(self) -> _Chromium: ...

    @property
    def firefox(self) -> _Chromium: ...


class _PlaywrightContextManager(Protocol):
    """
    Context manager returned by sync_playwright.
    """

    def __enter__(self) -> _Playwright: ...

    def __exit__(
        self,
        _exc_type: type[BaseException] | None,
        _exc_value: BaseException | None,
        _traceback: TracebackType | None,
    ) -> bool | None: ...


@runtime_checkable
class _SyncPlaywright(Protocol):
    """
    Factory interface returned by the optional Playwright package.
    """

    def __call__(self) -> _PlaywrightContextManager: ...


type Element = _Element
type Page = _Page
type FrameLocator = _FrameLocator
type Locator = _Locator


def load_sync_playwright() -> _SyncPlaywright:
    """
    Load Playwright lazily so non-browser installations can import connectors.
    """
    try:
        module = importlib.import_module("playwright.sync_api")
    except ImportError as error:
        msg = (
            "playwright is not installed; run "
            "`uv sync --group test` and `playwright install chromium`"
        )
        raise ConnectorError(msg) from error
    factory = getattr(module, "sync_playwright", None)
    if not isinstance(factory, _SyncPlaywright):
        msg = "playwright.sync_api does not provide sync_playwright"
        raise ConnectorError(msg)
    return factory


type ToWorkerMessage = tuple[Literal["sms"], str] | tuple[Literal["cancel"], None]
type FromWorkerMessage = tuple[str, ConnectorChallenge | SyncResult | str]

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0 Safari/537.36"
)


class PlaywrightConnector(Connector):
    """
    Run a bank adapter with browser lifecycle and profile persistence.
    """

    LOGIN_TIMEOUT_MS = 45_000
    debug_name = "connector"
    checkpoint_login = False

    def __init__(
        self,
        credentials: JsonObject | None,
        session: JsonObject | None = None,
        account_ref: str | None = None,
    ) -> None:
        """
        Initialize the browser worker queues.
        """
        super().__init__(credentials, session, account_ref)
        self.journey = Journey()
        self._tbank_trust = (
            os.environ.get("MONORI_TBANK_FIREFOX_CERT_DB") if self.bank == "tbank" else None
        )
        self._profile_key = "firefox_profile" if self._tbank_trust else "profile"
        self._context: _BrowserContext | None = None
        self.preview = Preview(PlaywrightError) if preview_key() else None
        self._page: Page | None = None
        self._checkpoint: JsonObject | None = None
        self._worker: threading.Thread | None = None
        self._plan: PullPlan | None = None
        self.cancelled = threading.Event()
        self._recovery_deadline: float | None = None
        self.to_worker: queue.Queue[ToWorkerMessage] = queue.Queue()
        self.from_worker: queue.Queue[FromWorkerMessage] = queue.Queue()

    def pull(self, plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        """Use the same worker and challenge queue for a single frozen window."""
        if plan.period != window or getattr(self, "capabilities", None) != plan.capabilities:
            msg = "Unsupported browser sync plan"
            raise ConnectorError(msg)
        if self.debug_on() or not self.headless():
            msg = "Period sync requires headless mode without debug captures"
            raise PublicConnectorError(msg)
        return self._batch(self._start(plan))

    def resume_pull(self, plan: PullPlan, code: str) -> SyncBatch:
        """Do not allow a challenge to replace the parked window."""
        if self._plan != plan:
            msg = "Unexpected browser sync plan"
            raise ConnectorError(msg)
        return self._batch(self.resume_sync(code))

    def _batch(self, result: SyncResult) -> SyncBatch:
        if not isinstance(result, PeriodResult):
            msg = "Missing browser sync batch"
            raise ConnectorError(msg)
        self.session = result.session
        return result.batch

    def download_period(self, page: _Page, plan: PullPlan) -> SyncBatch:
        """Read and validate the period while the browser is still open."""
        raise NotImplementedError

    @override
    def sync(self, since: str | None = None) -> SyncResult:
        """
        Start a browser sync and wait for a result or challenge.
        """
        return self._start(since)

    def _start(self, request: str | PullPlan | None) -> SyncResult:
        self._plan = request if isinstance(request, PullPlan) else None
        self._worker = threading.Thread(target=self._run, args=(request,), daemon=True)
        self._worker.start()
        return self.await_worker()

    @override
    def resume_sync(self, code: str) -> SyncResult:
        """
        Resume the parked browser worker with user input.
        """
        if self._worker is None or not self._worker.is_alive():
            msg = "no login in progress"
            raise ConnectorError(msg)
        self.to_worker.put(("sms", code))
        return self.await_worker()

    @override
    def close(self) -> None:
        """
        Stop a parked browser worker.
        """
        self.cancelled.set()
        if self._worker is not None and self._worker.is_alive():
            self.to_worker.put(("cancel", None))
            self._worker.join(timeout=10)

    def await_worker(self) -> SyncResult:
        """
        Wait for the next browser worker event.
        """
        while True:
            try:
                kind, payload = self.from_worker.get_nowait()
                return self._decode_worker_event(kind, payload)
            except (ConnectorError, SmsRequiredError) as error:
                error.checkpoint = self._checkpoint
                raise
            except queue.Empty:
                if self._worker is None:
                    msg = "connector worker stopped without a result"
                    raise ConnectorError(msg) from None
                if not self._worker.is_alive():
                    msg = "connector worker stopped without a result"
                    raise ConnectorError(msg) from None
                deadline = self._recovery_deadline
                if deadline is not None and monotonic() >= deadline:
                    self.cancelled.set()
                    msg = "Bank sign-in timed out. Please try again later."
                    raise PublicConnectorError(msg) from None
                self._worker.join(timeout=0.1)

    @staticmethod
    def _decode_worker_event(
        kind: str, payload: ConnectorChallenge | SyncResult | str
    ) -> SyncResult:
        if kind == "sms_required" and isinstance(payload, ConnectorChallenge):
            raise SmsRequiredError(payload)
        if kind == "error" and isinstance(payload, str):
            raise ConnectorError(payload)
        if kind == "public_error" and isinstance(payload, str):
            raise PublicConnectorError(payload)
        if kind == "result":
            if isinstance(payload, SyncResult):
                return payload
            msg = "worker returned an invalid result"
        elif isinstance(payload, SyncResult):
            msg = "unexpected worker payload"
        else:
            msg = f"unexpected worker message: {kind}"
        raise ConnectorError(msg)

    def _serve_preview(self, page: Page) -> None:
        if self.preview is not None:
            self.preview.serve(page)

    def pause(self, page: Page, timeout: int) -> None:
        """
        Poll preview requests on the page owner thread during waits.
        """
        if self.preview is None:
            page.wait_for_timeout(timeout)
            return
        remaining = timeout
        while remaining > 0:
            self.preview.serve(page)
            delay = min(remaining, 50)
            page.wait_for_timeout(delay)
            remaining -= delay

    def _wait_for_answer(self) -> ToWorkerMessage:
        if self.preview is None or self._page is None:
            return self.to_worker.get()
        while True:
            try:
                return self.to_worker.get(timeout=0.05)
            except queue.Empty:
                self.preview.serve(self._page)

    def ask_sms(self, challenge: ConnectorChallenge | None = None) -> str:
        """
        Park the browser worker until the user provides challenge input.
        """
        self.journey.mark("confirmation")
        if challenge and challenge.kind == "pin":
            self._checkpoint_cookies()
        self.from_worker.put(
            (
                "sms_required",
                challenge
                or ConnectorChallenge(
                    kind="code",
                    prompt="Enter the code sent by the bank.",
                    can_resend=True,
                ),
            )
        )
        kind, code = self._wait_for_answer()
        if kind != "sms" or code is None:
            msg = "login aborted"
            raise ConnectorError(msg)
        self.journey.mark("answer")
        return code

    def _checkpoint_cookies(self) -> None:
        if self.checkpoint_login and self._context is not None:
            cookies = self._context.cookies()
            if cookies:
                self.journey.mark("checkpoint")
                self._checkpoint = {**(self.session or {}), "cookies": [*cookies]}

    def _restore_cookies(self, context: _BrowserContext) -> None:
        cookies = self.session.get("cookies") if self.session and self.checkpoint_login else None
        if isinstance(cookies, list):
            self.journey.mark("restore")
            context.add_cookies([cookie for cookie in cookies if isinstance(cookie, dict)])

    def _run(self, request: str | PullPlan | None) -> None:
        self.journey = Journey()
        self.journey.start(self.bank)
        try:
            self._browse(request)
        finally:
            self.journey.end()

    def _launch_browser(self, runtime: _Playwright, work_dir: str) -> _BrowserContext:
        args = ["--disk-cache-size=1"]
        if getattr(os, "geteuid", lambda: -1)() == 0:
            args.append("--no-sandbox")
        launcher = runtime.chromium
        if self._tbank_trust:
            launcher = runtime.firefox
            args = []
            target = pathlib.Path(work_dir) / "cert9.db"
            target.unlink(missing_ok=True)
            try:
                shutil.copyfile(self._tbank_trust, target)
            except OSError:
                msg = "T-Bank browser trust database is unavailable"
                raise PublicConnectorError(msg) from None
        return launcher.launch_persistent_context(
            work_dir,
            headless=self.headless(),
            user_agent=USER_AGENT,
            accept_downloads=True,
            args=args,
        )

    def _browse(self, request: str | PullPlan | None) -> None:
        try:
            playwright = load_sync_playwright()
        except ConnectorError as error:
            self.from_worker.put(("error", str(error)))
            return
        work_dir = tempfile.mkdtemp(prefix=f"{self.debug_name}-profile-")
        try:
            self.restore_profile(work_dir)
            with playwright() as runtime:
                context = self._launch_browser(runtime, work_dir)
                page = context.pages[0] if context.pages else context.new_page()
                page.set_default_navigation_timeout(self.LOGIN_TIMEOUT_MS)
                page.set_default_timeout(self.LOGIN_TIMEOUT_MS)
                try:
                    self._context = context
                    self._page = page
                    self._restore_cookies(context)
                    self.journey.mark("login")
                    self._serve_preview(page)
                    self.ensure_logged_in(page)
                    self._serve_preview(page)
                    self._checkpoint_cookies()
                    self.journey.mark("history")
                    data = (
                        self.download_period(page, request)
                        if isinstance(request, PullPlan)
                        else self.download_and_parse(page, request)
                    )
                    self._serve_preview(page)
                    self._checkpoint_cookies()
                except Exception:
                    self._save_debug(page)
                    raise
                finally:
                    self.journey.mark("save")
                    self._context = None
                    self._page = None
                    context.close()
                    if self._checkpoint is not None:
                        self._checkpoint[self._profile_key] = self.archive_profile(work_dir)
                session: JsonObject = self._checkpoint or {
                    self._profile_key: self.archive_profile(work_dir)
                }
                result = (
                    PeriodResult(data, session)
                    if isinstance(data, SyncBatch)
                    else SyncResult(data, session=session)
                )
                self.journey.mark("finished")
                self.from_worker.put(("result", result))
        except PublicConnectorError as error:
            self.from_worker.put(("public_error", str(error)))
        except (
            ConnectorError,
            PlaywrightError,
            OSError,
            RuntimeError,
            ValueError,
            tarfile.TarError,
        ) as error:
            message = "Browser period sync failed" if isinstance(request, PullPlan) else str(error)
            self.from_worker.put(("error", message))
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    def restore_profile(self, work_dir: str) -> None:
        """
        Restore the saved Chromium profile.
        """
        blob = self.session.get(self._profile_key) if self.session else None
        if not isinstance(blob, str) or not blob:
            return
        try:
            raw = base64.b64decode(blob)
            with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as archive:
                archive.extractall(work_dir, filter="data")
        except (EOFError, OSError, ValueError, tarfile.TarError):
            logging.getLogger(__name__).warning(
                "Saved browser profile could not be restored; login may be required"
            )

    def archive_profile(self, work_dir: str) -> str:
        """
        Archive the Chromium profile for encrypted session storage.
        """
        if self._tbank_trust:
            (pathlib.Path(work_dir) / "cert9.db").unlink(missing_ok=True)
        self.prune_cache(work_dir)
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            archive.add(work_dir, arcname=".")
        return base64.b64encode(buffer.getvalue()).decode()

    @staticmethod
    def prune_cache(work_dir: str) -> None:
        """
        Remove disposable Chromium caches before archiving a profile.
        """
        junk = {
            "Cache",
            "cache2",
            "startupCache",
            "Code Cache",
            "GPUCache",
            "GrShaderCache",
            "ShaderCache",
            "DawnCache",
            "DawnGraphiteCache",
            "component_crx_cache",
        }
        for root, dirs, _files in os.walk(work_dir):
            for directory in list(dirs):
                if directory in junk:
                    shutil.rmtree(pathlib.Path(root) / directory, ignore_errors=True)
                    dirs.remove(directory)

    @staticmethod
    def headless() -> bool:
        """
        Return whether Chromium should run without a visible window.
        """
        return os.environ.get("MONORI_CONNECTOR_HEADED") not in ("1", "true")

    @staticmethod
    def debug_on() -> bool:
        """
        Return whether browser snapshots are enabled.
        """
        return bool(os.environ.get("MONORI_CONNECTOR_DEBUG"))

    @classmethod
    def shot(cls, page: _Page, name: str) -> None:
        """
        Save a browser snapshot when connector debugging is enabled.
        """
        if not cls.debug_on():
            return
        output = pathlib.Path("data")
        with contextlib.suppress(Exception):
            output.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(output / f"{cls.debug_name}-{name}.png"), full_page=True)
            (output / f"{cls.debug_name}-{name}.html").write_text(
                f"<!-- url: {page.url} -->\n{page.content()}", encoding="utf-8"
            )

    def _save_debug(self, page: _Page) -> None:
        self.shot(page, "error")

    def ensure_logged_in(self, page: _Page) -> None:
        """
        Drive the bank-specific login flow.
        """
        raise NotImplementedError

    def download_and_parse(self, page: _Page, since: str | None) -> list[SyncRow]:
        """
        Download and parse bank-specific transactions.
        """
        raise NotImplementedError
