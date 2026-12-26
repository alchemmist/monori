# Copyright (c) 2026
"""Kill mutants that weaken operator approval in sync_schedule.enabled."""

import pytest

from monori.server.app import sync_schedule

FLAGS = (
    "MONORI_SYNC_SCHEDULES",
    "MONORI_MANUAL_PERIODS",
    "MONORI_VERIFIED_REFRESH",
    "MONORI_SYNC_BACKGROUND",
)


@pytest.mark.parametrize("missing", FLAGS)
def test_enabled_requires_every_operator_flag(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    """Dropping any single flag from the consent tuple must disable schedules."""
    for name in FLAGS:
        if name == missing:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, "1")
    assert sync_schedule.enabled() is False


def test_enabled_with_every_operator_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in FLAGS:
        monkeypatch.setenv(name, "1")
    assert sync_schedule.enabled() is True
