# Copyright (c) 2026
"""Parse Yandex Pay history and reconcile scrolling views."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Literal, cast, override

from monori.server.app.connectors.bank_links import operation_ref
from monori.server.app.connectors.base import (
    ConnectorError,
    PublicConnectorError,
    SyncRow,
)
from monori.server.app.connectors.periods import SyncBatch, SyncPeriod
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
PAY_LABELS = ("Pay card", "Карта Пэй", "Pay", "Пэй")
SPLIT_LABELS = ("Split", "Сплит")
FILTER_MISSING = "Yandex Pay account history filter is unavailable"
HISTORY_FORMAT_CHANGED = "Yandex Pay history format changed"
PAY_CODE_LENGTH = 4
PAY_IDLE_POLLS = 3
CODE_RESEND = "__resend_yandex_code__"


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

    def _metadata(self, attributes: dict[str, str | None]) -> None:

        if self.in_item and (not self.in_paragraph or self.paragraphs):
            self.metadata.extend(
                attributes.get(key) or "" for key in ("aria-label", "alt", "title")
            )

    def _start_item(self, tag: str, attributes: dict[str, str | None]) -> None:

        if self.in_main and tag == "a" and attributes.get("aria-haspopup") == "true":
            self.in_item = True
            self.anchor = attributes.get("href") or ""
            self.paragraphs = []
            self.metadata = []
        elif self.in_item and tag == "p":
            self.in_paragraph = True
            self.text = ""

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
        else:
            self._start_item(tag, attributes)

        self._metadata(attributes)

    def _finish_item(self) -> None:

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

    @override
    def handle_endtag(self, tag: str) -> None:
        if tag == "h3" and self.in_heading:
            self.heading = " ".join(self.text.split())
            self.in_heading = False
        elif tag == "p" and self.in_paragraph:
            self.paragraphs.append(" ".join(self.text.split()))
            self.in_paragraph = False
        elif tag == "a" and self.in_item:
            self._finish_item()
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
        result = _calendar_day(normalized, year)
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
        explicit_year, month_day = _heading_parts(heading, today)
        if explicit_year is not None:
            current_year = int(explicit_year)
        elif month_day is not None and previous is not None and month_day > previous:
            current_year -= 1
        result.append(current_year)
        if month_day is not None:
            previous = month_day
    return result


@dataclass(frozen=True, slots=True)
class _Payment:
    day: date
    row: SyncRow = field(repr=False)
    anchor: str = field(repr=False)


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
    parser = _parsed_history(html)
    known = {item.anchor: item.day for item in previous if item.anchor}
    items: list[_Payment] = []
    day: date | None = None
    for raw, anchor, machine in zip(parser.items, parser.anchors, parser.times, strict=True):
        title, amount, heading = _item_fields(raw)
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
                title,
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
        if not _in_feed_order(day, today, items):
            return items, "feed_order"
        items.append(_Payment(day, row, anchor))
    return items, None


def _new_payments(previous: list[_Payment], current: list[_Payment]) -> list[_Payment]:
    """Require a unique shared tail link as an in-memory anchor, not a transaction ID."""
    if not previous:
        return current
    if not current or previous == current:
        return []
    overlap = _anchor_overlap(previous, current)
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

    def _remember(self, item: _Payment) -> None:

        if item.anchor:
            if item.anchor in self.day_anchors:
                raise _UncertainHistoryError
            self.day_anchors.add(item.anchor)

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
            self._remember(item)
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


def _calendar_day(normalized: str, year: int) -> date:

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

    return result


def _heading_parts(heading: str, today: date) -> tuple[str | None, tuple[int, int] | None]:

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

    return explicit_year, month_day


def _item_fields(raw: dict[str, JsonValue]) -> tuple[str, str, str]:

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

    return str(titles[0]), amount, heading


def _parsed_history(html: str) -> _HistoryHtmlParser:

    parser = _HistoryHtmlParser()
    parser.feed(html)
    parser.close()
    if parser.in_item or parser.in_heading:
        raise PublicConnectorError(HISTORY_FORMAT_CHANGED)

    return parser


def _anchor_overlap(previous: list[_Payment], current: list[_Payment]) -> int:

    tail = previous[-1].anchor
    matches = [i for i, item in enumerate(current) if item.anchor == tail]
    if (
        not tail
        or tail == "#"
        or len(matches) != 1
        or any(item.anchor == tail for item in previous[:-1])
    ):
        raise _UncertainHistoryError
    return matches[0] + 1


def _history_rows(parser: _HistoryHtmlParser, today: date) -> list[SyncRow]:
    payload = parser.items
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

    return rows


MIN_TITLES = 2
NO_TRANSACTIONS = "Yandex Pay returned no transactions"


def _in_feed_order(day: date, today: date, items: list[_Payment]) -> bool:
    return day <= today and (not items or day <= items[-1].day)
