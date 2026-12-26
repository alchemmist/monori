# Copyright (c) 2026
from uuid import UUID

import pytest

from monori.server.app.routers import transaction_links


def test_uuid7_preserves_milliseconds_version_variant_and_entropy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    widths: list[int] = []

    def bits(width: int) -> int:
        widths.append(width)
        return (1 << width) - 1

    monkeypatch.setattr(transaction_links.secrets, "randbits", bits)
    monkeypatch.setattr(
        transaction_links.time, "time_ns", lambda: 0x0123456789AB * 1_000_000 + 999_999
    )
    key = transaction_links.new_uuid7()
    assert widths == [12, 62]
    assert key == "01234567-89ab-7fff-bfff-ffffffffffff"
    assert UUID(key).version == 7
