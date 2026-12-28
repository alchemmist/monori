# Copyright (c) 2026
"""
Look up account and reporting currencies and value individual amounts.
"""

from datetime import datetime

from .currencies import normalize
from .db_records import row_str
from .db_types import DatabaseConnection
from .rates import convert
from .value_types import validate_transaction_date


def account_currency(c: DatabaseConnection, account_id: int) -> str:
    """
    Return the currency in which an account is held.
    """
    row = c.execute("SELECT currency FROM accounts WHERE id=?", (account_id,)).fetchone()
    if row is None:
        message = f"account {account_id} not found"
        raise LookupError(message)
    return normalize(row_str(row, "currency"))


def base_currency(c: DatabaseConnection, user_id: int) -> str:
    """
    Return a user's reporting currency.
    """
    row = c.execute("SELECT base_currency FROM users WHERE id=?", (user_id,)).fetchone()
    if row is None:
        message = f"user {user_id} not found"
        raise LookupError(message)
    return normalize(row_str(row, "base_currency"))


def base_currency_of_account(c: DatabaseConnection, account_id: int) -> str:
    """
    Return the reporting currency of the account owner.
    """
    row = c.execute(
        "SELECT u.base_currency FROM accounts a JOIN users u ON u.id = a.user_id WHERE a.id=?",
        (account_id,),
    ).fetchone()
    if row is None:
        message = f"owner of account {account_id} not found"
        raise LookupError(message)
    return normalize(row_str(row, "base_currency"))


def to_base(c: DatabaseConnection, amount: int, currency: str, base: str, date: str) -> int:
    """
    Value an amount on its own date; zero needs no exchange rate.
    """
    day = datetime.fromisoformat(validate_transaction_date(date)).date()
    if amount == 0:
        return 0
    return convert(c, amount, currency, base, day.isoformat())


def resolve_currency(c: DatabaseConnection, account_id: int, requested: str | None) -> str:
    """
    Prefer the requested denomination, otherwise use the account currency.
    """
    return normalize(requested, "") or account_currency(c, account_id)
