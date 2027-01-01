# Copyright (c) 2026
import pytest
from fastapi import HTTPException

from monori.server.app.currencies import (
    DEFAULT_CURRENCY,
    PIVOT_CURRENCY,
    catalog,
    is_known,
    normalize,
    symbol,
    validate,
)


def test_normalize_trims_and_upcases() -> None:
    assert DEFAULT_CURRENCY == PIVOT_CURRENCY == "RUB"
    assert normalize(" gel ") == "GEL"
    assert normalize(None) == "RUB"
    assert normalize("", "USD") == "USD"
    assert normalize(None, "") == ""


def test_unknown_codes_survive_normalization_but_fail_validation() -> None:

    assert normalize("xyz") == "XYZ"
    assert not is_known("XYZ")

    assert not is_known("")
    assert not is_known(None)
    assert is_known(" rub ")
    with pytest.raises(HTTPException) as e:
        validate(" xyz ")
    assert e.value.status_code == 400
    assert e.value.detail == (
        "unknown currency 'XYZ'; known currencies: "
        "RUB, USD, EUR, GBP, CHF, KZT, BYN, GEL, AMD, TRY, AED, CNY, RSD"
    )
    with pytest.raises(HTTPException):
        validate(None, "XYZ")


def test_validate_returns_the_normalized_code() -> None:
    assert validate(" usd ") == "USD"
    assert validate(None) == "RUB"
    assert validate(None, "EUR") == "EUR"


def test_symbol_falls_back_to_the_code() -> None:
    assert symbol("RUB") == "₽"
    assert symbol("gel") == "₾"
    assert symbol("XYZ") == "XYZ"

    assert symbol("") == ""
    assert symbol(None) == ""


def test_catalog_covers_every_currency() -> None:
    entries = catalog()
    assert all(e["minorUnits"] == 2 for e in entries)
    assert [(e["code"], e["name"], e["symbol"], e["accountPicker"]) for e in entries] == [
        ("RUB", "Russian ruble", "₽", True),
        ("USD", "US dollar", "$", True),
        ("EUR", "Euro", "€", True),
        ("GBP", "Pound sterling", "£", True),
        ("CHF", "Swiss franc", "CHF", False),
        ("KZT", "Kazakhstani tenge", "₸", True),
        ("BYN", "Belarusian ruble", "Br", True),
        ("GEL", "Georgian lari", "₾", True),
        ("AMD", "Armenian dram", "֏", True),
        ("TRY", "Turkish lira", "₺", True),
        ("AED", "UAE dirham", "AED", True),
        ("CNY", "Chinese yuan", "¥", True),
        ("RSD", "Serbian dinar", "RSD", True),
    ]


def test_only_chf_is_hidden_from_the_account_picker() -> None:
    entries = catalog()
    assert [e["code"] for e in entries if not e["accountPicker"]] == ["CHF"]
