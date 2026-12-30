# Copyright (c) 2026
"""Collect operation identities from the bank's own paginated history responses."""

import json
import re
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from time import monotonic
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from monori.common import JsonObject, JsonValue
from monori.server.app.connectors.bank_links import operation_ref, tbank_operation_stamp
from monori.server.app.connectors.base import SyncRow
from monori.server.app.connectors.diagnostics import log
from monori.server.app.connectors.playwright import Page, PlaywrightError
from monori.server.app.connectors.tbank_feed import (
    SCROLL_BOTTOM,
    check_location,
    sample_detail_refs,
    scope_issue,
)
from monori.server.app.sync_protocol import MAX_BATCH_BYTES, MAX_BATCH_ROWS
from monori.server.app.value_types import bank_amount

if TYPE_CHECKING:
    from playwright.sync_api import Request

_START_POLLS = 40
_IDLE_POLLS = 20
_ARCHIVE_SECONDS = 360
_MAX_RESPONSE_BYTES = 64 * 1024 * 1024
_MIN_CONFIRMATIONS = 3


def _detail(
    item: JsonObject, account: str, stats: Counter[str], alternate: set[str] | None = None
) -> SyncRow | None:
    stats["candidates"] += 1
    if str(item.get("account", item.get("accountId", ""))) != account:
        stats["account"] += 1
        return None
    if item.get("status") != "OK":
        stats["status"] += 1
        return None
    stamp, ref = _identity(item, stats, alternate)
    money = item.get("accountAmount") or item.get("amount")
    if not ref or not isinstance(money, dict):
        stats["invalid_reference" if not ref else "invalid_amount"] += 1
        if not re.fullmatch(r"[0-9]{13}", str(stamp)):
            stats["invalid_time"] += 1
        return None
    row = _posting(item, money, ref)
    if row is None:
        stats["posting"] += 1
    return row


def _posting(item: JsonObject, money: JsonObject, ref: str) -> SyncRow | None:
    title = _rub_title(item, money)
    if title is None:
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


def _operations(data: JsonValue) -> Iterator[JsonObject]:
    """Walk batched results and grouped pages without depending on an endpoint name."""
    if isinstance(data, dict):
        if data.get("resultCode", "OK") != "OK":
            return
        if "operationTime" in data:
            yield data
        for value in data.values():
            yield from _operations(value)
    elif isinstance(data, list):
        for value in data:
            yield from _operations(value)


_LARGE_LIST = 10
_FIELDS = frozenset(
    [
        "operationTime",
        "operationId",
        "operationDate",
        "date",
        "time",
        "timestamp",
        "milliseconds",
        "id",
        "account",
        "accountId",
        "amount",
        "accountAmount",
        "description",
        "title",
        "type",
        "status",
        "mcc",
        "cardNumber",
        "operations",
        "items",
        "payload",
        "cursor",
        "nextCursor",
        "hasNext",
        "hasMore",
        "offset",
        "limit",
        "total",
        "totalCount",
        "nextPageToken",
    ]
)


def _profile(data: JsonValue, stats: Counter[str]) -> None:
    """Count only predefined field names, including inside rejected envelopes."""
    if isinstance(data, list):
        if len(data) >= _LARGE_LIST:
            stats["large_lists"] += 1
        for entry in data:
            _profile(entry, stats)
    elif isinstance(data, dict):
        _profile_object(data, stats)
    elif isinstance(data, str) and ("operationTime" in data or "operationId" in data):
        stats["embedded_identity"] += 1


def _bank_json(request: "Request", stats: Counter[str]) -> JsonValue:
    if request.resource_type not in ("xhr", "fetch"):
        return None
    if not _is_bank_url(request.url, stats):
        return None
    response = request.response()
    if not response or not response.ok:
        stats["unsuccessful"] += 1
        return None
    mime = response.headers.get("content-type", "").lower()
    if "json" not in mime:
        stats["text" if mime.startswith("text/") else "other_mime"] += 1
        return None
    return _parse_response(response.body(), stats)


def _merge(
    rows: dict[str, SyncRow | None],
    data: JsonValue,
    account: str,
    stats: Counter[str],
    alternate: set[str] | None = None,
) -> None:
    for item in _operations(data):
        if len(rows) >= MAX_BATCH_ROWS:
            break
        row = _detail(item, account, stats, alternate)
        if row and row.bank_operation and rows.setdefault(row.bank_operation, row) != row:
            rows[row.bank_operation] = None
            stats["conflicts"] += 1


