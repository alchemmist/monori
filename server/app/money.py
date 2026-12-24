# Copyright (c) 2026
"""
The glue between a stored amount and what it is worth.

Three questions get asked all over the write paths — what currency is this
account held in, what currency does this user report in, and what is this
amount worth in that reporting currency on that day — and they are answered
here so every path answers them the same way.
"""

from collections.abc import Iterable

from .currencies import DEFAULT_CURRENCY, normalize
from .db_records import row_int, row_optional_str, row_str
from .db_types import DatabaseConnection
from .rates import convert, today_iso


def account_currency(c: DatabaseConnection, account_id: int) -> str:
    """Return the currency in which an account is held."""
    row = c.execute("SELECT currency FROM accounts WHERE id=?", (account_id,)).fetchone()
    return normalize(row_str(row, "currency") if row else None)


def base_currency(c: DatabaseConnection, user_id: int) -> str:
    """Return a user's reporting currency."""
    row = c.execute("SELECT base_currency FROM users WHERE id=?", (user_id,)).fetchone()
    return normalize(row_str(row, "base_currency") if row else None)


def base_currency_of_account(c: DatabaseConnection, account_id: int) -> str:
    """
    Return the reporting currency of whoever owns this account.

    Ingestion knows the
    account it is writing to long before it knows the user.
    """
    row = c.execute(
        "SELECT u.base_currency FROM accounts a JOIN users u ON u.id = a.user_id WHERE a.id=?",
        (account_id,),
    ).fetchone()
    return normalize(row_str(row, "base_currency") if row else None)


def to_base(
    c: DatabaseConnection,
    amount: int,
    currency: str,
    base: str,
    date: str,
) -> int:
    """
    ``amount`` in ``base``, at the rate for ``date``.

    Missing historical rates fail explicitly so incomparable units can never be
    stored as though they were equal.
    """
    if amount == 0:
        return 0
    return convert(c, amount, currency, base, date)


def resolve_currency(c: DatabaseConnection, account_id: int, requested: str | None) -> str:
    """
    Resolve what a new transaction on this account is denominated in.

    Prefer what the caller
    asked for, else the account's own currency, else rubles.
    """
    code = normalize(requested, "")
    return code or account_currency(c, account_id) or DEFAULT_CURRENCY


def validate_account_valuations(
    c: DatabaseConnection,
    account_ids: Iterable[int],
) -> None:
    """Ensure affected accounts can be valued before their write is committed."""
    for account_id in set(account_ids):
        account = c.execute(
            "SELECT a.currency, a.opening_balance, a.opening_date, u.base_currency"
            " FROM accounts a JOIN users u ON u.id=a.user_id WHERE a.id=?",
            (account_id,),
        ).fetchone()
        if account is None:
            continue
        first_date = c.execute(
            "SELECT MIN(date) AS first_date FROM transactions WHERE account_id=?",
            (account_id,),
        ).fetchone()
        effective_date = (
            row_optional_str(account, "opening_date")
            or (row_optional_str(first_date, "first_date") if first_date else None)
            or today_iso()
        )
        to_base(
            c,
            row_int(account, "opening_balance"),
            row_str(account, "currency"),
            row_str(account, "base_currency"),
            effective_date,
        )
        for row in c.execute(
            "SELECT date, currency, MAX(ABS(amount)) AS magnitude FROM transactions"
            " WHERE account_id=? AND amount != 0 GROUP BY date, currency",
            (account_id,),
        ):
            # both legs must convert: into the account's currency (what the
            # balance shows) and into the owner's reporting currency (the
            # base_amount that actually gets stored) — the first check is not a
            # substitute for the second
            to_base(
                c,
                row_int(row, "magnitude"),
                row_str(row, "currency"),
                row_str(account, "currency"),
                row_str(row, "date"),
            )
            to_base(
                c,
                row_int(row, "magnitude"),
                row_str(row, "currency"),
                row_str(account, "base_currency"),
                row_str(row, "date"),
            )


def reprice_user(c: DatabaseConnection, user_id: int) -> int:
    """
    Recompute ``base_amount`` for every one of a user's transactions.

    Needed whenever the inputs to a conversion change underneath the stored
    result: a new reporting currency, a corrected rate, a backfilled feed.
    Returns how many rows moved.
    """
    base = base_currency(c, user_id)
    rows = c.execute(
        "SELECT t.id, t.date, t.amount, t.currency, t.base_amount FROM transactions t"
        " JOIN accounts a ON a.id = t.account_id WHERE a.user_id=?",
        (user_id,),
    ).fetchall()
    changed = 0
    for r in rows:
        value = to_base(c, row_int(r, "amount"), row_str(r, "currency"), base, row_str(r, "date"))
        if value != r["base_amount"]:
            c.execute("UPDATE transactions SET base_amount=? WHERE id=?", (value, row_int(r, "id")))
            changed += 1
    return changed


def reprice_all(c: DatabaseConnection) -> int:
    """
    Reprice every user's ledger.

    Rates are one shared table — what a currency was worth on a day is not a
    per-user fact — so a rate that moves moves everyone's totals, not just those
    of whoever pressed the button.
    """
    return sum(reprice_user(c, row_int(r, "id")) for r in c.execute("SELECT id FROM users"))


def reprice_plans(
    c: DatabaseConnection,
    user_id: int,
    source_currency: str,
    target_currency: str,
    day: str,
) -> int:
    """Convert budget allocations and savings targets when reporting currency changes."""
    changed = 0
    budgets = c.execute(
        "SELECT b.category_id, b.year, b.month, b.amount AS value FROM budgets b"
        " JOIN categories c ON c.id=b.category_id"
        " JOIN category_groups g ON g.id=c.group_id WHERE g.user_id=?",
        (user_id,),
    ).fetchall()
    for row in budgets:
        value = convert(c, row_int(row, "value"), source_currency, target_currency, day)
        c.execute(
            "UPDATE budgets SET amount=? WHERE category_id=? AND year=? AND month=?",
            (value, row_int(row, "category_id"), row_int(row, "year"), row_int(row, "month")),
        )
        changed += 1
    goals = c.execute(
        "SELECT c.id AS row_id, c.goal_target AS value FROM categories c"
        " JOIN category_groups g ON g.id=c.group_id"
        " WHERE g.user_id=? AND c.goal_target IS NOT NULL",
        (user_id,),
    ).fetchall()
    for row in goals:
        value = convert(c, row_int(row, "value"), source_currency, target_currency, day)
        c.execute("UPDATE categories SET goal_target=? WHERE id=?", (value, row_int(row, "row_id")))
        changed += 1
    return changed
