# Copyright (c) 2026
"""Generate Sasha's household ledger without a clock, DB or random stream."""

import calendar
import hashlib
import json
from datetime import date
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Fact(BaseModel):
    """Immutable input with stable identity within a single household."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    key: str = Field(pattern=r"^[a-z][a-z0-9._-]+$")


class Account(Fact):
    """Opening balance in kopecks."""

    name: str
    kind: Literal["card", "cash", "savings", "other"]
    opening: int = 0
    off_budget: bool = False
    archived: bool = False


class Category(Fact):
    """Monthly plan; None means no budget cell."""

    name: str
    group: str
    kind: Literal["income", "expense"] = "expense"
    plan: int | None = Field(default=None, gt=0)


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


def _require(condition: object, key: str, reason: str) -> None:
    if not condition:
        message = f"{key}: {reason}"
        raise ValueError(message)


def _check_entry(row: Entry, accounts: set[str], categories: set[str]) -> None:
    _require(row.account in accounts, row.key, "unknown account")
    _require(row.category is None or row.category in categories, row.key, "unknown category")
    _require(row.amount != 0, row.key, "zero movement")
    if row.parts:
        _require(len(row.parts) > 1 and row.category is None, row.key, "invalid split parent")
        _require(
            all(c in categories and n * row.amount > 0 for c, n in row.parts),
            row.key,
            "invalid split part",
        )
        _require(sum(n for _, n in row.parts) == row.amount, row.key, "split total")


def _check_links(entries: tuple[Entry, ...]) -> None:
    by_key = {row.key: row for row in entries}
    transferred: set[str] = set()
    refunded: dict[str, int] = {}
    for row in entries:
        target = row.incoming_from or row.refund_of
        if target is None:
            continue
        _require(target in by_key, row.key, "missing original")
        original = by_key[target]
        _require(
            original.amount < 0 < row.amount and original.day <= row.day,
            row.key,
            "invalid direction",
        )
        _require(
            not (row.hidden or original.hidden or row.parts or original.parts),
            row.key,
            "hidden or split link",
        )
        if row.incoming_from:
            _require(row.refund_of is None and target not in transferred, row.key, "duplicate link")
            _require(
                original.account != row.account and original.amount == -row.amount,
                row.key,
                "unbalanced transfer",
            )
            transferred.add(target)
        else:
            refunded[target] = refunded.get(target, 0) + row.amount
            _require(refunded[target] <= -original.amount, row.key, "excess refund")
    for key in transferred:
        _require(key not in refunded, key, "refunded transfer")


class Story(BaseModel):
    """One tenant's ordered business facts, before storage-specific mapping."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    version: Literal[1] = 1
    seed: int
    as_of: date
    accounts: tuple[Account, ...]
    categories: tuple[Category, ...]
    entries: tuple[Entry, ...]

    @model_validator(mode="after")
    def validate_history(self) -> Self:
        """Reject ambiguous identities, invalid references and broken conservation."""
        seen: set[str] = set()
        for fact in (*self.accounts, *self.categories, *self.entries):
            _require(fact.key not in seen, fact.key, "duplicate key")
            seen.add(fact.key)
        accounts = {a.key for a in self.accounts}
        categories = {c.key for c in self.categories}
        previous = (date.min, "")
        for row in self.entries:
            _require(
                previous < (row.day, row.key) and row.day <= self.as_of,
                row.key,
                "out of order or future",
            )
            previous = (row.day, row.key)
            _check_entry(row, accounts, categories)
        _check_links(self.entries)
        return self

    def fingerprint(self) -> str:
        """Hash canonical UTF-8 JSON, including generation inputs."""
        data = json.dumps(
            self.model_dump(mode="json"), sort_keys=True, ensure_ascii=False, separators=(",", ":")
        )
        return hashlib.sha256(data.encode()).hexdigest()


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
    Category(key="visa", name="Visa fees", group="Travel"),
)


def _month(start: date, seed: int) -> list[Entry]:
    period = start.isoformat()[:7]
    last = calendar.monthrange(start.year, start.month)[1]
    rows = [
        Entry(
            key=f"salary.{period}",
            day=start,
            amount=14500000,
            description="North Studio payroll",
            category="salary",
        ),
        Entry(
            key=f"rent.{period}",
            day=start,
            amount=-6500000,
            description="Birch Street flat",
            category="rent",
        ),
        Entry(
            key=f"music.{period}",
            day=start.replace(day=3),
            amount=-29900,
            description="Radio Club",
            category="music",
        ),
        Entry(key=f"cash.out.{period}", day=start, amount=-100000, description="ATM"),
        Entry(
            key=f"cash.in.{period}",
            day=start,
            amount=100000,
            description="ATM",
            account="account.cash",
            incoming_from=f"cash.out.{period}",
        ),
        Entry(key=f"save.out.{period}", day=start, amount=-3500000, description="House deposit"),
        Entry(
            key=f"save.in.{period}",
            day=start,
            amount=3500000,
            description="House deposit",
            account="account.reserve",
            incoming_from=f"save.out.{period}",
        ),
    ]
    for day in range(1, last + 1):
        when = start.replace(day=day)
        if day in (1, 8, 15, 22):
            key = f"groceries.{when}"
            variation = int.from_bytes(hashlib.sha256(f"{seed}:{key}".encode()).digest()[:2])
            rows.append(
                Entry(
                    key=key,
                    day=when,
                    amount=-420000 - variation,
                    description="Green Market",
                    category="food",
                )
            )
        if day % 2:
            rows.append(
                Entry(
                    key=f"coffee.{when}",
                    day=when,
                    amount=-23500,
                    description="Café «Север»",
                    category="coffee",
                )
            )
    if start.month == calendar.JULY:
        rows.append(
            Entry(
                key=f"travel.{period}",
                day=start,
                amount=-4100000,
                description="Lake cabin & rail tickets",
                category="travel",
            )
        )
    return rows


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
        Entry(
            key="purchase.coat",
            day=recent,
            amount=-850000,
            description="Wind & Rain",
            category="coat",
        ),
        Entry(
            key="refund.coat.partial",
            day=recent.replace(day=2),
            amount=100000,
            description="Wind & Rain discount",
            refund_of="purchase.coat",
        ),
        Entry(
            key="refund.coat.second",
            day=recent.replace(day=4),
            amount=50000,
            description="Wind & Rain price match",
            refund_of="purchase.coat",
        ),
        Entry(
            key="purchase.atlas",
            day=recent,
            amount=-120000,
            description="Rail atlas",
            category="books",
        ),
        Entry(
            key="refund.atlas",
            day=recent.replace(day=3),
            amount=120000,
            description="Damaged atlas",
            refund_of="purchase.atlas",
        ),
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
    current = as_of.year * 12 + as_of.month - 1
    months = [date(i // 12, i % 12 + 1, 1) for i in range(current - 35, current + 1)]
    entries = _milestones(months[0], months[-2])
    for start in months:
        entries.extend(row for row in _month(start, seed) if row.day <= as_of)
    entries.sort(key=lambda row: (row.day, row.key))
    return Story(
        seed=seed, as_of=as_of, accounts=ACCOUNTS, categories=CATEGORIES, entries=tuple(entries)
    )
