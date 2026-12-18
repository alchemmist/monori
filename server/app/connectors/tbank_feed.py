# Copyright (c) 2026
"""Bounded DOM reader for T-Bank. No export or network interception."""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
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
_SELECTORS = """
 const hook = suffix => ['data-qa-type','automation-id','data-testid']
   .map(attr => `[${attr}~="atom-operations-feed-${suffix}"]`).join(',');
 const header = hook('header');
 const operation = hook('operation-root');
 const feed = Array.from(document.querySelectorAll(hook('root')))
   .find(el => el.getClientRects().length);
 const scope = feed || document;
 const selector = feed ? operation : '[data-operation-id], [data-qa-type="operation"]';
"""
READ = (
    "() => {"
    + _SELECTORS
    + """
 const result = [];
 const copies = new Map();
 let day = '';
 for (const r of scope.querySelectorAll(`${header},${selector}`)) {
   if (r.matches(header)) {
     const heading = r.querySelector('h2, [role="heading"], h3');
     day = r.querySelector('time[datetime]')?.dateTime || heading?.textContent.trim() || '';
     if (!day) {
       const label = r.cloneNode(true);
       label.querySelectorAll(hook('header-amount')).forEach(el => el.remove());
       day = label.textContent.trim();
     }
     if (!/^(сегодня|вчера|[0-9]{4}-)|[0-9]{1,2}\\s+[\u0430-\u044f]+/i.test(day)) day = '';
     continue;
   }
   if (!r.getClientRects().length || r.parentElement?.closest(selector)) continue;
   const text = key => r.querySelector(hook('operation-' + key) +
     `,[data-qa-type="${key}"],[data-field="${key}"]`)?.textContent.trim() || '';
   const link = r.closest('a[href]') || r.querySelector('a[href*="/mybank/operations/"]');
   const title = text('title') || text('description');
   const amount = text('amount');
   const stamp = r.querySelector('time')?.dateTime || r.dataset.date || day;
   if (!stamp || !title || !amount) continue;
   const href = link?.href || '';
   let key = r.dataset.operationId || '';
   if (feed && !key && !href) {
     const group = JSON.stringify([stamp, title, amount]);
     const occurrence = copies.get(group) || 0;
     copies.set(group, occurrence + 1);
     key = `anonymous:${occurrence}:${group}`;
   }
   result.push({href, key, stamp, title, amount,
     category: text('category') || text('subtitle'), mcc: text('mcc'),
     card: text('card').slice(-4), status: r.dataset.status || ''});
 }
 return result;
}"""
)
SCROLL = (
    "() => {"
    + _SELECTORS
    + """
 let box = scope.querySelector(selector)?.parentElement;
 while (box && !(box.scrollHeight > box.clientHeight &&
    /auto|scroll/.test(getComputedStyle(box).overflowY))) box = box.parentElement;
 box ||= document.scrollingElement;
 box.scrollBy(0, Math.max(1, Math.floor(box.clientHeight * 0.7)));
}"""
)
_MOSCOW = ZoneInfo("Europe/Moscow")
_MONTHS = [
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
]
_DAY = re.compile(r"\b(\d{1,2})\s+(" + "|".join(_MONTHS) + r")\b(?:,?\s+(\d{4})\b)?")


def _timestamp(label: str, today: date, end: date) -> datetime:
    """Use a bank-local heading for operations without a machine timestamp."""
    text = label.strip().lower()
    relative = re.match(r"(сегодня|вчера)\b", text)
    if relative:
        day = today - timedelta(days=int(relative[1] == "вчера"))
        return datetime.combine(day, datetime.min.time())
    match = _DAY.search(text)
    if match:
        month, day_number = _MONTHS.index(match[2]) + 1, int(match[1])
        year = (
            int(match[3])
            if match[3]
            else end.year - int((month, day_number) > (end.month, end.day))
        )
        return datetime.combine(date(year, month, day_number), datetime.min.time())
    stamp = datetime.fromisoformat(label)
    if stamp.tzinfo is not None:
        return stamp.astimezone(_MOSCOW).replace(tzinfo=None)
    return stamp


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

    def parse(self, today: date, end: date) -> tuple[str, SyncRow]:
        ref = operation_ref("tbank", self.href)
        key = self.key or (ref.partition(":")[2] if ref else self.href)
        if not key or not self.title or (ref and ref != f"tbank:{key}"):
            raise PublicConnectorError(ERROR)
        match = re.fullmatch(
            r"([+\u2212-])\s*(\d{1,3}(?:\s\d{3})+|\d+)(?:[,.](\d{1,2}))?\s*(?:₽|RUB)", self.amount
        )
        if not match:
            raise PublicConnectorError(ERROR)
        cents = int("".join(match[2].split())) * 100 + int((match[3] or "").ljust(2, "0"))
        stamp = _timestamp(self.stamp, today, end)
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


def _read_view(
    page: Page, seen: dict[str, SyncRow], prior: set[str], today: date, end: date
) -> set[str]:
    """Reject conflicting versions; only stable IDs can prove a missing overlap."""
    try:
        entries = _ENTRIES.validate_python(page.evaluate(READ))
        current: set[str] = set()
        for entry in entries:
            if entry.status and entry.status not in {"OK", "completed", "success"}:
                continue
            key, row = entry.parse(today, end)
            if key in current or seen.setdefault(key, row) != row:
                raise PublicConnectorError(ERROR)
            current.add(key)
        if current:
            if (
                prior
                and prior.isdisjoint(current)
                and not any(k.startswith("anonymous:") for k in current)
            ):
                raise PublicConnectorError(ERROR)
            prior = current
    except (ValueError, OverflowError):
        raise PublicConnectorError(ERROR) from None
    return prior


def read_feed(page: Page, plan: PullPlan | None, expected: str) -> list[SyncRow]:
    """Keep distinct operations, including identical payments, across recycled views."""
    seen: dict[str, SyncRow] = {}
    today = datetime.now(_MOSCOW).date()
    end = plan.period.end if plan else today
    deadline = monotonic() + MAX_SECONDS
    idle = 0
    prior: set[str] = set()
    for _ in range(MAX_VIEWS):
        check_location(page, expected)
        before = len(seen)
        prior = _read_view(page, seen, prior, today, end)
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
