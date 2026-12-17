# Copyright (c) 2026
"""Opt-in, transient browser previews. Only the browser thread touches the page."""

from __future__ import annotations

import os
import secrets
import threading
from concurrent.futures import Future
from typing import TYPE_CHECKING

from cryptography.fernet import Fernet, InvalidToken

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


def preview_cipher() -> Fernet | None:
    """Use a separate authenticated encryption key for deployed previews."""
    key = os.environ.get("MONORI_BANK_PREVIEW_KEY")
    return Fernet(key) if key else None


def authorized_preview(cid: int, supplied: str) -> bool:
    """Accept only a short-lived request for this connection in deployed mode."""
    cipher = preview_cipher()
    if cipher:
        try:
            return cipher.decrypt(supplied.encode(), ttl=15) == f"preview:{cid}".encode()
        except InvalidToken:
            return False
    key = preview_key()
    return bool(key) and secrets.compare_digest(key.encode(), supplied.encode())


def preview_key() -> str:
    """
    Require a dedicated capability separate from bank and authentication secrets.
    """
    return os.environ.get("MONORI_BANK_PREVIEW_KEY") or os.environ.get(
        "MONORI_LOCAL_PREVIEW_KEY", ""
    )


class Preview:
    """One outstanding request, no screenshot history or file output."""

    def __init__(self, browser_error: type[Exception]) -> None:
        """
        Allocate a bounded mailbox without retaining a page.
        """
        self.browser_error = browser_error
        self.lock = threading.Lock()
        self.pending: Future[bytes | None] | None = None

    def request(self) -> bytes | None:
        """
        Wait for the browser thread without interrupting an active sign-in.
        """
        future: Future[bytes | None] = Future()
        with self.lock:
            if self.pending is not None:
                return None
            self.pending = future
        try:
            return future.result(timeout=PREVIEW_TIMEOUT)
        except TimeoutError:
            with self.lock:
                if self.pending is future:
                    self.pending = None
            return None

    def serve(self, page: Page) -> None:
        """
        Capture a viewport only on an explicit outstanding request.

        Unmasked local previews can expose passwords, one-time codes and balances.
        """
        with self.lock:
            future, self.pending = self.pending, None
        if future is None:
            return

        image = None
        try:
            if (
                not preview_cipher()
                and preview_key()
                and os.environ.get("MONORI_LOCAL_PREVIEW_UNMASKED") == "1"
            ):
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
