# Copyright (c) 2026
"""Describe the browser API required by the connector worker."""

import re
from types import TracebackType
from typing import Literal, Protocol, Self, runtime_checkable

from monori.common import JsonObject, JsonValue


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


class BrowserContext(Protocol):
    """
    Persistent browser context used by the lifecycle.
    """

    @property
    def pages(self) -> list[_Page]:
        """List open tabs."""
        ...

    def cookies(self) -> list[JsonObject]:
        """Read cookies from this context."""
        ...

    def add_cookies(self, cookies: list[JsonObject]) -> None:
        """Restore the saved session cookies."""
        ...

    def new_page(self) -> _Page:
        """Open a new tab in this context."""
        ...

    def close(self) -> None:
        """Release the context and its tabs."""
        ...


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
    ) -> BrowserContext: ...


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
class SyncPlaywrightFactory(Protocol):
    """
    Factory interface returned by the optional Playwright package.
    """

    def __call__(self) -> _PlaywrightContextManager:
        """Create the synchronous runtime context manager."""
        ...


type Element = _Element
type Page = _Page
type FrameLocator = _FrameLocator
type Locator = _Locator
