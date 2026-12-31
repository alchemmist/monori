# Copyright (c) 2026
"""Project a verified, pinned ledger without changing the public legacy DTOs."""

from bisect import bisect_right
from collections.abc import Iterator
from contextlib import AbstractContextManager, closing, contextmanager, nullcontext
from dataclasses import dataclass
from operator import itemgetter

import monori_mfk
from pydantic import ConfigDict, Field, TypeAdapter
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.server.app import deps, rates
from monori.server.app.auth import AuthenticatedUser
from monori.server.app.currencies import CURRENCIES, PIVOT_CURRENCY
from monori.server.app.db_records import (
    UserRecord,
    row_int,
    row_optional_int,
    row_optional_str,
    row_str,
)
from monori.server.app.db_types import DatabaseConnection, DatabaseRow
from monori.server.app.ledger_models import (
    AccountResponse,
    BudgetResponse,
    CategoryResponse,
    ConnectionResponse,
    GroupResponse,
    TransactionResponse,
    UserResponse,
)
from monori.server.app.pg_runtime import Connection
from monori.server.app.routers.transaction_pages import _read_page
from monori.server.app.routers.transactions_models import TransactionListFilters
from monori.server.app.transfer_service import TransferResponse
from monori.server.app.value_types import MAX_MONEY, Money, validate_transaction_date

_CONFIG = ConfigDict(extra="forbid", populate_by_name=True)


@pydantic_dataclass(config=_CONFIG, kw_only=True)
class ValuedUser(UserResponse):
    """Include the verified user's reporting denomination."""

    base_currency: str = Field(serialization_alias="baseCurrency", validation_alias="baseCurrency")


@pydantic_dataclass(config=_CONFIG, kw_only=True)
class ValuedAccount(AccountResponse):
    """Keep the original opening balance in account minor units."""

    opening_base_amount: Money = Field(
        serialization_alias="openingBaseAmount", validation_alias="openingBaseAmount"
    )


@pydantic_dataclass(config=_CONFIG, kw_only=True)
class ValuedTransaction(TransactionResponse):
    """Keep the explicit bank fact distinct from the effective account movement."""

    currency: str = Field(..., pattern=r"^[A-Z]{3}$")
    base_amount: Money = Field(serialization_alias="baseAmount", validation_alias="baseAmount")
    account_amount: Money = Field(
        serialization_alias="accountAmount", validation_alias="accountAmount"
    )
    actual_account_amount: Money | None = Field(
        default=None,
        serialization_alias="actualAccountAmount",
        validation_alias="actualAccountAmount",
        exclude_if=lambda value: value is None,
    )


@pydantic_dataclass(config=_CONFIG)
class ValuedPage:
    """The filtered count and only the requested window."""

    total: int
    rows: list[ValuedTransaction]


@pydantic_dataclass(config=_CONFIG, frozen=True)
class RateResponse:
    """Exact ruble quotes, including their publication date."""

    code: str
    numerator: str
    denominator: str
    day: str
    source: str
    stale: bool


@pydantic_dataclass(config=_CONFIG)
class ValuedSnapshot:
    """A complete valued representation, never a mixture of priced and legacy rows."""

    accounts: list[ValuedAccount]
    groups: list[GroupResponse]
    categories: list[CategoryResponse]
    transactions: list[ValuedTransaction]
    transfers: list[TransferResponse]
    budgets: list[BudgetResponse]
    connections: list[ConnectionResponse]
    rates: list[RateResponse]
    base_currency: str = Field(serialization_alias="baseCurrency", validation_alias="baseCurrency")
    transactions_total: int = Field(
        serialization_alias="transactionsTotal", validation_alias="transactionsTotal"
    )


class UnpricedLedgerError(ValueError):
    """A requested valuation cannot be established from this read snapshot."""


def _currency(code: str | None) -> str:
    if not code or code not in CURRENCIES:
        msg = "missing or unconfirmed currency"
        raise UnpricedLedgerError(msg)
    return code


def _day(timestamp: str) -> str:
    try:
        return validate_transaction_date(timestamp)[:10]
    except ValueError as error:
        msg = "invalid valuation date"
        raise UnpricedLedgerError(msg) from error


def _money(amount: int) -> int:
    if not -MAX_MONEY <= amount <= MAX_MONEY:
        msg = "unsafe minor amount"
        raise UnpricedLedgerError(msg)
    return amount


type _History = dict[str, list[tuple[str, rates.Rate]]]


def _quote(history: _History, code: str, day: str) -> rates.Rate:
    if code == PIVOT_CURRENCY:
        return 1, 1
    series = history.get(code, [])
    end = bisect_right(series, day, key=itemgetter(0))
    if not end:
        msg = f"missing dated quote for {code}"
        raise UnpricedLedgerError(msg)
    return series[end - 1][1]


def _convert(history: _History, amount: int, source: str, target: str, day: str) -> int:
    if source == target or amount == 0:
        return amount
    src = _quote(history, source, day)
    dst = _quote(history, target, day)
    try:
        return _money(monori_mfk.convert_minor(amount, *src, *dst))
    except OverflowError as error:
        msg = "conversion overflow"
        raise UnpricedLedgerError(msg) from error


@dataclass(frozen=True, slots=True)
class _Amounts:
    base: int
    account: int
    actual: int | None


