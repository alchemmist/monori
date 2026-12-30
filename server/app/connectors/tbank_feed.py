# Copyright (c) 2026
"""
Bounded DOM reader for T-Bank. No export or network interception.
"""

import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from time import monotonic
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter

from monori.server.app.connectors.bank_links import ROUTES, operation_ref, tbank_operation_stamp
from monori.server.app.connectors.base import PublicConnectorError, SyncRow
from monori.server.app.connectors.diagnostics import Stage
from monori.server.app.connectors.periods import PullPlan
from monori.server.app.connectors.playwright import Page
from monori.server.app.value_types import bank_amount, card_from_metadata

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
 const visible = el => el.getClientRects().length;
 const feed = Array.from(document.querySelectorAll(hook('root')))
   .find(el => visible(el) && el.querySelector(operation)) ||
   Array.from(document.querySelectorAll('main'))
     .find(el => visible(el) && el.querySelector(operation));
 const scope = feed || document;
 const selector = `${operation},[data-operation-id],[data-qa-type="operation"]`;
"""
READ = (
    "(target) => {"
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
   const link = r.closest('a[href]') || r.querySelector('a[href*="__OPERATIONS_PATH__"]');
   const title = text('title') || text('description');
   const amount = text('amount');
   const stamp = r.querySelector('time')?.dateTime || r.dataset.date || day;
   if (!title || !amount) continue;
   const href = link?.href || '';
   const interactive = !href && r.dataset.interactive !== 'false' &&
     !r.matches('[disabled],[aria-disabled="true"],input,button[type="submit"]') &&
     !r.closest('form');
   if (!stamp && !interactive && !href.includes('operationTime=')) continue;
   let key = r.dataset.operationId || '';
   if (interactive && key) key = `anonymous:detail:id:${key}`;
   if (!key && !href) {
     const group = JSON.stringify([stamp, title, amount, text('card').slice(-4),
       text('category') || text('subtitle'), text('mcc'), r.dataset.status || '']);
     const occurrence = copies.get(group) || 0;
     copies.set(group, occurrence + 1);
     key = `anonymous:${interactive ? 'detail' : 'static'}:${occurrence}:${group}`;
   }
   if (target === key) {
     if (!interactive) return null;
     r.click();
     return key;
   }
   result.push({href, key, stamp, title, amount,
     category: text('category') || text('subtitle'), mcc: text('mcc'),
     card: text('card'), status: r.dataset.status || '',
     metadata: [text('payment-method'), text('subtitle'),
       ...Array.from(r.querySelectorAll('[aria-label],[alt],[title]'),
         el => [el.getAttribute('aria-label'), el.getAttribute('alt'), el.title].join(' '))
     ].join(' ')});
 }
 return target == null ? result : null;
}
""".replace("__OPERATIONS_PATH__", ROUTES["tbank"][1])
)
_SCROLL = (
    "() => {"
    + _SELECTORS
    + """
 let box = scope.querySelector(selector)?.parentElement;
 while (box && !(box.scrollHeight > box.clientHeight &&
    /auto|scroll/.test(getComputedStyle(box).overflowY))) box = box.parentElement;
 box ||= document.scrollingElement;
 const start = box.scrollTop;
 __ADVANCE__
 return box.scrollTop > start;
}
"""
)
SCROLL = _SCROLL.replace(
    "__ADVANCE__",
    'box.scrollBy({top: Math.max(1, Math.floor(box.clientHeight * 0.7)), behavior: "instant"});',
)
SCROLL_BOTTOM = _SCROLL.replace(
    "__ADVANCE__", 'box.scrollTo({top: box.scrollHeight, behavior: "instant"});'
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
    """
    Use a bank-local heading for operations without a machine timestamp.
    """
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
    metadata: str = ""

    def _amount(self) -> int:

        match = re.fullmatch(
            r"([+\u2212-])\s*(\d{1,3}(?:\s\d{3})+|\d+)(?:[,.](\d{1,2}))?\s*(?:₽|RUB)", self.amount
        )
        if not match:
            raise PublicConnectorError(ERROR)
        cents = bank_amount(match[1] + match[2] + ("." + match[3] if match[3] else ""))
        if cents is None:
            raise PublicConnectorError(ERROR)

        return cents

    def _identity(self) -> tuple[str, str | None]:

        ref = operation_ref("tbank", self.href)
        key = self.key or (ref.partition(":")[2] if ref else self.href)
        if ref and ref.startswith("tbank:detail:") and self.key == ref.split(":")[2]:
            key = ref.removeprefix("tbank:")
        if not key or not self.title or (ref and ref != f"tbank:{key}"):
            raise PublicConnectorError(ERROR)

        return key, ref

    def parse(self, today: date, end: date) -> tuple[str, SyncRow]:
        key, ref = self._identity()
        cents = self._amount()
        if not self.stamp and not (
            key.startswith("anonymous:detail:") or (ref and ref.startswith("tbank:detail:"))
        ):
            raise PublicConnectorError(ERROR)
        stamp = _timestamp(self.stamp, today, end).isoformat() if self.stamp else ""
        return key, SyncRow(
            stamp,
            cents,
            self.title,
            self.category,
            self.mcc,
            self.card
            if re.fullmatch(r"[0-9]{4}", self.card)
            else card_from_metadata(self.card or f"{self.metadata} {self.category}"),
            currency="RUB",
            bank_operation=ref,
        )


_ENTRIES = TypeAdapter(list[_Entry])


def _redirect_issue(path: str, operations: str) -> Stage:
    """Keep sign-in and unexpected operation subroutes out of the landing retry."""
    if path.startswith(f"{operations}/"):
        return "scope_subpath"
    if path == "/auth" or path.startswith("/auth/"):
        return "scope_auth"
    return "scope_path"


def scope_issue(current: str, expected: str) -> Stage | None:
    """Classify scope drift without exposing URLs, dates or account references."""
    actual = urlsplit(current)
    target = urlsplit(expected)
    if (actual.scheme, actual.netloc) != (target.scheme, target.netloc):
        return "scope_origin"
    operations = target.path.removesuffix("/")
    path = actual.path.removesuffix("/")
    if path == "/mybank" and not actual.query and not actual.fragment:
        return "scope_home"
    if path not in (operations, f"{operations}/feed"):
        return _redirect_issue(path, operations)
    return _scope_params(actual.query, target.query)


class MissingScopeError(PublicConnectorError):
    """The bank returned to its home page or dropped requested filters."""


def check_location(page: Page, expected: str) -> None:
    """Reject unexpected redirects or changes in scope."""
    if issue := scope_issue(page.url, expected):
        msg = "T-Bank did not retain the requested account and dates."
        if issue in ("scope_home", "scope_missing"):
            raise MissingScopeError(msg)
        raise PublicConnectorError(msg)


def _detail_ref(page: Page, key: str) -> str:
    """
    Click by freshly checked key and require a complete open/close cycle.
    """
    before = page.url
    expected = urlsplit(before)
    scope = parse_qs(expected.query, keep_blank_values=True)
    if {"operationId", "operationTime"}.intersection(scope) or page.evaluate(READ, key) != key:
        raise PublicConnectorError(ERROR)
    for _ in range(30):
        page.wait_for_timeout(100)
        actual = urlsplit(page.url)
        if actual[:3] != expected[:3] or actual.fragment:
            raise PublicConnectorError(ERROR)
        params = parse_qs(actual.query, keep_blank_values=True)
        ids = params.pop("operationId", [])
        times = params.pop("operationTime", [])
        if params != scope:
            raise PublicConnectorError(ERROR)
        if len(ids) == len(times) == 1:
            break
    else:
        raise PublicConnectorError(ERROR)
    ref = operation_ref(
        "tbank", f"{ROUTES['tbank'][1]}?operationId={ids[0]}&operationTime={times[0]}"
    )
    if not ref:
        raise PublicConnectorError(ERROR)
    return _close_detail(page, before, ref)


def _read_view(page: Page, today: date, end: date) -> dict[str, SyncRow]:
    """
    Parse one visible group without assuming occurrence keys survive scrolling.
    """
    try:
        current: dict[str, SyncRow] = {}
        for entry in _ENTRIES.validate_python(page.evaluate(READ)):
            if entry.status and entry.status not in {"OK", "completed", "success"}:
                continue
            key, row = entry.parse(today, end)
            if key in current:
                raise PublicConnectorError(ERROR)
            current[key] = row
    except (ValueError, OverflowError):
        raise PublicConnectorError(ERROR) from None
    return current


class FeedLimitError(PublicConnectorError):
    """The feed is incomplete. Only use its references to enrich a statement."""

    def __init__(self, resolved: dict[str, SyncRow]) -> None:
        """Keep already validated identities out of the public error text."""
        super().__init__("T-Bank operation feed reached its time limit or scroll limit.")
        self.resolved = resolved


def _resolve_view(
    page: Page, view: dict[str, SyncRow], plan: PullPlan | None, deadline: float
) -> dict[str, SyncRow]:
    """
    Resolve each anonymous occurrence before merging across recycled views.
    """
    resolved: dict[str, SyncRow] = {}
    for key, row in view.items():
        if monotonic() >= deadline:
            raise FeedLimitError(resolved)
        identity = key
        if _needs_detail(key, row, plan):
            ref = _detail_ref(page, key)
            identity = ref.removeprefix("tbank:")
            resolved_row = replace(row, bank_operation=ref)
        else:
            resolved_row = row
        if identity in resolved:
            raise PublicConnectorError(ERROR)
        stamp = tbank_operation_stamp(resolved_row.date, resolved_row.bank_operation)
        if stamp:
            resolved[identity] = replace(resolved_row, date=stamp)
    return resolved


def _merge_view(view: dict[str, SyncRow], seen: dict[str, SyncRow], prior: set[str]) -> set[str]:
    """
    Require overlap when stable anchors exist and reject conflicting values.
    """
    if view:
        if (
            prior
            and prior.isdisjoint(view)
            and not all(k.startswith("anonymous:") for k in prior.union(view))
        ):
            raise PublicConnectorError(ERROR)
        for key, row in view.items():
            if seen.setdefault(key, row) != row:
                raise PublicConnectorError(ERROR)
        prior = set(view)
    return prior


class FeedUnavailableError(PublicConnectorError):
    """No operations appeared; the statement export may still be available."""


def sample_detail_refs(page: Page, expected: str) -> set[str]:
    """Use actual detail routes to distinguish multiple identity fields in a response."""
    today = datetime.now(_MOSCOW).date()
    check_location(page, expected)
    view = _read_view(page, today, today)
    samples: set[str] = set()
    for key, row in list(view.items())[:5]:
        check_location(page, expected)
        if key.startswith("anonymous:detail:"):
            samples.add(_detail_ref(page, key))
        elif row.bank_operation and row.bank_operation.startswith("tbank:detail:"):
            samples.add(row.bank_operation)
    check_location(page, expected)
    return samples


def read_feed(page: Page, plan: PullPlan | None, expected: str) -> list[SyncRow]:
    """
    Keep distinct operations, including identical payments, across recycled views.
    """
    seen: dict[str, SyncRow] = {}
    today = datetime.now(_MOSCOW).date()
    end = plan.period.end if plan else today
    deadline = monotonic() + MAX_SECONDS
    idle = 0
    prior: set[str] = set()
    previous: dict[str, SyncRow] = {}
    for _ in range(MAX_VIEWS):
        check_location(page, expected)
        before = len(seen)
        view = _read_view(page, today, end)
        check_location(page, expected)
        if view == previous:
            view = {}
        else:
            previous = view
            view = _resolve_page((page, expected), view, plan, deadline, seen)
            check_location(page, expected)
        prior = _merge_view(view, seen, prior)
        idle = _next_idle(page, prior, idle, before, len(seen))
        limit = MAX_IDLE if seen else INITIAL_POLLS
        if idle >= limit:
            break
        if monotonic() >= deadline:
            raise FeedLimitError(seen)
        page.wait_for_timeout(POLL_MS)
    else:
        raise FeedLimitError(seen)
    if not seen:
        raise FeedUnavailableError(NOT_READY)
    return _feed_rows(seen, plan)


def _scope_params(query: str, expected: str) -> Stage | None:

    params = parse_qs(query, keep_blank_values=True)
    requested = parse_qs(expected)
    if params.keys() - requested.keys():
        return "scope_extra"
    for key, values in params.items():
        if values != requested[key]:
            return "scope_account" if key == "account" else "scope_dates"
    return "scope_missing" if params != requested else None


def _close_detail(page: Page, before: str, ref: str) -> str:

    page.wait_for_timeout(250)
    page.keyboard.press("Escape")
    for _ in range(20):
        page.wait_for_timeout(100)
        if page.url == before:
            return ref
    msg = "T-Bank did not return to the requested feed after closing an operation."
    raise PublicConnectorError(msg)


def _needs_detail(key: str, row: SyncRow, plan: PullPlan | None) -> bool:

    return key.startswith("anonymous:detail:") and (
        not row.date
        or plan is None
        or plan.period.contains(date.fromisoformat(row.date[:10]))
        or (
            row.date.endswith("T00:00:00")
            and (date.fromisoformat(row.date[:10]) - plan.period.end).days == 1
        )
    )


def _feed_rows(seen: dict[str, SyncRow], plan: PullPlan | None) -> list[SyncRow]:

    return [
        row
        for row in seen.values()
        if plan is None or plan.period.contains(datetime.fromisoformat(row.date).date())
    ]


def _resolve_page(
    location: tuple[Page, str],
    view: dict[str, SyncRow],
    plan: PullPlan | None,
    deadline: float,
    seen: dict[str, SyncRow],
) -> dict[str, SyncRow]:

    page, expected = location
    try:
        view = _resolve_view(page, view, plan, deadline)
    except FeedLimitError as cutoff:
        check_location(page, expected)
        _merge_view(cutoff.resolved, seen, set())
        raise FeedLimitError(seen) from None
    return view


def _next_idle(page: Page, prior: set[str], idle: int, before: int, after: int) -> int:
    advanced = bool(prior) and page.evaluate(SCROLL) is True
    return idle + 1 if before == after and not advanced else 0
