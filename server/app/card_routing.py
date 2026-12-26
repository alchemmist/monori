# Copyright (c) 2026
"""Resolve statement and bank feed cards against the same active accounts."""

import re
from dataclasses import dataclass, field

from monori.server.app.db_records import row_int, row_optional_str, row_str
from monori.server.app.db_types import DatabaseConnection


def card_digits(card: str) -> str:
    """Do not join a visible card prefix across a mask to the known suffix."""
    # Bindings store at most eight digits.
    match = re.search(r"[0-9]{1,8}$", re.sub(r"[ -]", "", card.strip()))
    return match[0] if match else ""


@dataclass
class CardRoutes:
    """Account denominations and card bindings for one owner."""

    currencies: dict[int, str] = field(default_factory=dict)
    bindings: dict[str, set[int]] = field(default_factory=dict)

    def owners(self, digits: str) -> set[int]:
        """Prefer the most observed digits, never an unobserved prefix or insertion order."""
        if not digits:
            return set()
        owners: set[int] = set()
        best = 0
        for tail, accounts in self.bindings.items():
            if not (digits.endswith(tail) or tail.endswith(digits)):
                continue
            matched = min(len(tail), len(digits))
            if matched > best:
                owners.clear()
                best = matched
            if matched == best:
                owners.update(accounts)
        return owners

    def compatible(self, account_id: int, currency: str) -> bool:
        """Let a missing statement currency inherit the destination denomination."""
        return account_id in self.currencies and (
            not currency or currency.upper() == self.currencies[account_id]
        )


def card_routes(c: DatabaseConnection, uid: int) -> CardRoutes:
    """Exclude archived accounts both as routes and as fallback destinations."""
    routes = CardRoutes()
    for row in c.execute(
        "SELECT id, currency, card_tails FROM accounts WHERE user_id=? AND archived=0", (uid,)
    ):
        account_id = row_int(row, "id")
        routes.currencies[account_id] = row_str(row, "currency").upper()
        for tail in (row_optional_str(row, "card_tails") or "").split(","):
            if tail:
                routes.bindings.setdefault(tail, set()).add(account_id)
    return routes
