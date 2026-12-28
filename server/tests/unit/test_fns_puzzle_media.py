# Copyright (c) 2026
"""Distinguish unknown challenge media from an empty frame without capturing it."""

from unittest.mock import MagicMock

import pytest

from monori.server.app.connectors.fns_captcha import _CAPTCHA_IMAGE, _capture_puzzle


@pytest.mark.parametrize(("count", "expected"), [(0, "missing"), (1, "unrecognized_media")])
def test_unknown_media_is_never_captured(count: int, expected: str) -> None:
    frame = MagicMock()
    puzzle = MagicMock()
    puzzle.count.return_value = 0
    media = MagicMock()
    media.count.return_value = count
    frame.content_frame.locator.side_effect = {
        _CAPTCHA_IMAGE: puzzle,
        "img:visible, canvas:visible": media,
    }.__getitem__
    assert _capture_puzzle(frame, None) == expected
    puzzle.screenshot.assert_not_called()
    media.screenshot.assert_not_called()
