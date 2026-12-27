# Copyright (c) 2026
"""
Ordered transaction rules shared by ingestion and ledger previews.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Literal, Self

from pydantic import ConfigDict, Field, TypeAdapter, model_validator
from pydantic.dataclasses import dataclass as validated

from monori.server.app.db_records import row_int, row_str

if TYPE_CHECKING:
    from collections.abc import Iterator

    from monori.server.app.db import DatabaseConnection


YEAR_LENGTH = 4
MAX_DEPTH = 5
MAX_TERMS = 1000


CONFIG = ConfigDict(extra="forbid", str_strip_whitespace=True)


@validated(config=CONFIG, kw_only=True)
class Condition:
    """
    A typed comparison against the original row.
    """

    field: Literal[
        "description",
        "bank_category",
        "mcc",
        "comment",
        "source",
        "date",
        "amount",
        "account",
        "direction",
    ]
    op: Literal[
        "contains",
        "equals",
        "starts",
        "excludes",
        "above",
        "below",
        "year",
        "before",
        "after",
        "month",
        "between",
        "at least",
        "at most",
    ]
    value: str = Field(min_length=1, max_length=256)
    end: str = Field(default="", max_length=256)

    @model_validator(mode="after")
    def compatible(self) -> Self:
        """
        Reject invalid combinations before they can reach an import.
        """
        if self.op != "between":
            self.end = ""
        if self.field in ("amount", "account"):
            self._numeric()
        elif self.field == "date":
            self._date()
        elif self.field == "direction":
            if self.op != "equals" or self.value not in ("income", "expense"):
                msg = "Invalid direction"
                raise ValueError(msg)
        elif self.op not in ("contains", "equals", "starts", "excludes"):
            msg = "Expected text comparison"
            raise ValueError(msg)
        return self

    def _numeric(self) -> None:
        allowed = (
            ("equals", "above", "below", "at least", "at most", "between")
            if self.field == "amount"
            else ("equals",)
        )
        values = [self.value, self.end] if self.op == "between" else [self.value]
        if (
            self.op not in allowed
            or any(not v.isascii() or not v.isdigit() or int(v) > 2**53 - 1 for v in values)
            or int(values[-1]) < int(values[0])
        ):
            msg = "Expected ordered integer kopecks or an account ID"
            raise ValueError(msg)

    def _valid_date_range(self) -> bool:

        valid = date.fromisoformat(self.value).isoformat() == self.value
        if self.op == "between":
            valid = (
                valid
                and date.fromisoformat(self.end).isoformat() == self.end
                and self.end >= self.value
            )

        return valid

    def _date(self) -> None:
        if self.op == "year":
            valid = len(self.value) == YEAR_LENGTH and self.value.isascii() and self.value.isdigit()
        elif self.op == "month":
            valid = self.value in {f"{m:02}" for m in range(1, 13)}
        elif self.op in ("before", "after", "equals", "between"):
            valid = self._valid_date_range()
        else:
            valid = False
        if not valid:
            msg = "Invalid date condition"
            raise ValueError(msg)

    def _amount_matches(self, n: int) -> bool:
        v = int(self.value)
        if self.op == "between":
            return v <= n <= int(self.end)
        return {
            "above": n > v,
            "below": n < v,
            "at least": n >= v,
            "at most": n <= v,
            "equals": n == v,
        }[self.op]

    def _date_matches(self, day: str) -> bool:
        if self.op == "between":
            return self.value <= day <= self.end
        return {
            "month": day[5:7] == self.value,
            "year": day[:4] == self.value,
            "before": day < self.value,
            "after": day > self.value,
            "equals": day == self.value,
        }[self.op]

    def matches(self, row: Facts) -> bool:
        """
        Compare integer magnitudes separately from direction.
        """
        if self.field == "amount":
            return self._amount_matches(abs(row.amount))
        if self.field == "account":
            return row.account == int(self.value)
        if self.field == "direction":
            return self.value == ("income" if row.amount > 0 else "expense")
        if self.field == "date":
            return self._date_matches(row.date[:10])
        return self._text(str(getattr(row, self.field)).lower())

    def _text(self, text: str) -> bool:
        value = self.value.lower()
        if self.op == "equals":
            return text == value
        if self.op == "starts":
            return text.startswith(value)
        if self.op == "excludes":
            return value not in text
        return value in text


@validated(config=CONFIG, kw_only=True)
class Group:
    """
    Nested conjunction or disjunction.
    """

    mode: Literal["all", "any"]
    nodes: list[Condition | Group] = Field(min_length=1, max_length=32)

    def conditions(self) -> Iterator[Condition]:
        """Visit leaves even inside disabled or short-circuited groups."""
        for child in self.nodes:
            if isinstance(child, Group):
                yield from child.conditions()
            else:
                yield child

    def matches(self, row: Facts) -> bool:
        """
        Short circuit nested tests.
        """
        return (all if self.mode == "all" else any)(child.matches(row) for child in self.nodes)


@validated(config=CONFIG, kw_only=True)
class Rule:
    """
    A single category action.
    """

    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=100)
    enabled: bool
    when: Group
    category: int = Field(gt=0, le=2**53 - 1)
    comment: str = Field(default="", max_length=256)


@validated(config=CONFIG, kw_only=True)
class Rules:
    """
    The order of this list is the order of application.
    """

    version: Literal[1] = 1
    revision: int = Field(ge=0)
    rules: list[Rule] = Field(max_length=200)

    def account_ids(self) -> set[int]:
        """Include paused rules so re-enabling one never targets a reused ID."""
        return {
            int(term.value)
            for rule in self.rules
            for term in rule.when.conditions()
            if term.field == "account"
        }

    @model_validator(mode="after")
    def validate_tree(self) -> Self:
        """
        Bound the cost of matching one row.
        """

        def size(group: Group, depth: int) -> int:
            if depth > MAX_DEPTH:
                msg = "Groups nested too deeply"
                raise ValueError(msg)
            return sum(size(n, depth + 1) if isinstance(n, Group) else 1 for n in group.nodes)

        if sum(size(r.when, 1) for r in self.rules) > MAX_TERMS or len(
            {r.id for r in self.rules}
        ) != len(self.rules):
            msg = "Invalid rule set"
            raise ValueError(msg)
        return self


@dataclass(frozen=True)
class Facts:
    """
    Values available before categorization.
    """

    description: str
    amount: int
    date: str
    bank_category: str
    mcc: str
    account: int | None
    source: str
    comment: str = ""
    currency: str = ""


@dataclass
class Engine:
    """
    Resolve actions only against current categories owned by this user.
    """

    document: Rules
    signs: dict[int, int]
    keywords: list[tuple[int, list[str]]]
    accounts: set[int]

    def matching(self, row: Facts) -> Iterator[Rule]:
        """
        Return compatible matches in priority order.
        """
        return (
            r
            for r in self.document.rules
            if r.enabled and row.amount * self.signs.get(r.category, 0) > 0 and r.when.matches(row)
        )

    def hits(self, row: Facts) -> list[Rule]:
        """Collect competing hits only when needed for diagnostics."""
        return list(self.matching(row))

    def action(self, row: Facts, hits: list[Rule] | None = None) -> tuple[int | None, str]:
        """Use one winning action, reusing diagnostics if the caller already needs all hits."""
        winner = next(self.matching(row) if hits is None else iter(hits), None)
        if winner is None:
            return self.fallback(row), ""
        return winner.category, "" if row.comment else winner.comment

    def fallback(self, row: Facts) -> int | None:
        """
        Preserve legacy keyword priority.
        """
        text = row.description.lower()
        return next(
            (
                cid
                for cid, words in self.keywords
                if row.amount * self.signs.get(cid, 0) > 0 and any(w in text for w in words)
            ),
            None,
        )


def load_engine(c: DatabaseConnection, uid: int) -> Engine:
    """
    Load once per batch, not per transaction.
    """
    record = c.execute("SELECT document FROM transaction_rules WHERE user_id=?", (uid,)).fetchone()
    document = (
        TypeAdapter(Rules).validate_json(row_str(record, "document"))
        if record
        else Rules(revision=0, rules=[])
    )
    signs = {}
    keywords = []
    for r in c.execute(
        "SELECT c.id,c.keywords,t.transaction_sign,t.type FROM categories c"
        " JOIN category_groups g ON g.id=c.group_id JOIN category_group_types t ON t.id=g.type_id"
        " WHERE g.user_id=? AND c.archived=0 ORDER BY c.sort,c.id",
        (uid,),
    ):
        cid = row_int(r, "id")
        signs[cid] = row_int(r, "transaction_sign")
        words = [w.strip().lower() for w in row_str(r, "keywords").split("|") if w.strip()]
        if words and row_str(r, "type") in ("income", "expense"):
            keywords.append((cid, words))
    accounts = {
        row_int(r, "id") for r in c.execute("SELECT id FROM accounts WHERE user_id=?", (uid,))
    }
    return Engine(document, signs, keywords, accounts)
