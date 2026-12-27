# Copyright (c) 2026
"""Validate provider retry delay boundaries."""

import pytest

from monori.server.app.connectors import base


@pytest.mark.parametrize("delay", [-1, 86401, True])
def test_invalid_provider_delay(delay: int) -> None:
    with pytest.raises(ValueError, match=r"^Invalid retry delay$"):
        base.TemporaryReadError(retry_after=delay)


def test_temporary_read_delay_includes_both_bounds() -> None:
    failure = base.TemporaryReadError()
    assert str(failure) == "Temporary read failure"
    assert failure.retry_after == 0
    assert base.TemporaryReadError(retry_after=86_400).retry_after == 86_400
