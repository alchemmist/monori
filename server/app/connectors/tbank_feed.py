# Copyright (c) 2026
"""Bounded DOM reader for T-Bank. No export or network interception."""

import re
from dataclasses import dataclass
from datetime import datetime
from time import monotonic
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter

from monori.server.app.connectors.bank_links import operation_ref
from monori.server.app.connectors.base import PublicConnectorError, SyncRow
from monori.server.app.connectors.periods import PullPlan
from monori.server.app.connectors.playwright import Page

ERROR = "T-Bank operation list could not be read safely. Check the account and period."
MAX_VIEWS = 200
MAX_IDLE = 5
INITIAL_POLLS = 39
POLL_MS = 400
NOT_READY = "T-Bank showed no recognizable operations in 15 seconds. Check the selected dates."
MAX_SECONDS = 120
READ = """() => {
 const selector = '[data-operation-id], [data-qa-type="operation"]' +
   ', a[href*="/mybank/operations/"]';
 const rows = document.querySelectorAll(selector);
 return Array.from(rows).filter(r => r.getClientRects().length &&
   !r.parentElement?.closest(selector))
 .map(r => {
   const text = key =>
     r.querySelector(`[data-qa-type="${key}"], [data-field="${key}"]`)?.innerText.trim() || '';
   const link = r.matches('a') ? r : r.querySelector('a[href*="/mybank/operations/"]');
   return {href: link?.href || '', key: r.dataset.operationId || '',
     stamp: r.querySelector('time')?.dateTime || r.dataset.date || '',
     title: text('title') || text('description'), amount: text('amount'),
     category: text('category'), mcc: text('mcc'), card: text('card').slice(-4),
     status: r.dataset.status || ''};
 });
}"""
SCROLL = """() => {
 const selector = '[data-operation-id], [data-qa-type="operation"]' +
   ', a[href*="/mybank/operations/"]';
 let box = document.querySelector(selector)?.parentElement;
 while (box && !(box.scrollHeight > box.clientHeight &&
    /auto|scroll/.test(getComputedStyle(box).overflowY))) box = box.parentElement;
 box ||= document.scrollingElement;
 box.scrollBy(0, Math.max(1, Math.floor(box.clientHeight * 0.7)));
}"""


@dataclass(frozen=True, slots=True)
class _Entry:
    href: str
    key: str
    stamp: str
    title: str
    amount: str
    category: str
    mcc: str
    card: str
    status: str

    def parse(self) -> tuple[str, SyncRow]:
        ref = operation_ref("tbank", self.href)
        key = self.key or (ref.partition(":")[2] if ref else "")
        if not key or not self.title or (ref and ref != f"tbank:{key}"):
            raise PublicConnectorError(ERROR)
        match = re.fullmatch(
            r"([+\u2212-])\s*(\d{1,3}(?:\s\d{3})+|\d+)(?:[,.](\d{1,2}))?\s*(?:₽|RUB)", self.amount
        )
        if not match:
            raise PublicConnectorError(ERROR)
        cents = int("".join(match[2].split())) * 100 + int((match[3] or "").ljust(2, "0"))
        stamp = datetime.fromisoformat(self.stamp)
        if stamp.tzinfo is not None:
            stamp = stamp.astimezone(ZoneInfo("Europe/Moscow")).replace(tzinfo=None)
        return key, SyncRow(
            stamp.isoformat(),
            cents if match[1] == "+" else -cents,
            self.title,
            self.category,
            self.mcc,
            self.card,
            bank_operation=ref,
        )


_ENTRIES = TypeAdapter(list[_Entry])


def check_location(page: Page, expected: str) -> None:
    """Reject unexpected redirects or changes in scope."""
    actual = urlsplit(page.url)
    target = urlsplit(expected)
    operations = target.path.removesuffix("/")
    if (
        (actual.scheme, actual.netloc) != (target.scheme, target.netloc)
        or actual.path.removesuffix("/") not in (operations, f"{operations}/feed")
        or parse_qs(actual.query, keep_blank_values=True) != parse_qs(target.query)
    ):
        msg = "T-Bank did not retain the requested account and dates."
        raise PublicConnectorError(msg)


def _read_view(page: Page, seen: dict[str, SyncRow], prior: set[str]) -> set[str]:
    """Reject non-overlapping views and conflicting versions of the same operation."""
    try:
        entries = _ENTRIES.validate_python(page.evaluate(READ))
        current: set[str] = set()
        for entry in entries:
            if entry.status and entry.status not in {"OK", "completed", "success"}:
                continue
            key, row = entry.parse()
            if key in current or seen.setdefault(key, row) != row:
                raise PublicConnectorError(ERROR)
            current.add(key)
        if current:
            if prior and prior.isdisjoint(current):
                raise PublicConnectorError(ERROR)
            prior = current
    except (ValueError, OverflowError):
        raise PublicConnectorError(ERROR) from None
    return prior


def read_feed(page: Page, plan: PullPlan | None, expected: str) -> list[SyncRow]:
    """Keep distinct operations, including identical payments, across recycled views."""
    seen: dict[str, SyncRow] = {}
    deadline = monotonic() + MAX_SECONDS
    idle = 0
    prior: set[str] = set()
    for _ in range(MAX_VIEWS):
        check_location(page, expected)
        before = len(seen)
        prior = _read_view(page, seen, prior)
        check_location(page, expected)
        idle = idle + 1 if before == len(seen) else 0
        limit = MAX_IDLE if seen else INITIAL_POLLS
        if idle >= limit or monotonic() >= deadline:
            break
        if prior:
            page.evaluate(SCROLL)
        page.wait_for_timeout(POLL_MS)
    if not seen:
        raise PublicConnectorError(NOT_READY)
    return [
        row
        for row in seen.values()
        if plan is None or plan.period.contains(datetime.fromisoformat(row.date).date())
    ]
