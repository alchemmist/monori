# Copyright (c) 2026
"""Opt-in, transient local browser previews. Only the browser thread touches the page."""

from __future__ import annotations

import os
import queue
from concurrent.futures import Future
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from monori.server.app.connectors.playwright import Page

PREVIEW_TIMEOUT = 8
MAX_PREVIEW_BYTES = 2 * 1024 * 1024
PREVIEW_HEADERS = {
    "Cache-Control": "no-store, private",
    "X-Content-Type-Options": "nosniff",
    "Cross-Origin-Resource-Policy": "same-origin",
}
MASK = (
    "input, textarea, select, [contenteditable], [role=textbox], [autocomplete], "
    "[class*=otp i], [class*=password i], [class*=pinCode i], [class*=qrCode i], "
    "canvas, video, [data-private]"
)


def preview_key() -> str:
    """
    Require a dedicated local capability separate from bank and authentication secrets.
    """
    return os.environ.get("MONORI_LOCAL_PREVIEW_KEY", "")


class Preview:
    """One outstanding request, no screenshot history or file output."""

    def __init__(self, browser_error: type[Exception]) -> None:
        """
        Allocate a bounded mailbox without retaining a page.
        """
        self.browser_error = browser_error
        self.requests: queue.Queue[Future[bytes | None]] = queue.Queue(maxsize=1)

    def request(self) -> bytes | None:
        """
        Wait for the browser thread without interrupting an active sign-in.
        """
        future: Future[bytes | None] = Future()
        try:
            self.requests.put_nowait(future)
            return future.result(timeout=PREVIEW_TIMEOUT)
        except (queue.Full, TimeoutError):
            future.cancel()
            return None

    def serve(self, page: Page) -> None:
        """
        Capture a viewport only on an explicit outstanding request.

        Unmasked local previews can expose passwords, one-time codes and balances.
        """
        try:
            future = self.requests.get_nowait()
        except queue.Empty:
            return
        if not future.set_running_or_notify_cancel():
            return

        image = None
        try:
            if preview_key() and os.environ.get("MONORI_LOCAL_PREVIEW_UNMASKED") == "1":
                data = page.screenshot(timeout=3000)
            else:
                data = page.screenshot(
                    timeout=3000,
                    mask=[frame.locator(MASK) for frame in page.frames],
                    style=f"{MASK} {{ visibility: hidden !important; }}",
                )
            if len(data) <= MAX_PREVIEW_BYTES:
                image = data
        except (self.browser_error, RuntimeError, OSError):
            image = None
        finally:
            future.set_result(image)
