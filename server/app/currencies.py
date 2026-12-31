# Copyright (c) 2026
"""
The currencies monori knows about.

Deliberately a short, curated list rather than all of ISO 4217: every code here
is one a monori user plausibly holds money in, and every one of them has two
minor units. That second property is what lets the whole codebase keep storing
money as an integer count of minor units ("kopecks") and treat the currency as a
label on top — no per-currency scaling anywhere.

The account picker reads this registry from ``GET /api/currencies``.
"""

from fastapi import HTTPException
from typing_extensions import TypedDict

MINOR_UNITS = 2

CURRENCIES = {
    "RUB": ("Russian ruble", "₽"),
    "USD": ("US dollar", "$"),
    "EUR": ("Euro", "€"),
    "GBP": ("Pound sterling", "£"),
    "CHF": ("Swiss franc", "CHF"),
    "KZT": ("Kazakhstani tenge", "₸"),
    "BYN": ("Belarusian ruble", "Br"),
    "GEL": ("Georgian lari", "₾"),
    "AMD": ("Armenian dram", "֏"),
    "TRY": ("Turkish lira", "₺"),
    "AED": ("UAE dirham", "AED"),
    "CNY": ("Chinese yuan", "¥"),
    "RSD": ("Serbian dinar", "RSD"),
}

DEFAULT_CURRENCY = "RUB"

PIVOT_CURRENCY = "RUB"


def normalize(code: str | None, fallback: str = DEFAULT_CURRENCY) -> str:
    """
    Trim and upper-case a currency code, falling back when it is missing.

    Unknown codes are returned as given — validation is a separate decision, so
    data that predates the registry can still be read back.
    """
    code = (code or "").strip().upper()
    return code or fallback


def is_known(code: str | None) -> bool:
    """
    Return whether the normalized code belongs to the supported catalog.
    """
    return normalize(code, "") in CURRENCIES


def validate(code: str | None, fallback: str = DEFAULT_CURRENCY) -> str:
    """
    Normalize a code coming from a request, rejecting anything not on the list.
    """
    normalized = normalize(code, fallback)
    if normalized not in CURRENCIES:
        known = ", ".join(CURRENCIES)
        raise HTTPException(400, f"unknown currency {normalized!r}; known currencies: {known}")
    return normalized


def symbol(code: str | None) -> str:
    """
    Return the display symbol for a supported code, or the normalized code.
    """
    entry = CURRENCIES.get(normalize(code, ""))
    return entry[1] if entry else normalize(code, "")


class CurrencyEntry(TypedDict):
    """Catalog metadata and eligibility for the account picker."""

    code: str
    name: str
    symbol: str
    minorUnits: int
    accountPicker: bool


def catalog() -> list[CurrencyEntry]:
    """
    Return the registry as the API serves it.
    """
    return [
        {
            "code": code,
            "name": name,
            "symbol": sym,
            "minorUnits": MINOR_UNITS,
            "accountPicker": code != "CHF",
        }
        for code, (name, sym) in CURRENCIES.items()
    ]
