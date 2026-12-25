# Copyright (c) 2026
"""Collect operation identities from the bank's own paginated history responses."""

import json
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from time import monotonic
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from monori.server.app.connectors.bank_links import operation_ref, tbank_operation_stamp
from monori.server.app.connectors.base import SyncRow
from monori.server.app.connectors.playwright import Page, PlaywrightError
from monori.server.app.connectors.tbank_feed import (
    MAX_SECONDS,
    SCROLL_BOTTOM,
    check_location,
    scope_issue,
)
from monori.server.app.sync_protocol import MAX_BATCH_BYTES, MAX_BATCH_ROWS
from monori.server.app.value_types import bank_amount

if TYPE_CHECKING:
    from playwright.sync_api import Request

_IDLE_POLLS = 12


def _detail(item: object, account: str) -> SyncRow | None:
    if (
        not isinstance(item, dict)
        or str(item.get("account", "")) != account
        or item.get("status") != "OK"
    ):
        return None
    stamp = item.get("operationTime")
    if isinstance(stamp, dict):
        stamp = stamp.get("milliseconds")
    ref = operation_ref("tbank", f"?operationId={item.get('id')}&operationTime={stamp}")
    money = item.get("accountAmount") or item.get("amount")
    if not ref or not isinstance(money, dict):
        return None
    currency = money.get("currency")
    if isinstance(currency, dict):
        currency = currency.get("name")
    title = item.get("description")
    if currency != "RUB" or not isinstance(title, str) or not title.strip():
        return None
    value = str(money.get("value"))
    if not re.fullmatch(r"-?[0-9]{1,14}(?:\.[0-9]{1,2})?", value):
        return None
    cents = bank_amount(value)
    direction = str(item.get("type")).lower()
    if not cents or direction not in ("debit", "credit"):
        return None
    card = str(item.get("cardNumber", ""))
    return SyncRow(
        tbank_operation_stamp("", ref),
        -abs(cents) if direction == "debit" else abs(cents),
        title.strip(),
        "",
        str(item.get("mcc") or ""),
        card[-4:] if re.search(r"[0-9]{4}$", card) else "",
        currency="RUB",
        bank_operation=ref,
    )


def _operations(data: object) -> list[object]:
    if not isinstance(data, dict) or data.get("resultCode", "OK") != "OK":
        return []
    payload = data.get("payload")
    if isinstance(payload, dict):
        payload = payload.get("operations")
    return payload if isinstance(payload, list) else []


def _items(request: "Request") -> list[object]:
    if request.resource_type not in ("xhr", "fetch") or "operations" not in urlsplit(
        request.url
    ).path.split("/"):
        return []
    url = urlsplit(request.url)
    if url.scheme != "https" or url.hostname not in (
        "www.tbank.ru",
        "api.tbank.ru",
        "tbank.ru",
    ):
        return []
    try:
        response = request.response()
        if not response or not response.ok:
            return []
        body = response.body()
        if len(body) > MAX_BATCH_BYTES:
            return []
        return _operations(json.loads(body, parse_float=str))
    except (PlaywrightError, ValueError, RecursionError):
        return []


def _merge(rows: dict[str, SyncRow | None], items: list[object], account: str) -> None:
    for item in items:
        if len(rows) >= MAX_BATCH_ROWS:
            break
        row = _detail(item, account)
        if row and row.bank_operation and rows.setdefault(row.bank_operation, row) != row:
            rows[row.bank_operation] = None


@contextmanager
def archive_links(
    page: Page, expected: str, account: str, cancelled: Callable[[], bool]
) -> Iterator[Callable[[], tuple[SyncRow, ...]]]:
    """Observe only this page's completed bank requests. Never replay requests or retain bodies."""
    listen = getattr(page, "on", None)
    remove = getattr(page, "remove_listener", None)
    if not account or not (listen and remove):
        yield lambda: ()
        return
    rows: dict[str, SyncRow | None] = {}

    def finished(request: "Request") -> None:
        if not scope_issue(page.url, expected):
            _merge(rows, _items(request), account)

    def collect() -> tuple[SyncRow, ...]:
        deadline = monotonic() + MAX_SECONDS
        for _ in range(_IDLE_POLLS):
            if rows or cancelled():
                break
            page.wait_for_timeout(250)
        idle = 0
        while rows and idle < _IDLE_POLLS and monotonic() < deadline and not cancelled():
            check_location(page, expected)
            before = len(rows)
            moved = page.evaluate(SCROLL_BOTTOM)
            page.wait_for_timeout(250)
            idle = idle + 1 if not moved and len(rows) == before else 0
        check_location(page, expected)
        return tuple(row for row in rows.values() if row is not None)

    listen("requestfinished", finished)
    try:
        yield collect
    finally:
        remove("requestfinished", finished)
