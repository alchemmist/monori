# Copyright (c) 2026
import pytest

from monori.server.app.importer import ImportRow, ParseError


def test_parse_error_getitem_returns_every_api_field_and_rejects_unknowns() -> None:
    error = ParseError(line=3, error="bad row", raw="a\tb\tc")
    assert error["line"] == 3
    assert error["error"] == "bad row"
    assert error["raw"] == "a\tb\tc"
    with pytest.raises(KeyError):
        error["nope"]


def test_parse_error_to_api_dict_round_trips_every_field() -> None:
    error = ParseError(line=1, error="boom", raw="raw")
    assert error.to_api_dict() == {"line": 1, "error": "boom", "raw": "raw"}


def _row() -> ImportRow:
    return ImportRow(
        date="2026-01-05", amount=-100, description="Lenta", bank_category="", mcc="", card=""
    )


def test_import_row_setitem_assigns_by_api_and_internal_keys() -> None:
    row = _row()
    row["accountId"] = 4
    row["categoryId"] = 9
    row["duplicate"] = True
    row["hash"] = "h1"
    assert row.account_id == 4
    assert row.category_id == 9
    assert row.duplicate is True
    assert row.hash == "h1"


def test_import_row_get_returns_stored_values_and_a_default_for_unknown_keys() -> None:
    row = _row()
    row["categoryId"] = 7
    assert row.get("categoryId") == 7
    assert row.get("date") == "2026-01-05"
    assert row.get("unknown", "fallback") == "fallback"


def test_import_row_to_api_dict_exposes_the_full_api_shape() -> None:
    row = _row()
    assert row.to_api_dict() == {
        "date": "2026-01-05",
        "amount": -100,
        "description": "Lenta",
        "bank_category": "",
        "mcc": "",
        "card": "",
        "accountId": None,
        "categoryId": None,
        "duplicate": False,
        "hash": "",
    }
