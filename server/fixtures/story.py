# Copyright (c) 2026
"""Generate Sasha's household ledger without a clock, DB or random stream."""

import calendar
import hashlib
import json
from datetime import date
from typing import Literal, Self

from pydantic import ConfigDict, Field, TypeAdapter, model_validator
from pydantic.dataclasses import dataclass

from monori.server.fixtures.dashboard import Card, dashboard
from monori.server.fixtures.provenance import (
    IMPORT_ACCOUNT,
    IMPORT_CATEGORY,
    IMPORT_KEYS,
    Evidence,
    evidence,
    parse_sample,
)

_CONFIG = ConfigDict(strict=True, extra="forbid")


@dataclass(frozen=True, kw_only=True, config=_CONFIG)
class Fact:
    """Immutable input with stable identity within a single household."""

    key: str = Field(pattern=r"^[a-z][a-z0-9._-]+$")


@dataclass(frozen=True, kw_only=True, config=_CONFIG)
class Account(Fact):
    """Opening balance in kopecks."""

    name: str
    kind: Literal["card", "cash", "savings", "other"]
    opening: int = 0
    off_budget: bool = False
    archived: bool = False


@dataclass(frozen=True, kw_only=True, config=_CONFIG)
class Category(Fact):
    """Monthly plan; None means no budget cell."""

    name: str
    group: str
    kind: Literal["income", "expense"] = "expense"
    plan: int | None = Field(default=None, gt=0)


@dataclass(frozen=True, kw_only=True, config=_CONFIG)
class Goal(Fact):
    """Savings category funded monthly, including the first and last allocation."""

    name: str
    target: int = Field(gt=0)
    status: Literal["active", "achieved", "archived"]
    monthly: int = Field(gt=0)
    start: date
    end: date
    deadline: date

    def periods(self) -> tuple[date, ...]:
        """Return allocation months, independently of transaction frequency."""
        return tuple(_month_start(i) for i in range(_index(self.start), _index(self.end) + 1))


@dataclass(frozen=True, kw_only=True, config=_CONFIG)
class MerchantRule(Fact):
    """Expense rule; the first matching description wins."""

    name: str
    contains: str = Field(min_length=1, max_length=256)
    category: str
    enabled: bool = True


@dataclass(frozen=True, kw_only=True, config=_CONFIG)
class Entry(Fact):
    """Signed movement; linked rows refer to semantic keys, never database IDs."""

    day: date
    amount: int
    description: str
    account: str = "account.main"
    category: str | None = None
    comment: str = ""
    hidden: bool = False
    refund_of: str | None = None
    incoming_from: str | None = None
    parts: tuple[tuple[str, int], ...] = ()


def _require(key: str, reason: str, *, valid: bool) -> None:
    if not valid:
        message = f"{key}: {reason}"
        raise ValueError(message)


def _check_entry(row: Entry, kinds: dict[str, str]) -> None:
    _require(row.key, "zero movement", valid=row.amount != 0)
    expected = "income" if row.amount > 0 and row.refund_of is None else "expense"
    if row.category is not None:
        _require(row.key, "unknown category", valid=row.category in kinds)
        _require(row.key, "category kind", valid=kinds[row.category] == expected)
    if row.parts:
        _require(row.key, "invalid split parent", valid=len(row.parts) > 1 and row.category is None)
        for category, amount in row.parts:
            _require(row.key, "split category kind", valid=kinds.get(category) == expected)
            _require(row.key, "split sign", valid=amount * row.amount > 0)
        _require(row.key, "split total", valid=sum(n for _, n in row.parts) == row.amount)


def _check_links(entries: tuple[Entry, ...], off_budget: set[str]) -> None:
    by_key = {row.key: row for row in entries}
    transferred: set[str] = set()
    refunded: dict[str, int] = {}
    for row in entries:
        transfer = row.incoming_from is not None
        target = row.incoming_from if transfer else row.refund_of
        if target is None:
            continue
        _require(row.key, "missing original", valid=target in by_key)
        original = by_key[target]
        forward = original.amount < 0 < row.amount and original.day <= row.day
        _require(row.key, "invalid direction", valid=forward)
        plain = not (row.hidden or original.hidden or row.parts or original.parts)
        _require(row.key, "hidden or split link", valid=plain)
        if transfer:
            unique = row.refund_of is None and target not in transferred
            _require(row.key, "duplicate link", valid=unique)
            balanced = original.account != row.account and original.amount == -row.amount
            _require(row.key, "unbalanced transfer", valid=balanced)
            transferred.add(target)
        else:
            same_budget = (row.account in off_budget) == (original.account in off_budget)
            _require(row.key, "cross-budget refund", valid=same_budget)
            refunded[target] = refunded.get(target, 0) + row.amount
            _require(row.key, "excess refund", valid=refunded[target] <= -original.amount)
    for key in transferred:
        _require(key, "refunded transfer", valid=key not in refunded)


