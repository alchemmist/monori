# Copyright (c) 2026
"""
Pin the workbook shared vocabulary in workbook.spec.

The export and parser directions read the same glyphs, group types, currency
symbols and kopeck rounding, so every one of those constants has to stay
exactly where the importer expects it. ``test_workbook_export_mutation`` covers
them through a built workbook, which reads the constants back off the sheet but
never pins their text; the cases below call the helpers directly so a mutated
glyph, an inverted kind comparison or a widened kopeck rounding is visible on
its own.
"""

import pytest

from monori.server.app.workbook import spec


def test_kop_to_rub_rounds_to_two_decimals() -> None:
    assert spec.kop_to_rub(1050) == 10.5
    assert spec.kop_to_rub(1) == 0.01
    assert spec.kop_to_rub(-250) == -2.5
    assert spec.kop_to_rub(0) == 0.0
    assert spec.kop_to_rub(1234567) == 12345.67


def test_kop_from_rub_rounds_to_whole_kopecks() -> None:
    assert spec.kop_from_rub(10.5) == 1050
    assert spec.kop_from_rub(0.01) == 1
    assert spec.kop_from_rub(-5.0) == -500
    assert spec.kop_from_rub(0) == 0
    assert spec.kop_from_rub(0.005) == 1
    assert spec.kop_from_rub(123.456) == 12346


@pytest.mark.parametrize("amount", [0.005, 1.005, 2.675, 123.455, 0.015])
def test_kop_from_rub_uses_cent_precision_not_full_float(amount: float) -> None:
    assert spec.kop_from_rub(amount) == round(round(float(amount), 2) * 100)


def test_kop_roundtrip_is_the_identity_for_cent_amounts() -> None:
    for kop in (0, 1, 99, 100, 1050, 1234567, -250):
        assert spec.kop_from_rub(spec.kop_to_rub(kop)) == kop


@pytest.mark.parametrize(
    ("display", "name", "kind"),
    [
        ("▲Salary", "Salary", "income"),
        ("▼Groceries", "Groceries", "expense"),
        ("Groceries", "Groceries", None),
        ("▲", "", "income"),
        ("▼", "", "expense"),
        ("", "", None),
    ],
)
def test_strip_glyph_splits_the_group_kind_from_the_name(
    display: str, name: str, kind: str | None
) -> None:
    assert spec.strip_glyph(display) == (name, kind)


def test_strip_glyph_keeps_a_glyph_that_is_only_part_of_the_name() -> None:
    assert spec.strip_glyph("▲▲Loophole") == ("▲Loophole", "income")


def test_amount_display_falls_back_to_the_currency_code() -> None:
    assert spec.amount_display(10.5, "RUB") == "10.50 ₽"
    assert spec.amount_display(-2.5, "USD") == "-2.50 $"
    assert spec.amount_display(3.0, "EUR") == "3.00 €"
    assert spec.amount_display(7.25, "GBP") == "7.25 GBP"
    assert spec.amount_display(1.0, "") == "1.00 "


@pytest.mark.parametrize(
    ("kind", "display", "group_type"),
    [
        ("income", "▲Salary", "IN"),
        ("expense", "▼Groceries", "OUT"),
        ("goal", "▼Loophole", "OUT"),
    ],
)
def test_group_display_and_group_type_agree_on_the_income_kind(
    kind: str, display: str, group_type: str
) -> None:
    name = display.removeprefix(spec.GLYPH_IN).removeprefix(spec.GLYPH_OUT)
    assert spec.group_display(name, kind) == display
    assert spec.group_type(kind) == group_type


def test_income_glyph_is_the_only_thing_separating_the_two_group_kinds() -> None:
    assert spec.group_display("Same", "income") != spec.group_display("Same", "expense")
    assert spec.group_display("Same", "income").startswith(spec.GLYPH_IN)
    assert spec.group_display("Same", "expense").startswith(spec.GLYPH_OUT)
    assert spec.group_type("income") != spec.group_type("expense")
    assert spec.GLYPH_IN != spec.GLYPH_OUT