@dataclass
class _Scan:
    rows: dict[str, SyncRow | None] = field(default_factory=dict)
    stats: Counter[str] = field(default_factory=Counter)
    alternate: set[str] = field(default_factory=set)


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
    scan = _Scan()
    rows, stats = scan.rows, scan.stats

    def finished(request: "Request") -> None:
        if issue := scope_issue(page.url, expected):
            stats["out_of_scope"] += 1
            kind = "api" if request.resource_type in ("xhr", "fetch") else "asset"
            stats[f"{issue}_{kind}"] += 1
            return
        try:
            data = _bank_json(request, stats)
            if scope_issue(page.url, expected):
                stats["scope_changed"] += 1
            else:
                _merge(rows, data, account, stats, scan.alternate)
        except (PlaywrightError, ValueError, RecursionError):
            stats["unreadable"] += 1

    listen("requestfinished", finished)
    try:

        def collect() -> tuple[SyncRow, ...]:
            result = _collect(page, expected, scan, cancelled)
            log.info(
                "bank_sync bank=tbank stage=archive_initial unique=%d counts=%s",
                len(rows),
                dict(stats),
            )
            return result

        yield collect
    finally:
        remove("requestfinished", finished)
        log.info(
            "bank_sync bank=tbank stage=archive_scan unique=%d counts=%s", len(rows), dict(stats)
        )


def _wait_for_rows(page: Page, scan: _Scan, cancelled: Callable[[], bool]) -> None:
    for _ in range(_START_POLLS):
        if scan.rows or cancelled():
            return
        page.wait_for_timeout(250)


def _collect(
    page: Page,
    expected: str,
    scan: _Scan,
    cancelled: Callable[[], bool],
) -> tuple[SyncRow, ...]:
    rows, alternate = scan.rows, scan.alternate
    deadline = monotonic() + _ARCHIVE_SECONDS
    _wait_for_rows(page, scan, cancelled)
    confirmed = False
    if alternate and not cancelled():
        confirmed = _confirmed_routes(page, expected, scan)
        if not confirmed and alternate.issuperset(rows):
            return ()
    _scroll_archive(page, expected, scan, deadline, cancelled)
    return tuple(
        row for ref, row in rows.items() if row is not None and (confirmed or ref not in alternate)
    )


def _identity(
    item: JsonObject, stats: Counter[str], alternate: set[str] | None
) -> tuple[JsonValue, str | None]:

    stamp = item.get("operationTime")
    if isinstance(stamp, dict):
        stamp = stamp.get("milliseconds")
    identity = item.get("operationId", item.get("id"))
    ref = operation_ref("tbank", f"?operationId={identity}&operationTime={stamp}")
    if not ref and alternate is not None and "operationId" in item:
        ref = operation_ref("tbank", f"?operationId={item.get('id')}&operationTime={stamp}")
        if ref:
            alternate.add(ref)
            stats["alternate_id"] += 1

    return stamp, ref


def _rub_title(item: JsonObject, money: JsonObject) -> str | None:

    currency = money.get("currency")
    if isinstance(currency, dict):
        currency = currency.get("name")
    title = item.get("description")
    if currency != "RUB" or not isinstance(title, str) or not title.strip():
        return None

    return title


def _profile_object(data: JsonObject, stats: Counter[str]) -> None:

    if data.get("resultCode", "OK") != "OK":
        stats["rejected_envelopes"] += 1
    for name in _FIELDS.intersection(data):
        stats["field_" + name] += 1
    for value in data.values():
        _profile(value, stats)


def _parse_response(body: bytes, stats: Counter[str]) -> JsonValue:

    if len(body) > MAX_BATCH_BYTES:
        stats["large_response"] += 1
    if len(body) > _MAX_RESPONSE_BYTES:
        stats["response_limit"] += 1
        return None
    stats["json"] += 1
    data: JsonValue = json.loads(body, parse_float=str)
    _profile(data, stats)
    if len(body) > MAX_BATCH_BYTES:
        stats["large_candidates"] += sum(1 for _ in _operations(data))
    return data


def _confirmed_routes(page: Page, expected: str, scan: _Scan) -> bool:
    rows, alternate, stats = scan.rows, scan.alternate, scan.stats
    samples = sample_detail_refs(page, expected)
    matches = {ref for ref in samples & alternate if rows.get(ref)}
    stats["route_confirmations"] = len(matches)
    return len(matches) >= _MIN_CONFIRMATIONS and not (samples - rows.keys())


def _scroll_archive(
    page: Page, expected: str, scan: _Scan, deadline: float, cancelled: Callable[[], bool]
) -> None:
    rows = scan.rows
    idle = 0
    while rows and idle < _IDLE_POLLS and monotonic() < deadline and not cancelled():
        check_location(page, expected)
        before = len(rows)
        moved = page.evaluate(SCROLL_BOTTOM)
        page.wait_for_timeout(250)
        idle = idle + 1 if not moved and len(rows) == before else 0
    check_location(page, expected)


def _is_bank_url(raw: str, stats: Counter[str]) -> bool:
    url = urlsplit(raw)
    if url.scheme != "https" or url.hostname not in ("www.tbank.ru", "api.tbank.ru", "tbank.ru"):
        stats[
            "other_subdomain" if (url.hostname or "").endswith(".tbank.ru") else "other_origin"
        ] += 1
        return False
    if "operat" in url.path.lower():
        stats["operation_path"] += 1
    stats["requests"] += 1
    return True
