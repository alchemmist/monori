# Copyright (c) 2026
"""Distinguish unknown challenge media from an empty frame without capturing it."""

from unittest.mock import MagicMock

import pytest

from monori.server.app.connectors.fns_captcha import (
    _CAPTCHA_IMAGE,
    _PUZZLE_READY,
    _TEXT_PUZZLE,
    _capture_puzzle,
)


@pytest.mark.parametrize(("count", "expected"), [(0, "missing"), (1, "unrecognized_media")])
def test_unknown_media_is_never_captured(count: int, expected: str) -> None:
    frame = MagicMock()
    puzzle = MagicMock()
    puzzle.count.return_value = 0
    media = MagicMock()
    media.count.return_value = count
    media.evaluate_all.return_value = None
    frame.content_frame.locator.side_effect = {
        _CAPTCHA_IMAGE: puzzle,
        "img:visible, canvas:visible": media,
    }.__getitem__
    assert _capture_puzzle(frame, None) == expected
    puzzle.screenshot.assert_not_called()
    media.screenshot.assert_not_called()
    media.nth.assert_not_called()
    if count:
        media.evaluate_all.assert_called_once_with(_TEXT_PUZZLE)
    else:
        media.evaluate_all.assert_not_called()


def test_first_fallback_candidate_uses_the_same_loading_and_refresh_checks() -> None:
    frame = MagicMock()
    puzzle = MagicMock()
    puzzle.count.return_value = 0
    media = MagicMock()
    media.count.return_value = 2
    media.evaluate_all.return_value = 0
    frame.content_frame.locator.side_effect = [puzzle, media, puzzle, media]
    image = media.nth.return_value
    image.evaluate.side_effect = [False, True]
    image.screenshot.return_value = b"previous"
    assert _capture_puzzle(frame, None) == "not_loaded"
    media.nth.assert_called_once_with(0)
    image.evaluate.assert_called_once_with(_PUZZLE_READY, timeout=500)
    image.screenshot.assert_not_called()
    assert _capture_puzzle(frame, b"previous") == "unchanged"
