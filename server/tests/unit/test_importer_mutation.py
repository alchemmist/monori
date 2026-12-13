# Copyright (c) 2026
"""
Pin the import-row API-key mapping and positional padding that models cover.

The row model is read through its API keys (camelCase in, snake_case out)
through three separate surfaces - subscription, the JSON dict and the connector
sync record - yet nothing exercised those keys, and a headerless short row pads
its missing trailing columns to empty strings that also went unasserted.
"""

import pytest

from monori.server.app.importer import (
    CategoryRule,
    ImportRow,
    ParseError,
    _attr_name,
    categorize,
    parse_amount_kop,
    parse_statement,
)


def _row() -> ImportRow:
    """
    Build a fully-populated row with distinct values for every optional field.

    Every value is unique so a swapped key surfaces as a wrong value, not a
    silently equal one.
    """
    return ImportRow(
        date="2026-07-05T10:00:00",
        amount=-150050,
        description="Cafe",
        bank_category="Restaurants",
        mcc="5812",
        card="*1111",
        account_id=7,
        category_id=3,
        duplicate=True,
        hash="deadbeef",
    )


def test_import_row_reads_every_field_by_its_api_key() -> None:
    """Each declared API key resolves to its own field value, not a neighbour."""
    row = _row()
    assert row["date"] == "2026-07-05T10:00:00"
    assert row["amount"] == -150050
    assert row["description"] == "Cafe"
    assert row["bank_category"] == "Restaurants"
    assert row["mcc"] == "5812"
    assert row["card"] == "*1111"
    assert row["accountId"] == 7
    assert row["categoryId"] == 3
    assert row["duplicate"] is True
    assert row["hash"] == "deadbeef"


def test_import_row_falls_back_from_api_key_to_internal_name() -> None:
    """
    An unknown API key retries the internal attribute name it maps to.

    The account and category fields carry a camelCase API name and a snake_case
    attribute, so only those two keys survive the fallback; anything else is a
    genuine miss.
    """
    row = _row()
    assert row["account_id"] == 7
    assert row["category_id"] == 3
    with pytest.raises(KeyError):
        row["description_does_not_exist"]


def test_attr_name_maps_only_the_two_camel_api_keys() -> None:
    """The API-to-attribute alias table renames account and category and nothing else."""
    assert _attr_name("accountId") == "account_id"
    assert _attr_name("categoryId") == "category_id"
    assert _attr_name("amount") == "amount"
    assert _attr_name("duplicate") == "duplicate"


def test_import_row_to_api_dict_carries_the_api_key_set() -> None:
    """
    The JSON surface names the optional fields by camelCase, not the attribute.

    It also still lists the snake_case fields the ingest boundary keeps, so the
    full ten-key contract is pinned at once.
    """
    payload = _row().to_api_dict()
    assert payload["accountId"] == 7
    assert payload["categoryId"] == 3
    assert payload["duplicate"] is True
    assert payload["hash"] == "deadbeef"
    assert payload["bank_category"] == "Restaurants"
    assert set(payload) == {
        "date",
        "amount",
        "description",
        "bank_category",
        "mcc",
        "card",
        "accountId",
        "categoryId",
        "duplicate",
        "hash",
    }


def test_import_row_to_sync_dict_carries_every_field() -> None:
    """The connector sync record mirrors all ten fields, snake_case included."""
    sync = _row().to_sync_dict()
    assert sync.account_id == 7
    assert sync.category_id == 3
    assert sync.duplicate is True
    assert sync.hash == "deadbeef"
    assert (sync.date, sync.amount, sync.card) == ("2026-07-05T10:00:00", -150050, "*1111")
    assert (sync.description, sync.bank_category, sync.mcc) == ("Cafe", "Restaurants", "5812")


def test_headerless_short_row_pads_the_missing_tail_to_empty() -> None:
    """
    With twelve columns and no header the row maps by position and pads the tail.

    bonuses, rounding and rounded_total have no incoming cell; they must come out
    empty rather than crash the zip, and the parsed fields must still land.
    """
    twelve = "05.07.2026\t05.07.2026\t*1\tOK\t10,00\tRUB\t10,00\tRUB\t\tCafe\t5812\tCafe Pushkin"
    rows, errors = parse_statement(twelve)
    assert not errors
    assert len(rows) == 1
    row = rows[0]
    assert (row.date, row.amount) == ("2026-07-05T00:00:00", 1000)
    assert (row.description, row.bank_category, row.mcc) == ("Cafe Pushkin", "Cafe", "5812")
    assert row["hash"] == ""
    assert row["duplicate"] is False
    assert row["accountId"] is None
    assert row["categoryId"] is None


def test_parse_amount_kop_rejects_lone_sign_and_dot() -> None:
    """
    A bare minus or dot reads as zero to float(); they must be rejected.

    A genuinely empty cell is rejected too, so the three sentinels that carry no
    digits all collapse to None instead of a bogus 0 kopecks.
    """
    assert parse_amount_kop("-") is None
    assert parse_amount_kop(".") is None
    assert parse_amount_kop("") is None
    assert parse_amount_kop("1,50") == 150


def test_categorize_gives_a_zero_amount_no_side() -> None:
    """
    A zero-cent movement is neither an inflow nor an outflow, so it maps nowhere.

    Even when the description matches an income keyword, amount_kop == 0 must
    short-circuit to None; only a strictly positive amount consults the IN rules.
    """
    rules = {"IN": [CategoryRule(category_id=42, name="Income", keywords=["salary"])], "OUT": []}
    assert categorize("salary refund", 0, rules) is None
    assert categorize("salary refund", 500, rules) == 42


def test_category_rule_reads_only_its_three_strict_field_names() -> None:
    """The category-rule lookup matches field names exactly, case-sensitive."""
    rule = CategoryRule(category_id=42, name="Income", keywords=["salary"])
    assert rule["category_id"] == 42
    assert rule["name"] == "Income"
    assert rule["keywords"] == ["salary"]
    with pytest.raises(KeyError):
        rule["CATEGORY_ID"]


def test_parse_error_reads_only_its_three_strict_field_names() -> None:
    """The parse-error lookup matches API keys exactly, case-sensitive."""
    err = ParseError(line=3, error="bad date", raw="raw text")
    assert err["line"] == 3
    assert err["error"] == "bad date"
    assert err["raw"] == "raw text"
    with pytest.raises(KeyError):
        err["LINE"]
