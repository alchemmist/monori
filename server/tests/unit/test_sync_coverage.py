# Copyright (c) 2026
"""A sparse history is not a continuous refresh watermark."""

from datetime import date

import pytest

from monori.server.app.connectors.periods import SyncPeriod
from monori.server.app.sync_coverage import gaps, merge, refresh


def span(start: int, end: int) -> SyncPeriod:
    return SyncPeriod(start=date(2024, 3, start), end=date(2024, 3, end))


def test_union_requires_evidence_to_bridge_gap() -> None:
    observed = [span(11, 14), span(1, 4), span(3, 7), span(2, 2)]
    assert merge(observed) == [span(1, 7), span(11, 14)]
    assert gaps(span(1, 14), observed) == [span(8, 10)]
    assert refresh(span(1, 16), observed, overlap_days=3) == span(5, 16)
    observed.append(span(8, 10))
    assert merge(observed) == [span(1, 14)]
    assert gaps(span(1, 14), observed) == []
    assert refresh(span(1, 16), observed, overlap_days=3) == span(12, 16)


def test_explicit_horizon_and_today() -> None:
    assert gaps(span(7, 15), [span(1, 3), span(8, 10), span(20, 21)]) == [span(7, 7), span(11, 15)]
    assert gaps(span(7, 15), [span(1, 10), span(15, 18)]) == [span(11, 14)]
    assert refresh(span(7, 15), [span(1, 3), span(8, 15)], overlap_days=1) is None
    assert refresh(span(7, 15), [span(1, 15)], overlap_days=1) == span(15, 15)
    assert refresh(span(7, 15), [span(7, 8)], overlap_days=30) == span(7, 15)
    with pytest.raises(ValueError, match="at least"):
        refresh(span(7, 15), [], overlap_days=0)
    with pytest.raises(ValueError, match="finite"):
        merge([SyncPeriod(start=None, end=date(2024, 3, 1))])