def _amounts(row: DatabaseRow, base: str, history: _History) -> _Amounts:
    stored = row_optional_int(row, "base_amount")
    if stored is None:
        msg = "missing reporting amount"
        raise UnpricedLedgerError(msg)
    source = _currency(row_optional_str(row, "currency"))
    account = _currency(row_str(row, "account_currency"))
    day = _day(row_str(row, "date"))
    amount = _money(row_int(row, "amount"))
    if stored != _convert(history, amount, source, base, day):
        msg = "stale reporting amount"
        raise UnpricedLedgerError(msg)
    actual = row_optional_int(row, "actual_account_amount")
    if actual is None:
        native = _convert(history, amount, source, account, day)
    else:
        native = _money(actual)
        if amount * native < 0:
            msg = "opposite posting sign"
            raise UnpricedLedgerError(msg)
    return _Amounts(stored, native, actual)


_USER = """
    SELECT id, email, created_at, is_admin, last_login, default_account_id, base_currency
    FROM users WHERE id=?
"""
_HISTORY = "SELECT code, day, numerator, denominator FROM exchange_rates ORDER BY day"
_TRANSACTIONS = """
    SELECT t.id, t.date, t.amount, t.currency, t.base_amount, t.actual_account_amount,
           a.currency AS account_currency
    FROM transactions t JOIN accounts a ON a.id=t.account_id WHERE a.user_id=?
"""
_OPENINGS = """
    SELECT a.id, a.currency, a.opening_balance,
           COALESCE(a.opening_date, MIN(t.date), ?) AS valuation_date
    FROM accounts a LEFT JOIN transactions t ON t.account_id=a.id
    WHERE a.user_id=? GROUP BY a.id, a.currency, a.opening_balance, a.opening_date
"""


class _LedgerProjection:
    """Validate once per pinned read, then hydrate only the rows of each window."""

    def __init__(self, c: DatabaseConnection, principal: AuthenticatedUser) -> None:
        """Check hidden and visible history together, before returning any values."""
        self._connection: DatabaseConnection | None = c
        self._principal = principal
        user_id = principal.id
        (user,) = c.execute(_USER, (user_id,))
        self._base = _currency(row_str(user, "base_currency"))
        self._user = deps.serialize_user(UserRecord.from_row(user))
        today = rates.today_iso()
        history: _History = {}
        for row in c.execute(_HISTORY):
            rate = row_int(row, "numerator"), row_int(row, "denominator")
            history.setdefault(row_str(row, "code"), []).append((row_str(row, "day"), rate))
        self._amounts = {
            row_int(row, "id"): _amounts(row, self._base, history)
            for row in c.execute(_TRANSACTIONS, (user_id,))
        }
        self._openings: dict[int, int] = {}
        for row in c.execute(_OPENINGS, (today, user_id)):
            opening = _money(row_int(row, "opening_balance"))
            source = _currency(row_str(row, "currency"))
            day = _day(row_str(row, "valuation_date"))
            self._openings[row_int(row, "id")] = _convert(history, opening, source, self._base, day)
        self._rates = TypeAdapter(list[RateResponse]).validate_python(rates.rate_table(c, today))

    def close(self) -> None:
        """Discard readiness when the pinned transaction ends."""
        self._connection = None
        self._amounts.clear()
        self._openings.clear()

    def _active(self) -> DatabaseConnection:
        if self._connection is None:
            msg = "ledger read is closed"
            raise UnpricedLedgerError(msg)
        return self._connection

    def user(self) -> ValuedUser:
        """Use the principal's record and reporting preference from the same read."""
        self._active()
        return ValuedUser(**vars(self._user), base_currency=self._base)

    def _transaction(self, row: TransactionResponse) -> ValuedTransaction:
        """Require a verified price for each row in the requested window."""
        values = self._amounts.get(row.id)
        if values is None:
            msg = "transaction was not verified"
            raise UnpricedLedgerError(msg)
        return ValuedTransaction(
            **vars(row),
            base_amount=values.base,
            account_amount=values.account,
            actual_account_amount=values.actual,
        )

    def page(self, filters: TransactionListFilters) -> ValuedPage:
        """Retain the filtered total without scanning the ledger again."""
        page = _read_page(self._active(), self._principal, filters)
        return ValuedPage(total=page.total, rows=[self._transaction(row) for row in page.rows])

    def snapshot(self, tx_limit: int | None = None) -> ValuedSnapshot:
        """Keep the legacy catalog, totals, order and split/refund hydration."""
        state = deps.snapshot(self._active(), self._principal.id, tx_limit)
        return ValuedSnapshot(
            accounts=[
                ValuedAccount(**vars(a), opening_base_amount=self._openings[a.id])
                for a in state.accounts
            ],
            groups=state.groups,
            categories=state.categories,
            transactions=[self._transaction(row) for row in state.transactions],
            transactions_total=state.transactions_total,
            transfers=state.transfers,
            budgets=state.budgets,
            connections=state.connections,
            rates=self._rates,
            base_currency=self._base,
        )


@contextmanager
def _pinned_read(user: AuthenticatedUser) -> Iterator[_LedgerProjection]:
    with closing(deps.conn()) as c:
        if not isinstance(c, Connection):
            c.execute("PRAGMA query_only=ON")
        deps.begin_ledger_read(c, user.id)
        with closing(_LedgerProjection(c, user)) as read:
            yield read


def ledger_read(
    user: AuthenticatedUser, *, server_ready: bool = False, compatible_client: bool = False
) -> AbstractContextManager[_LedgerProjection | None]:
    """Admit one trusted read session, never a new full scan for each HTTP page."""
    if server_ready is True and compatible_client is True:
        return _pinned_read(user)
    return nullcontext()
