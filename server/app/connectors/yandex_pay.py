# Copyright (c) 2026

"""
Yandex Pay history connector and DOM parser.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
from time import monotonic
from typing import TYPE_CHECKING, ClassVar, Literal, cast, override
from zoneinfo import ZoneInfo

from monori.server.app.connectors.bank_links import detail_url, operation_ref
from monori.server.app.connectors.base import (
    ConnectorChallenge,
    ConnectorError,
    ConnectorParam,
    PublicConnectorError,
    SyncRow,
    register,
)
from monori.server.app.connectors.periods import PullPlan, SyncBatch, SyncCapabilities, SyncPeriod
from monori.server.app.connectors.playwright import (
    Element,
    FrameLocator,
    Locator,
    Page,
    PlaywrightConnector,
    PlaywrightError,
    PlaywrightTimeoutError,
)
from monori.server.app.sync_protocol import MAX_BATCH_ROWS
from monori.server.app.value_types import bank_amount, card_from_metadata

if TYPE_CHECKING:
    from monori.common import JsonValue
    from monori.server.app.connectors.diagnostics import Stage

MONTHS = {
    "января": 1,
    "февраля": 2,
    "марта": 3,
    "апреля": 4,
    "мая": 5,
    "июня": 6,
    "июля": 7,
    "августа": 8,
    "сентября": 9,
    "октября": 10,
    "ноября": 11,
    "декабря": 12,
    "янв.": 1,
    "февр.": 2,
    "мар.": 3,
    "апр.": 4,
    "июн.": 6,
    "июл.": 7,
    "авг.": 8,
    "сент.": 9,
    "окт.": 10,
    "нояб.": 11,
    "дек.": 12,
}
EN_MONTHS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}
AMOUNT_RE = re.compile(r"([+\-\N{MINUS SIGN}]?\s*[0-9][0-9\u00a0 ]*(?:[,.][0-9]{1,2})?)")
DATE_RE = re.compile(r"(\d{1,2})\s+([\u0410-\u042f\u0430-\u044fЁё]+)(?:\s+(\d{4}))?")
EN_DATE_RE = re.compile(r"([A-Za-z]+)\s+(\d{1,2})(?:,\s*(\d{4}))?")
MONTH_YEAR_RE = re.compile(r"([\u0410-\u042f\u0430-\u044fЁё.]+)\s*[•.\s]+(\d{4})")
AMOUNT_MISSING = "Yandex Pay transaction amount is missing"
DATE_MISSING = "Yandex Pay transaction date is missing"
ITEM_INVALID = "Yandex Pay transaction item has an unexpected structure"
PHONE_MISSING = "Yandex Pay phone is missing"
LOGIN_CREDENTIAL_MISSING = "Yandex Pay login credential is missing"
ACCOUNT_NOT_FOUND = "Yandex could not find the requested account"
AUTH_REJECTED = "Yandex rejected the password — check it and try again"
PIN_RESET_POLLS = 6
PIN_ENTER = "Enter your Yandex Pay PIN."
PIN_CONFIRM = "Confirm your Yandex Pay PIN."
PIN_REMEMBER = "remember:"
PIN_CREATE = "Create a Yandex Pay PIN."
PIN_REPEAT = (
    "Confirm your new PIN only if Yandex Pay asks you to repeat it. "
    "Check the screenshot first. Otherwise, cancel."
)
PIN_MISMATCH = "The PIN confirmation did not match. Restart sign-in."
PIN_INVALID = "Yandex Pay PIN must contain exactly four digits"
PIN_UNRECOGNIZED = "Yandex Pay showed a keypad, but Monori could not verify the PIN prompt."
PIN_UNCHANGED = (
    "Yandex Pay still shows the same PIN prompt. Monori did not resend the PIN. "
    "Check the Pay app before retrying."
)
PIN_INPUT_FAILED = "Yandex Pay PIN input is unavailable"
CODE_INPUT_FAILED = "Yandex Pay confirmation is no longer available. Restart sign-in."
HISTORY_READ_FAILED = "Yandex Pay could not read the history page. Retry the requested period."
PAY_ALERT = "Yandex Pay showed an alert after confirmation. Check the Pay app before retrying."
PAY_EXPIRED = "Yandex Pay reported an expired code. Restart sign-in for a new code."
PAY_REJECTED = "Yandex Pay rejected the confirmation code. Restart sign-in and use the latest code."
PAY_RESEND = re.compile(
    r"^(?:resend(?: (?:sms|code|sms code))?|send (?:sms|code) again|"
    r"(?:отправить|получить|запросить) (?:код |смс |sms )?(?:ещ[её] раз|повторно|снова)|"
    r"(?:повторно |снова )?(?:отправить|получить|запросить) (?:новый |другой )?(?:код|смс|sms))$",
    re.IGNORECASE,
)
PAY_RESEND_FAILED = "Yandex Pay could not resend the SMS. Check the Pay app before retrying."
PAY_ALERT_SELECTOR = (
    "[role='alertdialog']:visible, "
    "[role='alert']:not(:empty:not([aria-label],[aria-labelledby],[title],[tabindex])):visible"
)
LOGIN_FAILED = "Yandex ID login did not reach payment history"
NO_TRANSACTIONS = "Yandex Pay returned no transactions"
PAY_LABELS = ("Pay card", "Карта Пэй", "Pay", "Пэй")
SPLIT_LABELS = ("Split", "Сплит")
SOURCE_MENUS = ("All cards and accounts", "\u0412\u0441\u0435 карты и счета")
HISTORY_CONTROLS = PAY_LABELS + SPLIT_LABELS + SOURCE_MENUS
FILTER_MISSING = "Yandex Pay account history filter is unavailable"
HISTORY_FORMAT_CHANGED = "Yandex Pay history format changed"
CAPTCHA_REFRESH = "__refresh_captcha__"
PAY_CODE_LENGTH = 4
PAY_IDLE_POLLS = 3
CODE_RESEND = "__resend_yandex_code__"
MIN_TITLES = 2
HISTORY_VIEW_LIMIT = 200
HISTORY_TIMEOUT_SECONDS = 120
CARD_BUDGET_SECONDS = 90.0
HISTORY_POLL_MS = (150, 300, 600, 1200, 2400)


_VISIBLE_DETAILS = """
    const selector = 'dialog[open], [role="dialog"], [aria-modal="true"], [popover]:popover-open';
    const dialogs = [...document.querySelectorAll(selector)].filter(el =>
        el.getClientRects().length && getComputedStyle(el).visibility === 'visible' &&
        !el.closest('[aria-hidden="true"], [inert]'));
