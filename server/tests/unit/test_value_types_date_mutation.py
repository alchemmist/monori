# Copyright (c) 2026
"""
Pin the ISO-8601 calendar-date validator shared by transaction DTOs.

`validate_transaction_date` first screens text against the supported grammar
and then confirms it names a real calendar day, routing datetimes and bare
dates through the matching stdlib parser. These tests pin the accept shapes,
the two distinct rejection messages and the datetime/date parser dispatch.
"""

import pytest

from monori.server.app.value_types import (
    DATE_FORMAT_ERROR,
    DATE_VALUE_ERROR,
    validate_transaction_date,
)


def test_validate_transaction_date_accepts_supported_shapes() -> None:
    """
    Round-trip every supported ISO form unchanged.

    The validator must let plain dates, datetimes, fractional seconds and the
    offset/Z zone forms pass through untouched, dispatching datetimes to the
    time-aware parser and bare dates to the date-only parser.
    """
    for value in (
        "2026-02-28",
        "2026-02-28T09:30:15",
        "2026-02-28T09:30:15.123456",
        "2026-02-28T09:30:15Z",
        "2026-02-28T09:30:15+03:00",
        "2026-02-28T09:30:15-05:30",
    ):
        assert validate_transaction_date(value) == value


def test_validate_transaction_date_rejects_unparsable_text() -> None:
    """
    Reject text the ISO grammar does not describe with the format error.
    """
    for value in ("", "not-a-date", "28-02-2026", "2026/02/28", "2026-02-28 09:30:15", "20260228"):
        with pytest.raises(ValueError, match=f"^{DATE_FORMAT_ERROR}$"):
            validate_transaction_date(value)


def test_validate_transaction_date_rejects_impossible_calendar_days() -> None:
    """
    Reject well-formed strings that are not real calendar dates.

    The shape passes the grammar but no such day exists, so the parser raises
    and the validator re-raises with the calendar-specific message rather than
    leaking the stdlib error.
    """
    for value in ("2026-02-30", "2026-13-01", "2026-02-30T10:00:00"):
        with pytest.raises(ValueError, match=f"^{DATE_VALUE_ERROR}$"):
            validate_transaction_date(value)


@pytest.mark.parametrize("zone", ["+01:60", "-00:99"])
def test_rejects_normalized_offset_minutes(zone: str) -> None:
    with pytest.raises(ValueError, match=DATE_VALUE_ERROR):
        validate_transaction_date(f"2024-02-29T23:59:59{zone}")


def test_leap_day_retains_local_date_and_offset() -> None:
    value = "2024-02-29T23:59:59-03:59"
    assert validate_transaction_date(value) == value
