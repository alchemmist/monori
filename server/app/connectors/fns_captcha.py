# Copyright (c) 2026
"""Interact with FNS CAPTCHA controls and capture only the puzzle."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from playwright import sync_api

_PHONE = 'input[type="tel"]:not([maxlength="1"])'
_CHECKBOX_CLICK = re.compile(r"click:([0-9]{1,5}):([0-9]{1,5})")
_CAPTCHA_IMAGE = (
    "img:is(.AdvancedCaptcha-Image, .AdvancedCaptcha-ImageWrapper img, "
    '.Captcha-img, [src^="https://ext.captcha.yandex.net/image"]):visible'
)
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
) -> bytes | Literal["missing", "multiple", "not_loaded", "unchanged"]:
    image = advanced.content_frame.locator(_CAPTCHA_IMAGE)
    count = image.count()
    if count != 1:
        return "missing" if count == 0 else "multiple"
    if not image.evaluate("img => img.complete && img.naturalWidth > 0", timeout=500):
        return "not_loaded"
    png = image.screenshot(
        style=f"{_PHONE} {{ visibility: hidden !important; }}",
        mask=[advanced.page.locator(f"{_PHONE}:visible")],
        scale="css",
        timeout=1000,
    )
    return "unchanged" if png == previous else png