"""

_OPEN_DETAIL = (
    "expected => {"
    + _VISIBLE_DETAILS
    + """
    const target = new URL(expected);
    const current = new URL(location.href);
    const filter = current.searchParams.get('filterId');
    if (current.origin !== target.origin || current.pathname !== target.pathname ||
        current.searchParams.has('modal') || current.searchParams.getAll('filterId').length > 1 ||
        (filter && filter !== target.searchParams.get('filterId'))) return 'scope';
    if (dialogs.length) return 'busy';
    const links = document.querySelectorAll('main a[aria-haspopup="true"][href]');
    const matches = [...links].filter(a => {
        if (!URL.canParse(a.href)) return false;
        const url = new URL(a.href);
        return a.getClientRects().length && getComputedStyle(a).visibility === 'visible' &&
            (!a.target || a.target === '_self') && !a.hasAttribute('download') &&
            url.origin === target.origin && url.pathname === target.pathname && !url.hash &&
            url.searchParams.size === 2 && ['filterId', 'modal'].every(k =>
                url.searchParams.get(k) === target.searchParams.get(k));
    });
    if (matches.length !== 1) return 'links';
    matches[0].click();
    return 'opened';
}
"""
)

_DETAIL_CARD = (
    "() => {"
    + _VISIBLE_DETAILS
    + r"""
    const roots = dialogs.filter(el => !dialogs.some(other => other !== el && other.contains(el)));
    if (roots.length !== 1 || roots[0].querySelector('[aria-busy="true"]')) return null;
    const lines = roots[0].innerText.split(/\n+/).map(s => s.trim()).filter(Boolean);
    const labels = ['способ оплаты', 'карта списания', 'откуда списали', 'источник списания',
        'карта оплаты', 'чем оплачено', 'откуда списано', 'списано \u0441 карты',
        '\u0441 карты', 'payment method', 'paid with', 'charged to', 'payment card'];
    const source = new RegExp('^(?:' + labels.join('|') + ')(?:\\s*:\\s*|\\s+|$)', 'i');
    const tails = new Set();
    let found = false;
    for (const [i, line] of lines.entries()) {
        const label = line.match(source);
        if (!label) continue;
        found = true;
        const value = line.slice(label[0].length).trim() || lines[i+1] || '';
        for (const m of value.matchAll(/(?:[*•●]|[·xX]{2,})\s*([0-9]{4})(?!\d)/g)) tails.add(m[1]);
    }
    if (tails.size === 1) return '*' + [...tails][0];
    return found ? 'unmasked' : 'no_source';
}
"""
)


def _wait_for_card(page: Page, before: str, ref: str) -> tuple[str, Stage]:
    """Allow an asynchronously populated dialog to settle before reporting a missing source."""
    stage: Stage = "pay_card_no_navigation"
    for _ in range(12):
        page.wait_for_timeout(100)
        if page.url == before:
            continue
        if operation_ref("yandex_pay", page.url) != ref:
            raise PublicConnectorError(HISTORY_READ_FAILED)
        value = page.evaluate(_DETAIL_CARD)
        if isinstance(value, str) and re.fullmatch(r"\*[0-9]{4}", value):
            return value, "pay_card_found"
        if value == "unmasked":
            stage = "pay_card_missing"
        elif value == "no_source":
            stage = "pay_card_no_source"
        else:
            stage = "pay_card_no_dialog"
    return "", stage


def _detail_card(page: Page, ref: str) -> tuple[str, Stage]:
    """
    Require the requested modal and a complete return to the original history.

    Only follow a unique, visible history link from the selected source. Never
    navigate to a URL supplied by the page or click a payment action in a dialog.
    """
    before = page.url
    target = detail_url(ref)
    if not target:
        return "", "pay_card_scope"
    status = page.evaluate(_OPEN_DETAIL, target)
    if status == "busy":
        page.wait_for_timeout(350)
        if page.url != before:
            raise PublicConnectorError(HISTORY_READ_FAILED)
        status = page.evaluate(_OPEN_DETAIL, target)
    if status != "opened":
        if status == "scope":
            return "", "pay_card_scope"
        return "", "pay_card_busy" if status == "busy" else "pay_card_link"
    result = _wait_for_card(page, before, ref)
    if page.url == before:
        return "", "pay_card_no_navigation"
    if operation_ref("yandex_pay", page.url) != ref:
        raise PublicConnectorError(HISTORY_READ_FAILED)
    page.keyboard.press("Escape")
    for _ in range(10):
        page.wait_for_timeout(100)
        if page.url == before:
            return result
    raise PublicConnectorError(HISTORY_READ_FAILED)


class _HistoryHtmlParser(HTMLParser):
    """
    Extract visible transaction fields from a Yandex Pay history document.
    """

    def __init__(self) -> None:
        super().__init__()
        self.in_main = False
        self.in_heading = False
        self.in_item = False
        self.in_paragraph = False
        self.heading = ""
        self.heading_time = ""
        self.times: list[str] = []
        self.text = ""
        self.paragraphs: list[str] = []
        self.metadata: list[str] = []
        self.items: list[dict[str, JsonValue]] = []
        self.anchors: list[str] = []
        self.anchor = ""

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "main":
            self.in_main = True
        elif self.in_main and tag == "h3":
            self.in_heading = True
            self.heading_time = ""
            self.text = ""
        elif self.in_heading and tag == "time":
            self.heading_time = attributes.get("datetime") or ""
        elif self.in_main and tag == "a" and attributes.get("aria-haspopup") == "true":
            self.in_item = True
            self.anchor = attributes.get("href") or ""
            self.paragraphs = []
            self.metadata = []
        elif self.in_item and tag == "p":
            self.in_paragraph = True
            self.text = ""

        if self.in_item and (not self.in_paragraph or self.paragraphs):
            self.metadata.extend(
                attributes.get(key) or "" for key in ("aria-label", "alt", "title")
            )

    @override
    def handle_endtag(self, tag: str) -> None:
        if tag == "h3" and self.in_heading:
            self.heading = " ".join(self.text.split())
            self.in_heading = False
        elif tag == "p" and self.in_paragraph:
            self.paragraphs.append(" ".join(self.text.split()))
            self.in_paragraph = False
        elif tag == "a" and self.in_item:
            amount = next((value for value in self.paragraphs[1:] if AMOUNT_RE.search(value)), "")
            card = card_from_metadata(
                " ".join([p for p in self.paragraphs[1:] if p != amount] + self.metadata)
            )
            self.times.append(self.heading_time)
            self.anchors.append(self.anchor)
            self.items.append(
                {
                    "titles": cast("list[JsonValue]", self.paragraphs[:1]),
                    **({"card": card} if card else {}),
                    "amount": amount,
                    "date": self.heading,
                }
            )
            self.in_item = False
        elif tag == "main":
            self.in_main = False

    @override
    def handle_data(self, data: str) -> None:
        if self.in_heading or self.in_paragraph:
            self.text += data
        elif self.in_item:
            self.metadata.append(data)


def parse_history_html(value: str) -> list[dict[str, JsonValue]]:
    """
    Extract deterministic transaction records from saved Yandex Pay HTML.
    """
    parser = _HistoryHtmlParser()
    parser.feed(value)
    return parser.items


def parse_amount(value: str) -> int:
    """
    Parse a localized Yandex Pay amount into minor currency units.
    """
    match = AMOUNT_RE.fullmatch(value.strip().removesuffix("₽").strip())
    if match is None or (amount := bank_amount(match[1])) is None:
        raise ConnectorError(AMOUNT_MISSING)
    return amount


def parse_date(value: str, *, year: int, reference_date: date | None = None) -> str:
    """
    Parse a localized Yandex Pay date into an ISO timestamp.
    """
    normalized = value.strip().lower()
    today = reference_date or datetime.now(UTC).date()
    if normalized in {"сегодня", "today"}:
        result = today
    elif normalized in {"вчера", "yesterday"}:
        result = today - timedelta(days=1)
    else:
        match = DATE_RE.search(normalized)
        if match is not None and match.group(2) in MONTHS:
            result = date(
                int(match.group(3) or year),
                MONTHS[match.group(2)],
                int(match.group(1)),
            )
        else:
            english = EN_DATE_RE.search(normalized)
            if english is not None and english.group(1) in EN_MONTHS:
                result = date(
                    int(english.group(3) or year),
                    EN_MONTHS[english.group(1)],
                    int(english.group(2)),
                )
            else:
                month_year = MONTH_YEAR_RE.search(normalized)
                if month_year is None or month_year.group(1) not in MONTHS:
                    raise ConnectorError(DATE_MISSING)
                result = date(int(month_year.group(2)), MONTHS[month_year.group(1)], 1)
    return f"{result.isoformat()}T00:00:00"


def parse_payment_item(
    titles: list[str], descriptions: list[str], *, year: int, reference_date: date | None = None
) -> SyncRow:
    """
    Convert one Yandex Pay history item into a sync row.
    """
    if len(titles) < MIN_TITLES or not descriptions:
        raise ConnectorError(ITEM_INVALID)
    return SyncRow(
        date=parse_date(descriptions[0], year=year, reference_date=reference_date),
        amount=parse_amount(titles[1]),
        description=titles[0].strip(),
        bank_category="",
        mcc="",
        card="",
        currency="RUB",
    )


def history_years(
    headings: list[str], *, year: int, reference_date: date | None = None
) -> list[int]:
    """
    Return the calendar year for each descending history date heading.
    """
    result: list[int] = []
    current_year = year
    today = reference_date or datetime.now(UTC).date()
    previous = (today.month, today.day) if year == today.year else None
    for heading in headings:
        normalized = heading.strip().lower()
        date_match = DATE_RE.search(normalized)
        english_match = EN_DATE_RE.search(normalized)
        month_day: tuple[int, int] | None
        if date_match is not None and date_match.group(2) in MONTHS:
            month_day = (MONTHS[date_match.group(2)], int(date_match.group(1)))
            explicit_year = date_match.group(3)
        elif english_match is not None and english_match.group(1) in EN_MONTHS:
            month_day = (EN_MONTHS[english_match.group(1)], int(english_match.group(2)))
            explicit_year = english_match.group(3)
        else:
            relative = today - timedelta(days=1 if normalized in {"вчера", "yesterday"} else 0)
            if normalized in {"сегодня", "today", "вчера", "yesterday"}:
                explicit_year = str(relative.year)
                month_day = (relative.month, relative.day)
            else:
                month_day = None
                explicit_year = None
        if explicit_year is not None:
            current_year = int(explicit_year)
        elif month_day is not None and previous is not None and month_day > previous:
            current_year -= 1
        result.append(current_year)
        if month_day is not None:
            previous = month_day
    return result


def history_pilot_capabilities() -> SyncCapabilities | None:
    """Keep the unverified feed out of the default sync path."""
    if os.getenv("MONORI_YANDEX_HISTORY_PILOT") != "1":
        return None
    return SyncCapabilities(
        timezone=ZoneInfo("Europe/Moscow"),
        selection="newest_first",
        history="unknown",
        resume="replay",
    )


@dataclass(frozen=True, slots=True)
class _Payment:
    day: date
    row: SyncRow = field(repr=False)
    anchor: str = field(repr=False)


class StalledPinError(PublicConnectorError):
    """
    Leave the login loop before checking whether the session was established.
    """


class _UncertainHistoryError(Exception):
    """Stop without certifying an ambiguous year or page transition."""

    def __init__(self, stage: Stage = "feed_overlap") -> None:
        super().__init__(stage)
        self.stage = stage


def _dated_heading(heading: str, today: date, machine: str) -> date:
    """
    Use the current Moscow year for unlabelled dates unless a matching date stamp exists.
    """
    label = heading.lower()
    stamp = (
        date.fromisoformat(machine)
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", machine)
        else None
    )
    year = today.year
    if label not in {"today", "yesterday", "сегодня", "вчера"}:
        match = DATE_RE.fullmatch(label) or EN_DATE_RE.fullmatch(label)
        if match is None:
            raise _UncertainHistoryError(stage="feed_heading_unknown")
        if not match.group(3) and stamp:
            year = stamp.year
    parsed = date.fromisoformat(parse_date(label, year=year, reference_date=today)[:10])
    if stamp is not None and stamp != parsed:
        raise _UncertainHistoryError(stage="feed_date_conflict")
    return parsed


def _viewport(
    html: str, today: date, previous: list[_Payment]
) -> tuple[list[_Payment], Stage | None]:
    parser = _HistoryHtmlParser()
    parser.feed(html)
    parser.close()
    if parser.in_item or parser.in_heading:
        raise PublicConnectorError(HISTORY_FORMAT_CHANGED)
    known = {item.anchor: item.day for item in previous if item.anchor}
    items: list[_Payment] = []
    day: date | None = None
    for raw, anchor, machine in zip(parser.items, parser.anchors, parser.times, strict=True):
        titles = raw["titles"]
        amount = str(raw["amount"])
        heading = str(raw["date"])
        if (
            not isinstance(titles, list)
            or not titles
            or not titles[0]
            or not AMOUNT_RE.fullmatch(amount.removesuffix("₽").strip())
        ):
            raise PublicConnectorError(HISTORY_FORMAT_CHANGED)
        try:
            if heading:
                day = _dated_heading(heading, today, machine)
            elif day is None:
                day = known.get(anchor)
            if day is None:
                return items, "feed_heading_missing"
            row = SyncRow(
                f"{day.isoformat()}T00:00:00",
                parse_amount(amount),
                str(titles[0]),
                "",
                "",
                str(raw.get("card", "")),
                currency="RUB",
                bank_operation=operation_ref("yandex_pay", anchor),
            )
        except _UncertainHistoryError as error:
            return items, error.stage
        except (ValueError, ConnectorError):
            raise PublicConnectorError(HISTORY_FORMAT_CHANGED) from None
        if day > today or (items and day > items[-1].day):
            return items, "feed_order"
        items.append(_Payment(day, row, anchor))
    return items, None


def _new_payments(previous: list[_Payment], current: list[_Payment]) -> list[_Payment]:
    """Require a unique shared tail link as an in-memory anchor, not a transaction ID."""
    if not previous:
        return current
    if not current or previous == current:
        return []
    tail = previous[-1].anchor
    matches = [i for i, item in enumerate(current) if item.anchor == tail]
    if (
        not tail
        or tail == "#"
        or len(matches) != 1
        or any(item.anchor == tail for item in previous[:-1])
    ):
        raise _UncertainHistoryError
    overlap = matches[0] + 1
    if current[:overlap] != previous[-overlap:]:
        raise _UncertainHistoryError
    return current[overlap:]


@dataclass(slots=True)
class _Feed:
    window: SyncPeriod
    previous: list[_Payment] = field(default_factory=list)
    rows: list[SyncRow] = field(default_factory=list, repr=False)
    closed: int = 0
    day_anchors: set[str] = field(default_factory=set, repr=False)

    def observe(self, html: str, today: date) -> Literal["wait", "scroll", "stop"]:
        current, boundary = _viewport(html, today, self.previous)
        action = self._consume(current)
        if boundary and action != "stop":
            raise _UncertainHistoryError(boundary)
        return action

    def _consume(self, current: list[_Payment]) -> Literal["wait", "scroll", "stop"]:
        fresh = _new_payments(self.previous, current)
        if not fresh:
            return "wait"
        last = self.previous[-1].day if self.previous else None
        for item in fresh:
            if item.day != last:
                self.closed = len(self.rows)
                last = item.day
                self.day_anchors.clear()
            if item.anchor:
                if item.anchor in self.day_anchors:
                    raise _UncertainHistoryError
                self.day_anchors.add(item.anchor)
            if self.window.start is not None and item.day < self.window.start:
                return "stop"
            if self.window.contains(item.day):
                if len(self.rows) >= MAX_BATCH_ROWS:
                    return "stop"
                self.rows.append(replace(item.row))
        self.previous = current
        return "scroll"

    def result(self) -> SyncBatch:
        """Withhold the trailing day because it may continue on the next page."""
        return SyncBatch(window=self.window, rows=tuple(self.rows[: self.closed]))


@register
class YandexPayConnector(PlaywrightConnector):
    """
    Synchronize transactions from the authenticated Yandex Pay history.
    """

    bank = "yandex_pay"
    kind = "playwright"
    label = "Yandex Pay (browser sync)"
    debug_name = "yandex-pay"
    checkpoint_login = True
    _pending_pin: str | None = None
    _created_pin: str | None = None
    _submitted_pin = False
    _pay_typed = False
    capabilities = history_pilot_capabilities()
    single_source = True
    connection_params: ClassVar[list[ConnectorParam]] = [
        ConnectorParam(name="phone", label="Phone", required=True),
        ConnectorParam(
            name="yandex_account",
            label="Yandex account email or login (optional)",
        ),
        ConnectorParam(name="password", label="Password", secret=True, required=True),
    ]
    account_params: ClassVar[list[ConnectorParam]] = []
    TRANSACTIONS_URL = "https://bank.yandex.ru/my/transactions-history"
    HISTORY_URL = "https://bank.yandex.ru/my/history"
    PIN_PANEL = "[class*='LoginPage-module__pinAuthContent'] section.authUi"
    FILTER_LABELS: ClassVar[tuple[str, ...]] = PAY_LABELS
    OTHER_LABELS: ClassVar[tuple[str, ...]] = SPLIT_LABELS
    use_transactions_page = True
    CODE_METHOD_LABELS = (
        "Let's do SMS instead",
        "Получить код по \u0421\u041c\u0421",
        "Получить код через \u0421\u041c\u0421",
        "Отправить код по \u0421\u041c\u0421",
        "Get code via push",
        "Получить код в приложении",
    )

    @override
    def ensure_logged_in(self, page: Page) -> None:
        """
        Authenticate with Yandex ID when the saved browser session expired.
        """
        self._submitted_pin = False
        try:
            self._authenticate(page)
            if (
                self._pending_pin
                and page.url.partition("?")[0] == self.HISTORY_URL
                and not page.locator(
                    "input:visible, [aria-invalid='true']:visible, " + PAY_ALERT_SELECTOR
                ).count()
                and any(
                    label.strip() in self.FILTER_LABELS
                    for label in page.locator("main:visible button:visible").all_inner_texts()
                )
            ):
                self.session = {**(self.session or {}), "pay_pin": self._pending_pin}
        finally:
            self._pending_pin = self._created_pin = None

    def _authenticate(self, page: Page) -> None:
        try:
            self._login(page)
        except StalledPinError:
            if not self._recover_pin_history(page):
                raise PublicConnectorError(PIN_UNCHANGED) from None
        except PlaywrightError:
            self.journey.mark("browser_error")
            raise PublicConnectorError(LOGIN_FAILED) from None

    def _recover_pin_history(self, page: Page) -> bool:
        """
        Probe the same session once, outside the authentication loop. Never drive a new form.
        """
        blockers = (
            "iframe:visible, [aria-busy='true']:visible, "
            f"[aria-invalid='true']:visible, {PAY_ALERT_SELECTOR}"
        )
        dialogs = ":is(dialog, [role='dialog']):visible"
        try:
            if not page.url.startswith("https://bank.yandex.ru/"):
                self.journey.mark("pay_offsite")
                return False
            if self._pin_prompt(page) != "Enter your Yandex Pay PIN.":
                self.journey.mark("pay_pin_not_entry")
                return False
            guards: tuple[tuple[str, Stage], ...] = (
                (f"[aria-invalid='true']:visible, {PAY_ALERT_SELECTOR}", "pay_alert"),
                ("[aria-busy='true']:visible", "pay_busy"),
                ("iframe:visible", "pay_frame"),
                (f"{dialogs}:not(:has(input[inputmode='none']:visible))", "pay_dialog"),
                ("input:not([inputmode='none']):visible", "pay_other_input"),
            )
            for selector, stage in guards:
                if page.locator(selector).count():
                    self.journey.mark(stage)
                    return False
            self.journey.mark("pay_pin_history_check")
            self._open_login_history(page)
            for _ in range(10):
                self.pause(page, 300)
                if (
                    page.url.partition("?")[0] != self.HISTORY_URL
                    or page.locator(f"input:visible, {dialogs}, {blockers}").count()
                ):
                    return False
                labels = page.locator("main:visible button:visible").all_inner_texts()
                if any(label.strip() in HISTORY_CONTROLS for label in labels):
                    self.journey.mark("pay_pin_history_ready")
                    return True
        except PlaywrightError:
            self.journey.mark("pay_pin_browser_error")
        return False

    def _open_login_history(self, page: Page) -> None:
        try:
            page.goto(self.HISTORY_URL, wait_until="domcontentloaded")
        except PlaywrightTimeoutError:
            self.journey.mark("navigation_timeout")
            if (
                page.url.partition("?")[0] != self.HISTORY_URL
                or page.query_selector("main") is None
            ):
                raise

    def pay_blocker(self, page: Page) -> Stage:
        """
        Identify a blocking control without recording any page text or values.
        """
        checks: tuple[tuple[str, Stage], ...] = (
            (f"{self.PIN_PANEL}:visible", "pay_pin_panel"),
            ("input[inputmode='none']:visible", "pay_keypad_input"),
            ("input[type='password']:visible", "pay_password_input"),
            ("input:visible", "pay_other_input"),
            ("dialog:visible, [role='dialog']:visible", "pay_dialog"),
            ("[aria-busy='true']:visible", "pay_busy"),
            ("iframe:visible", "pay_frame"),
            (PAY_ALERT_SELECTOR, "pay_alert"),
        )
        return next(
            (stage for selector, stage in checks if page.locator(selector).count()),
            "pay_prompt_visible",
        )

    def _idle_pay_page(self, page: Page) -> bool:
        """
        Never navigate away from another origin, an interactive form or a busy page.
        """
        if not page.url.startswith("https://bank.yandex.ru/"):
            self.journey.mark("pay_offsite")
            return False
        if page.locator(
            "input:visible, iframe:visible, dialog:visible, [role='dialog']:visible, "
            f"[aria-busy='true']:visible, {PAY_ALERT_SELECTOR}"
        ).count():
            self.journey.mark(self.pay_blocker(page))
            return False
        self.journey.mark("pay_idle")
        return True

    def _pay_error(self, page: Page, scope: Page | FrameLocator) -> str | None:
        if not self._pay_typed or not page.url.startswith("https://bank.yandex.ru/"):
            return None
        alerts = scope.locator(f"{PAY_ALERT_SELECTOR}, [aria-live]:visible")
        if not alerts.count():
            return None

        def matches(pattern: str) -> bool:
            expression = re.compile(pattern, re.IGNORECASE)
            return bool(alerts.filter(has_text=expression).count()) or any(
                scope.get_by_role(role, name=expression).count()
                for role in ("alert", "alertdialog")
            )

        if matches(
            r"срок действия кода ист[её]к|код (?:устарел|просрочен|ист[её]к)|"
            r"code (?:has )?expired"
        ):
            self.journey.mark("pay_code_expired")
            return PAY_EXPIRED
        if matches(
            r"неверный код|код (?:введ[её]н )?неверн|неправильный код|"
            r"(?:invalid|incorrect) code"
        ):
            self.journey.mark("pay_code_rejected")
            return PAY_REJECTED

        return None

    @staticmethod
    def _resend_control(scope: Page | FrameLocator) -> Locator | None:
        for role in ("button", "link"):
            control = scope.get_by_role(role, name=PAY_RESEND)
            if control.count() == 1:
                return control
        return None

    def _recover_pay_code(self, page: Page, scope: Page | FrameLocator) -> bool:
        error = self._pay_error(page, scope)
        if not error:
            return False
        control = self._resend_control(scope)
        if not control:
            if error == PAY_REJECTED and self.drive_code_step(page, scope, rejected=True):
                for _ in range(10):
                    self.pause(page, 500)
                    if self._pay_error(page, scope) != PAY_REJECTED:
                        return True
            raise PublicConnectorError(error)
        url = page.url
        prompt = (
            "Your Yandex Pay code expired. Select Resend SMS to request a new code."
            if error == PAY_EXPIRED
            else "Yandex Pay rejected the code. Select Resend SMS to request a new code."
        )
        try:
            button = control.element_handle(timeout=2000)
            try:
                answer = self.ask_sms(
                    ConnectorChallenge(
                        kind="code", prompt=prompt, code_length=PAY_CODE_LENGTH, can_resend=True
                    )
                )
                if answer != CODE_RESEND:
                    raise PublicConnectorError(error)
                if page.url != url or not button.is_visible():
                    return True
                if self._pay_error(page, scope) != error:
                    return True
                button.click(timeout=70000)
                self._pay_typed = False
                self.journey.mark("pay_resend")
                self.pause(page, 1000)
            finally:
                button.dispose()
        except PlaywrightError:
            raise PublicConnectorError(PAY_RESEND_FAILED) from None
        return True

    def _pay_retry(self, page: Page) -> bool:
        if not self._pay_typed:
            return False
        if self._recover_pay_code(page, page):
            return True
        iframe = page.locator("iframe")
        return bool(iframe.count() and self._recover_pay_code(page, iframe.first.content_frame))

    def _login_history_ready(self, page: Page, *, reopened: bool) -> bool:
        if page.url.partition("?")[0] != self.HISTORY_URL or page.query_selector("main") is None:
            return False
        if not reopened or not self._pay_typed:
            return True
        return any(page.get_by_text(label, exact=True).count() for label in HISTORY_CONTROLS)

    def _login(self, page: Page) -> None:
        self._pay_typed = False
        self._open_login_history(page)
        self.pause(page, 1500)
        reopened = False
        idle_url = ""
        idle = 0
        for _ in range(30):
            if self._pay_retry(page):
                idle = 0
                continue
            if self.drive_pin_step(page):
                idle = 0
                self.pause(page, 1500)
                continue
            if self._login_history_ready(page, reopened=reopened):
                return
            if self._handle_login_form(page):
                self._created_pin = self._pending_pin = None
                idle = 0
                continue
            if self._pay_typed and not reopened:
                url = page.url
                idle = idle + 1 if idle_url == url else 1
                idle_url = url
                if not self._idle_pay_page(page):
                    idle = 0
                if idle >= PAY_IDLE_POLLS:
                    reopened = True
                    self.journey.mark("pay_reopen")
                    self._open_login_history(page)
            elif not reopened and page.url.partition("?")[0] in {
                "https://bank.yandex.ru/",
                "https://bank.yandex.ru/my",
                "https://bank.yandex.ru/my/",
            }:
                reopened = True
                self.journey.mark("history_redirect")
                self._open_login_history(page)
            self.pause(page, 1500)
        reason = {
            "pay_alert": PAY_ALERT,
            "pay_keypad_input": PIN_UNRECOGNIZED,
            "pay_busy": "Yandex Pay was still loading. Retry sign-in later.",
            "pay_dialog": "Yandex Pay is waiting for a dialog. Check the Pay app before retrying.",
            "pay_frame": "Yandex Pay showed an unrecognized embedded sign-in form.",
            "pay_other_input": "Yandex Pay is waiting for an unrecognized input.",
        }.get(self.journey.last or "", LOGIN_FAILED)
        self.journey.mark("login_exhausted")
        raise PublicConnectorError(reason)

    def _handle_login_form(self, page: Page) -> bool:
        if "/auth/suggest" in page.url and self.choose_suggested_account(page):
            return True
        if self.choose_code_method(page):
            return True
        if not self.drive_auth_step(page):
            return False
        self.pause(page, 1500)
        return True

    @staticmethod
    def _pin_prompt(page: Page) -> str | None:
        """
        Classify the visible keypad in one DOM snapshot, returning no bank text or field values.
        """
        action = page.evaluate(
            r"""() => {
                const visible = el => el.getClientRects().length &&
                    getComputedStyle(el).visibility === 'visible' && !el.closest('[inert]');
                const inputs = document.querySelectorAll('input[inputmode="none"]');
                const fields = [...inputs].filter(visible);
                if (fields.length !== 1) return null;
                const field = fields[0];
                const boundary = 'form, dialog, [role="dialog"], [role="alertdialog"], body';
                const root = field.closest(boundary);
                if (!root || field.disabled) return null;
                const local = el => visible(el) && el.closest(boundary) === root;
                const otp = root.querySelectorAll('input[autocomplete~="one-time-code" i]');
                if ([...otp].some(local)) return null;
                const captions = [field.getAttribute('aria-label') || ''];
                for (const id of (field.getAttribute('aria-labelledby') || '').split(/\s+/)) {
                    const el = document.getElementById(id);
                    if (el && local(el)) captions.push(el.innerText || "");
                }
                const selector = 'h1,h2,h3,[role="heading"],label,p,span,div:not(:has(*))';
                for (const el of root.querySelectorAll(selector)) {
                    if (local(el) && !el.closest('button,a,nav,[role="button"]'))
                        captions.push(el.innerText || "");
                }
                const rules = [
                    ['enter', /^(?:введите|enter) /i],
                    ['create', /^(?:придумайте|создайте|create|set) /i],
                    ['confirm', /^(?:повторите|подтвердите|repeat|confirm) /i],
                ];
                const pin = new RegExp(
                    '^(?:(?:your|a|the|свой|новый) )?' +
                    '(?:(?:пин|pin)(?:[- ]?(?:код|code))?(?: для входа)?|код[- ]пароль|' +
                    'код (?:для )?входа|код доступа|passcode)' +
                    '(?: (?:в |для |от )?(?:яндекс пэй|пэй|yandex pay))?[.!:]?$', 'i'
                );
                const actions = new Set();
                let repeat = false;
                for (const raw of captions) {
                    const text = raw.replace(/[\u2010-\u2014]/g, '-').replace(/\s+/g,' ').trim();
                    if (/(?:sms|смс|код из|verification code|one[- ]time code)/i.test(text))
                        return null;
                    const again = /^введите (?:тот же )?(?:код|код-пароль|пин|pin) /i;
                    if ((again.test(text) && /^ещ[её] раз[.!:]?$/i.test(text.replace(again,''))) ||
                        /^(?:повторите код|enter (?:your )?pin again)[.!:]?$/i.test(text))
                        repeat = true;
                    for (const [action, verb] of rules) {
                        if (verb.test(text) && pin.test(text.replace(verb, '')))
                            actions.add(action);
                    }
                }
                if (actions.has('create') && !actions.has('enter') &&
                    (repeat || actions.has('confirm')))
                    return 'confirm';
                return actions.size === 1 ? [...actions][0] : null;
            }"""
        )
        if action == "enter":
            return PIN_ENTER
        if action == "create":
            return PIN_CREATE
        if action == "confirm":
            return PIN_CONFIRM
        return None

    @staticmethod
    def _empty_pin_field(page: Page) -> bool:
        return (
            page.evaluate(
                """
            () => {
                const visible = el => el.getClientRects().length &&
                    getComputedStyle(el).visibility === 'visible';
                const fields = [...document.querySelectorAll('input')].filter(visible);
                return fields.length === 1 && fields[0].inputMode === 'none' &&
                    fields[0].value === '' && !fields[0].disabled;
            }
            """
            )
            is True
            and not page.locator(
                "iframe:visible, [aria-invalid='true']:visible, [aria-busy='true']:visible, "
                ":is(dialog,[role='dialog']):visible:not(:has(input[inputmode='none']:visible)), "
                f"{PAY_ALERT_SELECTOR}"
            ).count()
        )

    def _wait_for_keypad_change(
        self, page: Page, node: Element, url: str, prompt: str, *, creating: bool
    ) -> bool:
        self.journey.mark("pay_pin_wait")
        empty_polls = 0
        for _ in range(40):
            self.pause(page, 500)
            if page.url != url or not node.is_visible() or self._pin_prompt(page) != prompt:
                return False
            empty_polls = empty_polls + 1 if creating and self._empty_pin_field(page) else 0
            if empty_polls >= PIN_RESET_POLLS:
                return True
        self.journey.mark("pay_pin_unchanged")
        raise StalledPinError(PIN_UNCHANGED)

    def _type_pin(self, page: Page, node: Element, url: str, value: str) -> None:
        buttons = page.locator("button:visible, [role='button']:visible")
        keys = [label.strip() for label in buttons.all_inner_texts()]
        if all(keys.count(key) == 1 for key in "0123456789"):
            self.journey.mark("pay_pin_buttons")
            for digit in value:
                if page.url != url or not node.is_visible():
                    return
                buttons.filter(has_text=re.compile(rf"^\s*{digit}\s*$")).click(timeout=5000)
        else:
            self.journey.mark("pay_pin_keyboard")
            node.type(value, delay=100, timeout=5000)

    def _pin_answer(self, page: Page, prompt: str) -> str:
        created, self._created_pin = self._created_pin, None
        if self._submitted_pin and prompt != PIN_REPEAT:
            if prompt != PIN_CONFIRM or not created or not self._empty_pin_field(page):
                raise PublicConnectorError(PIN_UNCHANGED)
            return created
        saved = (self.session or {}).get("pay_pin")
        if prompt in (PIN_ENTER, PIN_CREATE) and saved is not None:
            if self.session:
                self.session.pop("pay_pin", None)
            self._checkpoint_cookies()
            if self._checkpoint:
                self._checkpoint.pop("pay_pin", None)
            if (
                prompt == PIN_ENTER
                and not self._pay_typed
                and isinstance(saved, str)
                and re.fullmatch(r"[0-9]{4}", saved)
                and self._empty_pin_field(page)
            ):
                self._pending_pin = saved
                return saved
        value = self.ask_sms(ConnectorChallenge(kind="pin", prompt=prompt, code_length=4))
        if prompt == PIN_REPEAT and created and value != created:
            raise PublicConnectorError(PIN_MISMATCH)
        if prompt in (PIN_ENTER, PIN_CREATE) and value.startswith(PIN_REMEMBER):
            value = value.removeprefix(PIN_REMEMBER)
            self._pending_pin = value
        return value

    def _keypad_step(self, page: Page) -> bool:
        field = page.locator("input[inputmode='none']:visible:not([autocomplete='one-time-code'])")
        if field.count() != 1:
            return False
        prompt = self._pin_prompt(page)
        if not prompt:
            self.journey.mark("pay_keypad_input")
            return False
        url = page.url
        try:
            node = field.element_handle(timeout=2000)
            try:
                for repeat in (False, True):
                    self.journey.mark("pay_pin_repeat" if repeat else "pin")
                    question = PIN_REPEAT if repeat else prompt
                    value = self._pin_answer(page, question)
                    if re.fullmatch(r"[0-9]{4}", value) is None:
                        raise PublicConnectorError(PIN_INVALID)
                    if (
                        page.url != url
                        or not node.is_visible()
                        or self._pin_prompt(page) != prompt
                        or field.count() != 1
                        or node.get_attribute("inputmode") != "none"
                        or (repeat and not self._empty_pin_field(page))
                    ):
                        self._pending_pin = None
                        if repeat:
                            raise PublicConnectorError(PIN_INPUT_FAILED)
                        return True
                    self._submitted_pin = True
                    if question == PIN_CREATE:
                        self._created_pin = value
                    self._type_pin(page, node, url, value)
                    del value
                    if not self._wait_for_keypad_change(
                        page, node, url, prompt, creating=not repeat and prompt == PIN_CREATE
                    ):
                        break
            finally:
                node.dispose()
        except PlaywrightError:
            self.journey.mark("pay_pin_browser_error")
            raise PublicConnectorError(PIN_INPUT_FAILED) from None
        return True

    def _panel_answer(self, page: Page, heading: str) -> str:
        """Apply the same one-use saved PIN checks to the desktop panel."""
        recognized = self._pin_prompt(page)
        self.journey.mark("pin")
        if recognized == PIN_ENTER and (self.session or {}).get("pay_pin") is not None:
            value = self._pin_answer(page, recognized)
            if self._pin_prompt(page) != recognized or not self._empty_pin_field(page):
                self._pending_pin = None
                raise PublicConnectorError(PIN_INPUT_FAILED)
            self._submitted_pin = True
            return value
        if self._submitted_pin and recognized == PIN_ENTER:
            raise PublicConnectorError(PIN_UNCHANGED)
        return self.ask_sms(
            ConnectorChallenge(kind="pin", prompt=recognized or heading, code_length=4)
        )

    def drive_pin_step(self, page: Page) -> bool:
        """
        Use the bank's visible keypad or send key events to its desktop PIN field.
        """
        if not page.url.startswith("https://bank.yandex.ru/"):
            return False
        field = page.locator(f"{self.PIN_PANEL} input[inputmode='none']:visible")
        if field.count() != 1:
            restored = bool(self.session and self.session.get("cookies"))
            return (self._pay_typed or restored) and self._keypad_step(page)
        headings = page.locator(f"{self.PIN_PANEL} h1").all_inner_texts()
        if not headings or not headings[0].strip():
            return False
        value = self._panel_answer(page, headings[0].strip())
        if re.fullmatch(r"[0-9]{4}", value) is None:
            raise PublicConnectorError(PIN_INVALID)
        if not page.url.startswith("https://bank.yandex.ru/"):
            raise PublicConnectorError(PIN_INPUT_FAILED)
        if field.count() != 1 or page.locator(f"{self.PIN_PANEL} h1").all_inner_texts() != headings:
            self._pending_pin = None
            return False
        buttons = page.locator(f"{self.PIN_PANEL} button:visible")
        labels = buttons.all_inner_texts()
        keys = [re.sub(r"[^0-9]", "", label) for label in labels]
        try:
            if all(keys.count(key) == 1 for key in "0123456789"):
                for digit in value:
                    buttons.nth(keys.index(digit)).click(timeout=5000)
            else:
                field.press_sequentially(value, delay=100, timeout=5000)
        except PlaywrightError:
            raise PublicConnectorError(PIN_INPUT_FAILED) from None
        return True

    def choose_suggested_account(self, page: Page) -> bool:
        """
        Select the requested account Yandex ID associates with the submitted phone.
        """
        self.journey.mark("account_picker")
        account = self.credentials.get("yandex_account")
        account = account.strip() if isinstance(account, str) else ""
        login, separator, domain = account.partition("@")
        if not separator or domain.lower() in {"yandex.ru", "yandex.com", "ya.ru"}:
            pattern = re.escape(login) + r"(?:@(?:yandex\.ru|yandex\.com|ya\.ru))?"
        else:
            pattern = re.escape(account.strip())
        candidate = page.locator(
            "button.AccountSuggestList-select-button .UserLogin-loginElement"
        ).filter(has_text=re.compile(rf"^\s*{pattern}\s*$", re.IGNORECASE))
        if not login or candidate.count() != 1:
            cards = page.locator("button.AccountSuggestList-select-button")
            labels = cards.all_inner_texts()
            if not labels:
                raise PublicConnectorError(ACCOUNT_NOT_FOUND)
            options = [
                " ".join(label.split()) or f"Account {i}" for i, label in enumerate(labels, 1)
            ]
            answer = self.ask_sms(
                ConnectorChallenge(
                    kind="account", prompt="Select your Yandex account.", accounts=options
                )
            )
            choices = {str(i + 1): i for i in range(len(labels))}
            if answer not in choices or cards.all_inner_texts() != labels:
                raise PublicConnectorError(ACCOUNT_NOT_FOUND)
            candidate = cards.nth(choices[answer])
        candidate.click(timeout=5000)
        self.pause(page, 1500)
        return True

    @staticmethod
    def choose_code_method(page: Page) -> bool:
        """
        Start the push-code challenge shown by the bank login wrapper.
        """
        for label in YandexPayConnector.CODE_METHOD_LABELS:
            chooser = page.get_by_text(label, exact=True)
            if chooser.count():
                chooser.first.click(timeout=5000)
                page.wait_for_timeout(1000)
                return True
        return False

    def drive_auth_step(self, page: Page) -> bool:
        """
        Fill one visible field in the embedded Yandex ID login form.
        """
        iframe = page.locator("iframe")
        scope = iframe.first.content_frame if iframe.count() else page
        rejected_password = scope.locator(
            "input[autocomplete='current-password'][aria-invalid='true']"
        )
        if rejected_password.count():
            raise PublicConnectorError(AUTH_REJECTED)
        if self._drive_visible_code_step(page):
            return True
        phone = scope.locator(
            "input[type='tel']:not([autocomplete='one-time-code']), input[name='login']"
        )
        if phone.count():
            self.journey.mark("phone")
            value = self.credentials.get("phone")
            if not isinstance(value, str):
                raise ConnectorError(PHONE_MISSING)
            phone.first.fill(value, timeout=5000)
            page.keyboard.press("Enter")
            return True
        password = scope.locator("input[type='password'], input[autocomplete='current-password']")
        if password.count():
            self.journey.mark("password")
            value = self.credentials.get("password")
            if not isinstance(value, str):
                raise ConnectorError(LOGIN_CREDENTIAL_MISSING)
            password.first.fill(value, timeout=5000)
            page.keyboard.press("Enter")
            return True
        captcha = scope.locator("input[placeholder='Enter the characters']")
        if captcha.count():
            source = str(page.evaluate("document.querySelector('img.Captcha-img')?.src || ''"))
            if not source.startswith("https://ext.captcha.yandex.net/image"):
                source = ""
            value = self.ask_sms(
                ConnectorChallenge(
                    kind="captcha",
                    prompt="Enter the characters exactly as shown.",
                    image_url=source or None,
                )
            )
            if value == CAPTCHA_REFRESH:
                page.get_by_text("Another code", exact=True).first.click(timeout=5000)
                self.pause(page, 1000)
                return True
            self.shot(page, "captcha-before")
            captcha.first.fill(value, timeout=5000)
            page.get_by_text("Submit", exact=True).first.click(timeout=5000)
            self.pause(page, 1500)
            self.shot(page, "captcha-after")
            return True
        return False

    def _drive_visible_code_step(self, page: Page) -> bool:
        if self.drive_code_step(page, page):
            return True
        iframe = page.locator("iframe")
        return bool(iframe.count() and self.drive_code_step(page, iframe.first.content_frame))

    def drive_code_step(
        self, page: Page, scope: Page | FrameLocator, *, rejected: bool = False
    ) -> bool:
        """
        Submit the OTP format belonging to the current Yandex authentication surface.
        """
        code = scope.locator("input[autocomplete='one-time-code']:visible")
        if not code.count():
            code = scope.locator("input[inputmode='numeric']:visible, input[type='number']:visible")
        if code.count():
            self.shot(page, "code")
            challenge_url = page.url
            try:
                field = code.first.element_handle(timeout=5000)
            except PlaywrightError:
                return True
            try:
                return self._answer_code(page, scope, field, challenge_url, rejected=rejected)
            finally:
                field.dispose()
        return False

    def _ask_code(self, *, yandex_pay_code: bool, rejected: bool) -> str:
        if yandex_pay_code:
            self.journey.mark("pay")
            self._checkpoint_cookies()
        prompt = (
            "Enter the 4-digit code sent by Yandex Pay."
            if yandex_pay_code
            else "Enter the code sent by Yandex via SMS."
        )
        value = self.ask_sms(
            ConnectorChallenge(
                kind="code",
                prompt="Yandex Pay rejected the code. Enter the correct 4-digit code."
                if rejected
                else prompt,
                code_length=PAY_CODE_LENGTH if yandex_pay_code else 6,
                can_resend=not yandex_pay_code,
            )
        )
        if not yandex_pay_code and len(value) == PAY_CODE_LENGTH:
            self._checkpoint_cookies()
        return value

    def _type_answer(self, page: Page, value: str) -> None:
        page.keyboard.type(value)
        self._pay_typed = len(value) == PAY_CODE_LENGTH
        if self._pay_typed:
            self.journey.mark("pay_typed")

    @staticmethod
    def _focus_code(field: Element, *, rejected: bool) -> None:
        if rejected:
            field.fill("", timeout=5000)
        field.click(timeout=5000)

    def _answer_code(
        self,
        page: Page,
        scope: Page | FrameLocator,
        field: Element,
        challenge_url: str,
        *,
        rejected: bool,
    ) -> bool:
        """Keep the answer bound to the visible field that initiated this prompt."""
        try:
            maximum = field.get_attribute("maxlength")
        except PlaywrightError:
            return True
        yandex_pay_code = rejected or "/_pay/login" in challenge_url or maximum == "4"

        def current() -> bool:
            """Check the original node, not a fresh locator match."""
            try:
                return (
                    page.url == challenge_url
                    and field.is_visible()
                    and field.get_attribute("maxlength") == maximum
                )
            except PlaywrightError:
                return False

        value = self._ask_code(yandex_pay_code=yandex_pay_code, rejected=rejected)
        if not current():
            self.journey.mark("code_changed")
            return True
        if value == CODE_RESEND:
            scope.get_by_role(
                "button",
                name=re.compile(
                    r"resend|send.*again|отправить.*(?:ещ[её]|повторно|снова)",
                    re.IGNORECASE,
                ),
            ).first.click(timeout=70000)
            self.pause(page, 1000)
        else:
            try:
                self._focus_code(field, rejected=rejected)
                if not current():
                    return True
                self._type_answer(page, value)
                if not yandex_pay_code and not self._pay_typed and current():
                    page.keyboard.press("Enter")
            except PlaywrightError:
                if page.url.partition("?")[0] != self.HISTORY_URL:
                    raise PublicConnectorError(CODE_INPUT_FAILED) from None
        return True

    def _check_history(self, page: Page) -> None:
        expected = getattr(self, "_feed_url", self.HISTORY_URL)
        if page.url.partition("?")[0] != expected or page.query_selector("main") is None:
            self.journey.mark("history_lost")
            raise PublicConnectorError(LOGIN_FAILED)
        if expected == self.TRANSACTIONS_URL and page.url != self._selected_url:
            raise PublicConnectorError(FILTER_MISSING)
        if not self.account_filter_active(page):
            raise PublicConnectorError(FILTER_MISSING)

    def _history_ready(self, page: Page) -> bool:
        self._check_history(page)
        return page.locator("main [aria-busy='true']").count() == 0

    def _observe_history(
        self, page: Page, feed: _Feed, today: date, zone: ZoneInfo
    ) -> Literal["wait", "scroll", "stop", "midnight"]:
        if not self._history_ready(page):
            self.journey.mark("feed_busy")
            return "wait"
        try:
            html = page.content()
        except PlaywrightError:
            if not self._history_ready(page):
                return "wait"
            html = page.content()
        self._check_history(page)
        if datetime.now(zone).date() != today:
            return "midnight"
        try:
            return feed.observe(html, today)
        except _UncertainHistoryError as error:
            self.journey.mark(error.stage)
            return "stop"

    def _mark_stalled(self, feed: _Feed) -> None:
        if self.journey.last != "feed_busy":
            self.journey.mark("feed_stalled" if feed.previous else "feed_no_items")
        logging.getLogger(__name__).info("Yandex Pay history: source_stalled")

    def _read_cards(self, page: Page, rows: list[SyncRow], budget: float) -> float:
        """Enrich fresh rows before virtualization recycles their anchors."""
        for row in rows:
            if budget <= 0 or self.cancelled.is_set():
                break
            ref = row.bank_operation
            if row.card or not ref or not ref.startswith("yandex_pay:history:"):
                continue
            start = monotonic()
            row.card, stage = _detail_card(page, ref)
            self._check_history(page)
            self.journey.mark(stage)
            budget -= monotonic() - start
        return budget

    def _read_period(self, page: Page, plan: PullPlan, today: date) -> SyncBatch | None:
        feed = _Feed(plan.period)
        card_budget = CARD_BUDGET_SECONDS
        deadline = monotonic() + HISTORY_TIMEOUT_SECONDS
        for view in range(HISTORY_VIEW_LIMIT):
            for delay in HISTORY_POLL_MS:
                if self.cancelled.is_set():
                    msg = "History sync cancelled"
                    raise ConnectorError(msg)
                if monotonic() >= deadline:
                    self.journey.mark("feed_deadline")
                    return feed.result()
                self.pause(page, delay)
                first = len(feed.rows)
                action = self._observe_history(page, feed, today, plan.capabilities.timezone)
                if action == "midnight":
                    return None
                remaining = self._read_cards(page, feed.rows[first:], card_budget)
                deadline += card_budget - remaining
                card_budget = remaining
                if action == "stop":
                    return feed.result()
                if action == "scroll":
                    if view + 1 < HISTORY_VIEW_LIMIT and not self.cancelled.is_set():
                        self._scroll_feed(page)
                    break
            else:
                self._mark_stalled(feed)
                return feed.result()
        return feed.result()

    @override
    def download_period(self, page: Page, plan: PullPlan) -> SyncBatch:
        """Collect before scrolling. Reopen once if relative headings cross midnight."""
        try:
            return self._download_period(page, plan)
        except PlaywrightError:
            raise PublicConnectorError(HISTORY_READ_FAILED) from None

    def _scroll_feed(self, page: Page) -> None:
        nested = page.evaluate(
            """
            () => {
                const items = document.querySelectorAll('main a[aria-haspopup="true"]');
                let node = items[items.length - 1]?.parentElement;
                while (node && node !== document.scrollingElement) {
                    if (node.scrollHeight > node.clientHeight && node.clientHeight > 0 &&
                        ['scroll', 'auto', 'overlay'].includes(getComputedStyle(node).overflowY)) {
                        node.scrollTo({top: node.scrollHeight, behavior: 'instant'});
                        return true;
                    }
                    node = node.parentElement;
                }
                const root = document.scrollingElement ?? document.body;
                window.scrollTo(0, root.scrollHeight);
                return false;
            }
            """
        )
        self.journey.mark("feed_nested_scroll" if nested else "feed_window_scroll")

    def _open_transactions(self, page: Page) -> bool:
        page.goto(self.TRANSACTIONS_URL, wait_until="domcontentloaded")
        self.pause(page, 1500)
        if page.url.partition("?")[0] != self.TRANSACTIONS_URL:
            if page.url.partition("?")[0] != self.HISTORY_URL:
                raise PublicConnectorError(HISTORY_READ_FAILED)
            return False
        try:
            self.select_account_filter(page)
            self._selected_url = page.url
            self._feed_url = self.TRANSACTIONS_URL
            self._check_history(page)
        except PublicConnectorError as error:
            if str(error) != FILTER_MISSING:
                raise
            return False
        return page.locator("main a[aria-haspopup='true']").count() > 0

    def _download_period(self, page: Page, plan: PullPlan) -> SyncBatch:
        for attempt in range(2):
            pilot = (
                self.use_transactions_page
                and os.environ.get("MONORI_YANDEX_TRANSACTIONS_PAGE") == "1"
            )
            if pilot and self._open_transactions(page):
                self.journey.mark("feed_transactions")
            else:
                self._feed_url = self.HISTORY_URL
                if attempt or pilot:
                    page.goto(self.HISTORY_URL, wait_until="domcontentloaded")
                if pilot:
                    self.journey.mark("feed_history_fallback")
                    self.pause(page, 1500)
                self.select_account_filter(page)
            today = datetime.now(plan.capabilities.timezone).date()
            result = self._read_period(page, plan, today)
            if result is not None:
                return result
        return SyncBatch(window=plan.period, rows=())

    @override
    def download_and_parse(self, page: Page, _since: str | None) -> list[SyncRow]:
        """
        Load all lazily rendered history items and parse their visible fields.
        """
        page.goto(self.HISTORY_URL, wait_until="domcontentloaded")
        self.pause(page, 1500)
        if page.url.partition("?")[0] != self.HISTORY_URL:
            raise PublicConnectorError(LOGIN_FAILED)
        self.select_account_filter(page)
        previous = 0
        for _ in range(60):
            count = page.locator("main a[aria-haspopup='true']").count()
            self._scroll_feed(page)
            self.pause(page, 750)
            current = page.locator("main a[aria-haspopup='true']").count()
            if current == previous and current == count:
                break
            previous = current
        if page.url.partition("?")[0] != self.HISTORY_URL:
            raise PublicConnectorError(LOGIN_FAILED)
        if not self.account_filter_active(page):
            raise PublicConnectorError(FILTER_MISSING)
        parser = _HistoryHtmlParser()
        parser.feed(page.content())
        payload = parser.items
        today = datetime.now(UTC).date()
        date_texts = [str(item.get("date", "")) for item in payload]
        years = history_years(date_texts, year=today.year, reference_date=today)
        rows: list[SyncRow] = []
        for item, item_year, anchor in zip(payload, years, parser.anchors, strict=True):
            titles = [str(value) for value in cast("list[JsonValue]", item.get("titles", []))]
            amount = str(item.get("amount", ""))
            date_text = str(item.get("date", ""))
            if not titles or not titles[0] or not amount or not date_text:
                raise PublicConnectorError(HISTORY_FORMAT_CHANGED)
            titles.append(amount)
            try:
                row = parse_payment_item(titles, [date_text], year=item_year, reference_date=today)
                row.card = str(item.get("card", ""))
                row.bank_operation = operation_ref("yandex_pay", anchor)
            except (ConnectorError, ValueError) as error:
                raise PublicConnectorError(HISTORY_FORMAT_CHANGED) from error
            rows.append(row)
        if not rows:
            raise PublicConnectorError(NO_TRANSACTIONS)
        self._read_cards(page, rows, CARD_BUDGET_SECONDS)
        return rows

    @classmethod
    def select_account_filter(cls, page: Page) -> None:
        """
        Limit the history view to the requested account.
        """
        if cls.account_filter_active(page):
            return
        excluded = ':is(nav, [role="navigation"], a[href], :disabled, [aria-disabled="true"])'
        candidates = page.locator(f":visible:not({excluded}):not({excluded} *)")
        for title in SOURCE_MENUS:
            with contextlib.suppress(PlaywrightTimeoutError):
                page.get_by_text(title, exact=True).and_(candidates).first.click(timeout=1_250)
                break
        for label in cls.FILTER_LABELS:
            with contextlib.suppress(Exception):
                page.get_by_text(label, exact=True).and_(candidates).first.click(timeout=2_500)
                page.wait_for_timeout(750)
                if cls.account_filter_active(page):
                    return
        raise PublicConnectorError(FILTER_MISSING)

    @classmethod
    def account_filter_active(cls, page: Page) -> bool:
        """
        Return whether the requested history filter is active.
        """
        transactions = page.url.partition("?")[0] == cls.TRANSACTIONS_URL
        if transactions and not cls.use_transactions_page:
            return False
        return bool(
            page.evaluate(
                """
                data => {
                    const [labels, other, transactions] = JSON.parse(data);
                    if (transactions) {
                        const params = new URL(location.href).searchParams;
                        const ids = params.getAll('selectedSourceFilterId');
                        if (ids.length !== 1 || !/^<SOURCE>::WALLET_[a-zA-Z0-9_-]+$/.test(ids[0])) {
                            return false;
                        }
                    }
                    const active = [...document.querySelectorAll('main button')].filter(button =>
                        !button.closest('nav, [role="navigation"], [role="menu"]') &&
                        button.getClientRects().length && (button.disabled ||
                        button.className.includes('isActive') ||
                        button.getAttribute('aria-pressed') === 'true'));
                    return active.some(button => labels.includes(button.innerText.trim())) &&
                        !active.some(button => other.includes(button.innerText.trim()));
                }
                """,
                json.dumps([cls.FILTER_LABELS, cls.OTHER_LABELS, transactions]),
            )
        )


@register
class SplitConnector(YandexPayConnector):
    """
    Read only Split operations through Yandex Pay history.
    """

    bank = "split"
    label = "Split (browser sync)"
    debug_name = "split"
    FILTER_LABELS: ClassVar[tuple[str, ...]] = SPLIT_LABELS
    OTHER_LABELS: ClassVar[tuple[str, ...]] = PAY_LABELS
    use_transactions_page = False