def _index(day: date) -> int:
    return day.year * 12 + day.month - 1


def _month_start(index: int) -> date:
    return date(index // 12, index % 12 + 1, 1)


def _validate_goal(goal: Goal, as_of: date) -> None:
    first = _month_start(_index(as_of) - 35)
    _require(goal.key, "goal month", valid=goal.start.day == goal.end.day == 1)
    _require(goal.key, "goal window", valid=first <= goal.start <= goal.end <= as_of)
    _require(goal.key, "goal deadline", valid=goal.deadline >= goal.end)
    funded = len(goal.periods()) * goal.monthly
    if goal.status == "active":
        _require(goal.key, "active goal funded", valid=funded < goal.target)
    elif goal.status == "achieved":
        _require(goal.key, "goal shortfall", valid=funded >= goal.target)


@dataclass(frozen=True, kw_only=True, config=_CONFIG)
class Story:
    """One tenant's ordered business facts, before storage-specific mapping."""

    version: Literal[3] = 3
    seed: int
    as_of: date
    accounts: tuple[Account, ...]
    categories: tuple[Category, ...]
    entries: tuple[Entry, ...]
    goals: tuple[Goal, ...]
    rules: tuple[MerchantRule, ...]
    cards: tuple[Card, ...]
    evidence: Evidence

    @model_validator(mode="after")
    def validate_history(self) -> Self:
        """Reject ambiguous identities, invalid references and broken conservation."""
        seen: set[str] = set()
        for fact in (*self.accounts, *self.categories, *self.entries, *self.goals, *self.rules):
            _require(fact.key, "duplicate key", valid=fact.key not in seen)
            seen.add(fact.key)
        accounts = {a.key for a in self.accounts}
        kinds: dict[str, str] = {c.key: c.kind for c in self.categories}
        layout = dashboard(tuple(a.key for a in self.accounts))
        _require("dashboard", "unexpected cards or geometry", valid=self.cards == layout)
        for rule in self.rules:
            _require(rule.key, "invalid rule category", valid=kinds.get(rule.category) == "expense")
        for goal in self.goals:
            _validate_goal(goal, self.as_of)
        previous = (date.min, "")
        for row in self.entries:
            current = (row.day, row.key)
            _require(row.key, "order or future", valid=previous < current and row.day <= self.as_of)
            previous = current
            _require(row.key, "unknown account", valid=row.account in accounts)
            _check_entry(row, kinds)
        _check_links(self.entries, {a.key for a in self.accounts if a.off_budget})
        original = evidence(_month_start(_index(self.as_of) - 1))
        _require("evidence", "statement or receipt drift", valid=self.evidence == original)
        imported = {e.key: e for e in self.entries if e.key in IMPORT_KEYS}
        for entry in _purchases(original):
            _require(
                entry.key, "missing or inconsistent import", valid=imported.get(entry.key) == entry
            )
        return self

    def fingerprint(self) -> str:
        """Hash canonical UTF-8 JSON, including generation inputs."""
        data = json.dumps(
            STORY.dump_python(self, mode="json"),
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return hashlib.sha256(data.encode()).hexdigest()


STORY = TypeAdapter(Story)
ACCOUNTS = (
    Account(key="account.main", name="Everyday card", kind="card", opening=4500000),
    Account(key="account.cash", name="Wallet", kind="cash"),
    Account(key="account.reserve", name="House deposit", kind="savings", off_budget=True),
    Account(key="account.old", name="Campus card", kind="card", opening=120000, archived=True),
    Account(key="account.credit", name="Bike instalments", kind="other", opening=-320000),
)
CATEGORIES = (
    Category(key="salary", name="Salary", group="Income", kind="income", plan=14500000),
    Category(key="rent", name="Rent", group="Home", plan=6500000),
    Category(key="food", name="Groceries", group="Home", plan=2000000),
    Category(key="coffee", name="Coffee", group="Daily", plan=50000),
    Category(key="books", name="Books", group="Daily"),
    Category(key="coat", name="Clothing", group="Daily"),
    Category(key="music", name="Music", group="Daily", plan=29900),
    Category(key="travel", name="Holidays", group="Travel", plan=600000),
    Category(key="gifts", name="Gifts", group="Daily"),
    Category(key="visa", name="Visa fees", group="Travel"),
)


RULES = (
    MerchantRule(key="rule.flowers", name="Flowers for Mum", contains="flowers", category="gifts"),
    MerchantRule(key="rule.corner", name="Corner shop", contains="Sasha's corner", category="food"),
    MerchantRule(
        key="rule.journals",
        name="Travel journals",
        contains="journals",
        category="books",
        enabled=False,
    ),
)


def _goals(months: list[date]) -> tuple[Goal, ...]:
    return (
        Goal(
            key="goal.home",
            name="House deposit",
            status="active",
            monthly=3500000,
            target=252000000,
            start=months[0],
            end=months[-1],
            deadline=_month_start(_index(months[-1]) + 36),
        ),
        Goal(
            key="goal.bike",
            name="Bike payoff",
            status="achieved",
            monthly=80000,
            target=320000,
            start=months[-5],
            end=months[-2],
            deadline=months[-1],
        ),
        Goal(
            key="goal.campus",
            name="Campus move",
            status="archived",
            monthly=150000,
            target=450000,
            start=months[0],
            end=months[2],
            deadline=months[3],
        ),
    )


def _posting(key: str, day: date, amount: int, description: str, category: str) -> Entry:
    return Entry(key=key, day=day, amount=amount, description=description, category=category)


def _month(start: date, seed: int) -> list[Entry]:
    period = start.isoformat()[:7]
    last = calendar.monthrange(start.year, start.month)[1]
    rows = [
        _posting(f"salary.{period}", start, 14500000, "North Studio payroll", "salary"),
        _posting(f"rent.{period}", start, -6500000, "Birch Street flat", "rent"),
        _posting(f"music.{period}", start.replace(day=3), -29900, "Radio Club", "music"),
    ]
    for key, account, label, amount in (
        ("cash", "account.cash", "ATM", 100000),
        ("save", "account.reserve", "House deposit", 3500000),
    ):
        out = f"{key}.out.{period}"
        rows.append(Entry(key=out, day=start, amount=-amount, description=label))
        rows.append(
            Entry(
                key=f"{key}.in.{period}",
                day=start,
                amount=amount,
                description=label,
                account=account,
                incoming_from=out,
            )
        )
    for day in range(1, last + 1):
        when = start.replace(day=day)
        if day in (1, 8, 15, 22):
            key = f"groceries.{when}"
            variation = int.from_bytes(hashlib.sha256(f"{seed}:{key}".encode()).digest()[:2])
            rows.append(_posting(key, when, -420000 - variation, "Green Market", "food"))
        if day % 2:
            rows.append(_posting(f"coffee.{when}", when, -23500, "Café «Север»", "coffee"))
    if start.month == calendar.JULY:
        trip = "Lake cabin & rail tickets"
        rows.append(_posting(f"travel.{period}", start, -4100000, trip, "travel"))
    return rows


def _refund(key: str, day: date, amount: int, description: str, purchase: str) -> Entry:
    return Entry(
        key=f"refund.{key}",
        day=day,
        amount=amount,
        description=description,
        refund_of=f"purchase.{purchase}",
    )


def _purchases(source: Evidence) -> list[Entry]:
    return [
        Entry(
            key=key,
            day=date.fromisoformat(row.date[:10]),
            amount=row.amount,
            description=row.description,
            account=IMPORT_ACCOUNT,
            category=IMPORT_CATEGORY,
        )
        for key, row in zip(IMPORT_KEYS, parse_sample(source.text), strict=True)
    ]


def _milestones(first: date, recent: date) -> list[Entry]:
    return [
        Entry(
            key="campus.close",
            day=first,
            amount=-120000,
            description="Graduation dinner",
            account="account.old",
            category="food",
        ),
        _posting("purchase.coat", recent, -850000, "Wind & Rain", "coat"),
        _refund("coat.partial", recent.replace(day=2), 100000, "Wind & Rain discount", "coat"),
        _refund("coat.second", recent.replace(day=4), 50000, "Wind & Rain price match", "coat"),
        _posting("purchase.atlas", recent, -120000, "Rail atlas", "books"),
        _refund("atlas", recent.replace(day=3), 120000, "Damaged atlas", "atlas"),
        Entry(
            key="purchase.picnic",
            day=recent,
            amount=-100001,
            description="Station kiosk",
            parts=(("books", -60001), ("food", -40000)),
        ),
        Entry(
            key="purchase.pending",
            day=recent,
            amount=-32100,
            description="Sasha's corner — flowers, postcards & hand-bound travel journals",
            comment="For Mum 🌷",
        ),
        Entry(
            key="hidden.verification",
            day=recent,
            amount=-1,
            description="Card verification",
            hidden=True,
        ),
    ]


REFERENCE_DATE = date(2026, 6, 15)
DEFAULT_SEED = 822


def generate(as_of: date = REFERENCE_DATE, seed: int = DEFAULT_SEED) -> Story:
    """Include 35 full calendar months and the current month through as_of."""
    current = _index(as_of)
    months = [_month_start(i) for i in range(current - 35, current + 1)]
    source = evidence(months[-2])
    entries = _milestones(months[0], months[-2]) + _purchases(source)
    for start in months:
        entries.extend(row for row in _month(start, seed) if row.day <= as_of)
    entries.sort(key=lambda row: (row.day, row.key))
    return Story(
        seed=seed,
        as_of=as_of,
        accounts=ACCOUNTS,
        categories=CATEGORIES,
        entries=tuple(entries),
        evidence=source,
        goals=_goals(months),
        rules=RULES,
        cards=dashboard(tuple(a.key for a in ACCOUNTS)),
    )
