# Copyright (c) 2026
"""
Opt-in transaction detail routes. Never persist browser URLs or session data.
"""

import re
from datetime import datetime
from urllib.parse import parse_qsl, urlencode
from zoneinfo import ZoneInfo

MAX_QUERY_LENGTH = 16384
ROUTES = {
    "tbank": ("https://www.tbank.ru", "/mybank/operations/"),
    "yandex_pay": ("https://bank.yandex.ru", "/my/transactions-history/"),
}


def _pay_reference(local: str) -> str | None:
    """
    Keep only the card filter and opaque detail modal on the Pay history page.
    """
    path, _, query = local.partition("?")
    if path != "/my/history" or len(query) > MAX_QUERY_LENGTH or "#" in query:
        return None
    try:
        values = dict(parse_qsl(query, strict_parsing=True, max_num_fields=2))
    except ValueError:
        return None
    card = values.get("filterId", "")
    modal = values.get("modal", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", card):
        return None
    if not re.fullmatch(r"[A-Za-z0-9_:/+=.-]{1,4096}", modal) or "://" in modal:
        return None
    return f"yandex_pay:history:{card}:{modal}"


def _tbank_detail(query: str) -> str | None:
    """Normalize the two allowed parameters without persisting the feed URL."""
    match = re.fullmatch(r"operationId=([0-9]{1,32})&operationTime=([0-9]{13})", query)
    if match:
        return f"tbank:detail:{match[1]}:{match[2]}"
    reverse = re.fullmatch(r"operationTime=([0-9]{13})&operationId=([0-9]{1,32})", query)
    return f"tbank:detail:{reverse[2]}:{reverse[1]}" if reverse else None


def operation_ref(bank: str, href: str) -> str | None:
    """
    Accept recognized operation links only on the bank's own path.
    """
    origin, path = ROUTES[bank]
    local = href.removeprefix(origin)
    if bank == "yandex_pay" and href.startswith("?"):
        local = "/my/history" + href
    if bank == "yandex_pay" and local.startswith("/my/history?"):
        return _pay_reference(local)
    if bank == "tbank" and "?" in local:
        return _feed_reference(href, local, path)
    if not local.startswith(path):
        return None
    key = local[len(path) :].removesuffix("/")
    if not re.fullmatch(r"[0-9]{1,32}|[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", key):
        return None
    return f"{bank}:{key}"


def detail_url(ref: str | None) -> str | None:
    """
    Publish only explicitly enabled, validated routes.
    """
    if not ref:
        return None
    bank, _, key = ref.partition(":")
    if bank not in ROUTES:
        return None
    origin, path = ROUTES[bank]
    if bank == "yandex_pay" and key.startswith("history:"):
        card, _, modal = key.removeprefix("history:").partition(":")
        query = urlencode({"filterId": card, "modal": modal})
        url = f"{origin}/my/history?{query}"
    elif bank == "tbank" and key.startswith("detail:"):
        operation, _, stamp = key.removeprefix("detail:").partition(":")
        url = f"{origin}{path}?operationId={operation}&operationTime={stamp}"
    else:
        url = origin + path + key
    return url if operation_ref(bank, url) == ref else None


def tbank_operation_stamp(stamp: str, ref: str | None) -> str:
    """Refine a midnight posting heading only for same-day or prior-day operations."""
    if not ref or (stamp and not stamp.endswith("T00:00:00")):
        return stamp
    match = re.fullmatch(r"tbank:detail:[0-9]{1,32}:([0-9]{13})", ref)
    if not match:
        return stamp
    local = datetime.fromtimestamp(int(match[1]) // 1000, ZoneInfo("Europe/Moscow"))
    if stamp and (datetime.fromisoformat(stamp).date() - local.date()).days not in (0, 1):
        return stamp
    return local.replace(tzinfo=None).isoformat()


def _feed_reference(href: str, local: str, path: str) -> str | None:

    route, _, query = local.partition("?")
    if route.removesuffix("/") not in (
        path.removesuffix("/"),
        path + "feed",
    ) and not href.startswith("?"):
        return None
    return _tbank_detail(query)
