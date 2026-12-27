# Copyright (c) 2026
"""Sasha's monthly and annual dashboard on the persisted 48-column grid."""

from pydantic import ConfigDict, Field
from pydantic.dataclasses import dataclass


@dataclass(frozen=True, config=ConfigDict(strict=True, extra="forbid"))
class Card:
    """Account cards retain their semantic account key until materialization."""

    key: str
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)


_MONTHLY = (
    (2, ("metric:saved", "metric:net", "metric:spent", "metric:rate")),
    (2, ("metric:average", "metric:daily", "metric:forecast", "metric:runway")),
    (8, ("chart:trend",)),
    (5, ("chart:income", "chart:spending")),
    (8, ("chart:groups",)),
    (8, ("chart:category", "chart:cumulative")),
)
_YEARLY = (
    (2, ("year:saved", "year:income", "year:expenses", "year:average")),
    (2, ("year:rate", "year:hit", "year:over")),
    (6, ("year:report",)),
    (8, ("year:plan",)),
    (8, ("year:categories",)),
    (8, ("year:sources",)),
    (10, ("year:discipline",)),
    (8, ("year:expensesYoY", "year:incomeYoY")),
    (8, ("year:spending",)),
    (8, ("year:weekday", "year:day")),
    (8, ("year:merchants", "year:byCategory")),
    (8, ("year:transactions", "year:incomeStats")),
)


def dashboard(accounts: tuple[str, ...]) -> tuple[Card, ...]:
    """Place accounts above the monthly report; the annual tab starts at zero."""
    cards: list[Card] = []
    balances = tuple((2, accounts[i : i + 4]) for i in range(0, len(accounts), 4))
    for section in ((*balances, *_MONTHLY), _YEARLY):
        y = 0
        for height, row in section:
            width = 48 // len(row)
            cards.extend(Card(key, i * width, y, width, height) for i, key in enumerate(row))
            y += height
    return tuple(cards)
