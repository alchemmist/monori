# Copyright (c) 2026
"""Opt-in transaction detail routes. Never persist browser URLs or session data."""

import os
import re

ROUTES = {
    "tbank": ("https://www.tbank.ru", "/mybank/operations/"),
    "yandex_pay": ("https://bank.yandex.ru", "/my/transactions-history/"),
}


def operation_ref(bank: str, href: str) -> str | None:
    """Accept only a single numeric or UUID detail key on the bank's own path."""
    if bank == "yandex_pay" and os.getenv("MONORI_BANK_LINKS") != "1":
        return None
    origin, path = ROUTES[bank]
    local = href.removeprefix(origin)
    if not local.startswith(path):
        return None
    key = local[len(path) :].removesuffix("/")
    if not re.fullmatch(r"[0-9]{1,32}|[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", key):
        return None
    return f"{bank}:{key}"


def detail_url(ref: str | None) -> str | None:
    """Publish only explicitly enabled, validated routes."""
    if not ref or os.getenv("MONORI_BANK_LINKS") != "1":
        return None
    bank, _, key = ref.partition(":")
    if bank not in ROUTES:
        return None
    origin, path = ROUTES[bank]
    url = origin + path + key
    return url if operation_ref(bank, url) == ref else None
