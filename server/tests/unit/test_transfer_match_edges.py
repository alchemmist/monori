# Copyright (c) 2026
"""
Pin the masked-card suffix extraction and the Gregorian day numbering.

The mask character class must keep accepting every casing of ``x`` pairs so a
bank's ``XX 1234`` metadata reads the same as ``xx1234``. ``day_number`` follows
Howard Hinnant's days_from_civil formula; these tests pin the calendar math
against an independent Julian-day computation, including the year-0000 cusp
where the era adjustment first runs on a negative shifted year.
"""


from monori.server.app.transfer_match import day_number
from monori.server.app.value_types import card_from_metadata


def test_card_metadata_accepts_every_casing_of_the_x_pair() -> None:
    for text in ("XX1234", "xx1234", "xX1234", "Xx1234", "··1234", "·x1234", "•1234", "●1234"):
        assert card_from_metadata(text) == "*1234", text


def test_card_metadata_prefers_spacing_between_mask_and_digits() -> None:
    assert card_from_metadata("card XX 1234") == "*1234"
    assert card_from_metadata("card •  1234") == "*1234"


def test_card_metadata_rejects_ambiguous_or_unmasked_suffixes() -> None:
    assert card_from_metadata("xx1234 and xx5678") == ""
    assert card_from_metadata("paid 1234") == ""
    assert card_from_metadata("1234") == ""


def _days_since_epoch(date_iso: str) -> int:
    """
    Independent Julian-day computation for the proleptic Gregorian calendar.

    Uses the truncated-arithmetic JDN formula from the astronomical almanacs,
    deliberately different from the era/yoe/doy decomposition under test, and
    anchors on the same 1970-01-01 epoch.
    """
    year, month, day = (int(part) for part in date_iso[:10].split("-"))
    a = (14 - month) // 12
    y = year + 4800 - a
    m = month + 12 * a - 3
    jdn = day + (153 * m + 2) // 5 + 365 * y + y // 4 - y // 100 + y // 400 - 32045
    return jdn - 2440588


def test_day_number_matches_an_independent_julian_day_computation() -> None:
    for iso in (
        "1970-01-01",
        "1858-11-17",
        "2000-02-29",
        "2026-12-31",
        "0004-03-01",
        "0001-01-01",
        "0000-03-01",
        "0000-01-01",
        "0000-02-29",
    ):
        assert day_number(iso) == _days_since_epoch(iso), iso
    assert day_number("1970-01-01") == 0


def test_day_number_is_purely_calendar_day_regardless_of_time_text() -> None:
    assert day_number("2026-12-31") == day_number("2026-12-31T23:59:59")
    assert day_number("2027-01-01T00:00:00") - day_number("2026-12-31") == 1
