# Copyright (c) 2026
"""Interact with FNS CAPTCHA controls and capture only the puzzle."""

from __future__ import annotations

import base64
import re
from typing import TYPE_CHECKING, Literal

from monori.server.app.connectors.base import ConnectorChallenge
from monori.server.app.connectors.playwright import PlaywrightTimeoutError

if TYPE_CHECKING:
    from playwright import sync_api

_PHONE = 'input[type="tel"]:not([maxlength="1"])'
_CHECKBOX_CLICK = re.compile(r"click:([0-9]{1,5}):([0-9]{1,5})")
_CAPTCHA_IMAGE = (
    'img:is(.Captcha-img, [src^="https://ext.captcha.yandex.net/image"]):visible, '
    ":is(img, canvas).AdvancedCaptcha-Image:visible, "
    ":is(.AdvancedCaptcha-Image, .AdvancedCaptcha-ImageWrapper) :is(img, canvas):visible"
)
_TEXT_PUZZLE = """
media => {
    const fields = document.querySelectorAll('input[type="text"], input:not([type])');
    const visible = [...fields].filter(field => field.getClientRects().length &&
        getComputedStyle(field).visibility === 'visible' && !field.disabled && !field.readOnly);
    if (visible.length !== 1) return null;
    const candidates = media.filter(el => {
        const {width, height} = el.getBoundingClientRect();
        return width >= 100 && height >= 32 && width > height &&
            !el.closest('a, button, [role="button"], [role="banner"]') &&
            !/logo|логотип/i.test(el.getAttribute('alt') || '');
    });
    return candidates.length === 1 ? media.indexOf(candidates[0]) : null;
}
"""
_PUZZLE_READY = """
el => {
    if (el instanceof HTMLImageElement) return el.complete && el.naturalWidth > 0;
    const fields = document.querySelectorAll('input[type="text"], input:not([type])');
    if (![...fields].some(field => field.getClientRects().length)) return false;
    if (!el.width || !el.height) return false;
    const blank = document.createElement('canvas');
    blank.width = el.width;
    blank.height = el.height;
    return el.toDataURL() !== blank.toDataURL();
}
"""
_REFRESH_NAME = re.compile(
    r"^(?:Another code|Refresh(?: CAPTCHA)?|Reload(?: CAPTCHA)?|New challenge|"
    r"Другое задание|Другой код|Обновить(?: задание| картинку| капчу)?)$",
    re.IGNORECASE,
)


def _click_checkbox(widget: sync_api.Locator, answer: str) -> bool:
    click = _CHECKBOX_CLICK.fullmatch(answer)
    if click:
        x, y = int(click[1]), int(click[2])
        box = widget.bounding_box()
        if box and x < box["width"] and y < box["height"]:
            widget.click(position={"x": x, "y": y}, timeout=3000)
            return True
    return False


def _capture_puzzle(
    advanced: sync_api.Locator, previous: bytes | None
) -> bytes | Literal["missing", "unrecognized_media", "multiple", "not_loaded", "unchanged"]:
    image = advanced.content_frame.locator(_CAPTCHA_IMAGE)
    count = image.count()
    if count == 0:
        media = advanced.content_frame.locator("img:visible, canvas:visible")
        if not media.count():
            return "missing"
        index = media.evaluate_all(_TEXT_PUZZLE)
        if index is None:
            return "unrecognized_media"
        image = media.nth(index)
    elif count > 1:
        return "multiple"
    if not image.evaluate(_PUZZLE_READY, timeout=500):
        return "not_loaded"
    png = image.screenshot(
        style=f"{_PHONE} {{ visibility: hidden !important; }}",
        mask=[advanced.page.locator(f"{_PHONE}:visible")],
        scale="css",
        timeout=1000,
    )
    return "unchanged" if png == previous else png


def _refresh_puzzle(widget: sync_api.Locator, image: bytes) -> None:
    frame = widget.content_frame
    refresh = frame.get_by_role("button", name=_REFRESH_NAME).or_(
        frame.locator("button.AdvancedCaptcha-ReloadButton:visible")
    )
    try:
        refresh.click(timeout=3000)
    except PlaywrightTimeoutError:
        try:
            probe = _capture_puzzle(widget, image)
        except PlaywrightTimeoutError:
            return
        if probe == "unchanged":
            refresh.click(timeout=3000)


def _captcha_prompt(image: bytes, *, puzzle: bool) -> ConnectorChallenge:

    return ConnectorChallenge(
        kind="captcha" if puzzle else "captcha_checkbox",
        prompt=(
            "Enter the characters exactly as shown."
            if puzzle
            else "Click the FNS CAPTCHA checkbox."
        ),
        image_url="data:image/png;base64," + base64.b64encode(image).decode(),
    )


def _requires_checkbox(
    stage: str, category: str, previous: bytes | None, checkbox: sync_api.Locator
) -> bool:
    return stage == "frame" and category == "missing" and previous is None and checkbox.is_visible()


def _next_answer(
    advanced: sync_api.Locator, checkbox: sync_api.Locator, answer: str, *, puzzle: bool
) -> bool:
    widget = advanced if puzzle else checkbox
    return widget.is_visible() and not (puzzle and _CHECKBOX_CLICK.fullmatch(answer))


def _frame_status(frames: int) -> tuple[str, str]:
    return ("frame", "multiple") if frames > 1 else ("image_capture", "missing")


def _capture_due(*, clicked: bool, expired: bool) -> bool:
    return not clicked or expired


def _submit_enabled(submit: sync_api.Locator) -> bool:
    return submit.is_visible() and submit.is_enabled(timeout=500)


def _captcha_complete(submit: sync_api.Locator, previous: bytes | None) -> bool:
    if previous is not None:
        return False
    return _submit_enabled(submit)
