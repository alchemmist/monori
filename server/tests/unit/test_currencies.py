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
    assert [(e["code"], e["name"], e["symbol"]) for e in entries] == [
        ("RUB", "Russian ruble", "₽"),
        ("USD", "US dollar", "$"),
        ("EUR", "Euro", "€"),
        ("GBP", "Pound sterling", "£"),
        ("CHF", "Swiss franc", "CHF"),
        ("KZT", "Kazakhstani tenge", "₸"),
        ("BYN", "Belarusian ruble", "Br"),
        ("GEL", "Georgian lari", "₾"),
        ("AMD", "Armenian dram", "֏"),
        ("TRY", "Turkish lira", "₺"),
        ("AED", "UAE dirham", "AED"),
        ("CNY", "Chinese yuan", "¥"),
        ("RSD", "Serbian dinar", "RSD"),
    ]
