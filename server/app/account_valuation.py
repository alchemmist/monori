# Copyright (c) 2026
"""Check only the accounts affected by a trusted write, on its locked connection."""

import monori_mfk
from fastapi import HTTPException

from monori.server.app import rates
from monori.server.app.currencies import CURRENCIES
from monori.server.app.db_records import RowTypeError, row_int, row_optional_str, row_str
from monori.server.app.db_types import DatabaseConnection, DatabaseRow
from monori.server.app.value_types import MAX_MONEY, validate_transaction_date

_UNCONFIRMED_CURRENCY = "missing or unconfirmed currency"
_ACCOUNT_OPENING = (
    "SELECT a.currency, a.opening_balance, a.opening_date, u.base_currency"
    " FROM accounts a JOIN users u ON u.id=a.user_id WHERE a.id=? AND a.user_id=?"
)
_FIRST_TRANSACTION = "SELECT MIN(date) AS first_date FROM transactions WHERE account_id=?"


def _currency(code: str | None) -> str:
    if code is None or code not in CURRENCIES:
        raise HTTPException(400, _UNCONFIRMED_CURRENCY)
    return code


def _money(amount: int) -> int:
    if not -MAX_MONEY <= amount <= MAX_MONEY:
        raise HTTPException(400, "unsafe minor amount")
    return amount


class AccountValuation:
    """Keep quote lookups local to one account operation, never across writes."""

    def __init__(self, c: DatabaseConnection, user_id: int, account_id: int) -> None:
        """Read both denominations after acquiring the write lock."""
        account = c.execute(_ACCOUNT_OPENING, (account_id, user_id)).fetchone()
        if account is None:
            raise HTTPException(404, "account not found")
        self.currency = _currency(row_str(account, "currency"))
        try:
            preference = row_str(account, "base_currency")
        except RowTypeError as error:
            raise HTTPException(400, _UNCONFIRMED_CURRENCY) from error
        self._base = _currency(preference)
        self.opening_balance = _money(row_int(account, "opening_balance"))
        self._date = row_optional_str(account, "opening_date")
        self._account_id = account_id
        self._c = c
        self._quotes: dict[tuple[str, str], rates.Rate] = {}

    def _quote(self, code: str, day: str) -> rates.Rate:
        key = code, day
        if key not in self._quotes:
            self._quotes[key] = rates.rate_on(self._c, code, day)[0]
        return self._quotes[key]

    def _convert(self, amount: int, source: str, target: str, date: str) -> int:
        try:
            day = validate_transaction_date(date)[:10]
            if _money(amount) == 0 or source == target:
                return amount
            src, dst = self._quote(source, day), self._quote(target, day)
            return _money(monori_mfk.convert_minor(amount, *src, *dst))
        except (ValueError, rates.RateUnavailableError) as error:
            raise HTTPException(400, str(error)) from error
        except OverflowError as error:
            raise HTTPException(400, "conversion overflow") from error

    def to_base(self, amount: int, date: str) -> int:
        """Price an opening or adjustment in the owner's reporting currency."""
        return self._convert(amount, self.currency, self._base, date)

    def check_opening(self) -> None:
        """Only a NULL date follows the earliest transaction, including hidden rows."""
        date = self._date
        if date is None:
            (first,) = self._c.execute(_FIRST_TRANSACTION, (self._account_id,))
            date = row_optional_str(first, "first_date")
        self.to_base(self.opening_balance, rates.today_iso() if date is None else date)

    def moved_base(self, row: DatabaseRow) -> int:
        """Check both destinations without transferring a bank fact to another account."""
        if row["actual_account_amount"] is not None:
            raise HTTPException(409, "cannot reassign an explicit bank posting")
        source = _currency(row_optional_str(row, "currency"))
        amount, date = row_int(row, "amount"), row_str(row, "date")
        base = self._convert(amount, source, self._base, date)
        if self.currency != self._base:
            self._convert(amount, source, self.currency, date)
        return base


def check_openings(c: DatabaseConnection, user_id: int, account_ids: set[int]) -> None:
    """Check surviving accounts after mutation, before the caller commits its write."""
    for account_id in account_ids:
        AccountValuation(c, user_id, account_id).check_opening()


def prices_for_write(
    c: DatabaseConnection, uid: int, account_id: int, *, valued: bool
) -> AccountValuation | None:
    """Read prices only when the trusted caller selected valuation."""
    return AccountValuation(c, uid, account_id) if valued is True else None
