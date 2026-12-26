# Copyright (c) 2026
"""Provide backend functionality."""

import json
from collections.abc import Iterable
from dataclasses import dataclass, field

from fastapi import HTTPException
from pydantic import ConfigDict, Field
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.server.app import db as dbmod
from monori.server.app import sync_lease
from monori.server.app.connectors.bank_links import detail_url
from monori.server.app.db_records import (
    AccountRecord,
    BudgetRecord,
    CategoryRecord,
    ConnectionRecord,
    GroupRecord,
    SplitRecord,
    TransactionRecord,
    UserRecord,
    db_int,
    row_int,
    row_str,
)
from monori.server.app.db_types import DatabaseConnection, DatabaseCursor, DatabaseRow
from monori.server.app.domain_types import (
    AccountType,
    CategoryGroupKind,
    ConnectionStatus,
    GoalStatus,
    TransactionSource,
)
from monori.server.app.money import base_currency, to_base
from monori.server.app.pg_runtime import Connection
from monori.server.app.pg_runtime import Cursor as PostgresCursor
from monori.server.app.rates import rate_table, today_iso
from monori.server.app.transfer_service import TransferResponse, list_transfers

_DTO_CONFIG = ConfigDict(extra="forbid", populate_by_name=True)


@pydantic_dataclass(config=_DTO_CONFIG)
class AccountResponse:
    """Represent AccountResponse."""

    id: int
    name: str
    type: AccountType
    icon: str
    color: str
    currency: str
    sort: int
    archived: bool
    icon_image: str | None = Field(
        ..., serialization_alias="iconImage", validation_alias="iconImage"
    )
    opening_balance: int = Field(
        ..., serialization_alias="openingBalance", validation_alias="openingBalance"
    )
    opening_base_amount: int = Field(
        ..., serialization_alias="openingBaseAmount", validation_alias="openingBaseAmount"
    )
    opening_date: str | None = Field(
        ..., serialization_alias="openingDate", validation_alias="openingDate"
    )
    connection_id: int | None = Field(
        ..., serialization_alias="connectionId", validation_alias="connectionId"
    )
    bank_ref: str = Field(..., serialization_alias="bankRef", validation_alias="bankRef")
    card_tails: list[str] = Field(
        ..., serialization_alias="cardTails", validation_alias="cardTails"
    )
    off_budget: bool = Field(
        default=False, serialization_alias="offBudget", validation_alias="offBudget"
    )


@pydantic_dataclass(config=_DTO_CONFIG)
class GroupResponse:
    """Represent GroupResponse."""

    id: int
    name: str
    sort: int
    kind: CategoryGroupKind


@pydantic_dataclass(config=_DTO_CONFIG)
class CategoryResponse:
    """Represent CategoryResponse."""

    id: int
    name: str
    keywords: str
    sort: int
    archived: bool
    group_id: int = Field(..., serialization_alias="groupId", validation_alias="groupId")
    goal_target: int | None = Field(
        ..., serialization_alias="goalTarget", validation_alias="goalTarget"
    )
    goal_status: GoalStatus | None = Field(
        ..., serialization_alias="goalStatus", validation_alias="goalStatus"
    )
    goal_target_date: str | None = Field(
        ..., serialization_alias="goalTargetDate", validation_alias="goalTargetDate"
    )


@pydantic_dataclass(config=_DTO_CONFIG)
class SplitResponse:
    """Represent SplitResponse."""

    id: int
    uid: str | None = Field(default=None, kw_only=True)
    amount: int
    comment: str
    category_id: int = Field(..., serialization_alias="categoryId", validation_alias="categoryId")


@pydantic_dataclass(config=_DTO_CONFIG)
class TransactionResponse:
    """Represent TransactionResponse."""

    id: int
    date: str
    amount: int
    currency: str
    description: str
    mcc: str
    comment: str
    source: TransactionSource
    hidden: bool
    splits: list[SplitResponse]
    base_amount: int = Field(..., serialization_alias="baseAmount", validation_alias="baseAmount")
    account_amount: int = Field(
        ..., serialization_alias="accountAmount", validation_alias="accountAmount"
    )
    bank_category: str = Field(
        ..., serialization_alias="bankCategory", validation_alias="bankCategory"
    )
    category_id: int | None = Field(
        ..., serialization_alias="categoryId", validation_alias="categoryId"
    )
    account_id: int = Field(..., serialization_alias="accountId", validation_alias="accountId")
    transfer_id: str | None = Field(
        ..., serialization_alias="transferId", validation_alias="transferId"
    )
    refund_of_id: int | None = Field(
        ..., serialization_alias="refundOfId", validation_alias="refundOfId"
    )
    refund_part_id: str | None = Field(
        default=None,
        kw_only=True,
        serialization_alias="refundPartId",
        validation_alias="refundPartId",
        exclude_if=lambda value: value is None,
    )
    refund_ids: list[int] = Field(
        ..., serialization_alias="refundIds", validation_alias="refundIds"
    )
    refund_amounts: dict[int, int] = Field(
        ..., serialization_alias="refundAmounts", validation_alias="refundAmounts"
    )
    card: str = Field(default="", exclude_if=lambda value: not value)
    bank_url: str | None = Field(
        default=None,
        serialization_alias="bankUrl",
        validation_alias="bankUrl",
        exclude_if=lambda value: value is None,
    )


@pydantic_dataclass(config=_DTO_CONFIG)
class UserResponse:
    """Represent UserResponse."""

    id: int
    email: str
    created_at: str = Field(..., serialization_alias="createdAt", validation_alias="createdAt")
    is_admin: bool = Field(..., serialization_alias="isAdmin", validation_alias="isAdmin")
    last_login: str | None = Field(
        ..., serialization_alias="lastLogin", validation_alias="lastLogin"
    )
    base_currency: str = Field(
        ..., serialization_alias="baseCurrency", validation_alias="baseCurrency"
    )
    default_account_id: int | None = Field(
        ..., serialization_alias="defaultAccountId", validation_alias="defaultAccountId"
    )


@pydantic_dataclass(config=_DTO_CONFIG)
class ConnectionResponse:
    """Represent ConnectionResponse."""

    id: int
    bank: str
    kind: str
    status: ConnectionStatus
    last_sync: str | None = Field(..., serialization_alias="lastSync", validation_alias="lastSync")
    last_error: str | None = Field(
        ..., serialization_alias="lastError", validation_alias="lastError"
    )
    has_credentials: bool = Field(
        ..., serialization_alias="hasCredentials", validation_alias="hasCredentials"
    )
    created_at: str = Field(..., serialization_alias="createdAt", validation_alias="createdAt")
    updated_at: str = Field(..., serialization_alias="updatedAt", validation_alias="updatedAt")


@pydantic_dataclass(config=_DTO_CONFIG)
class BudgetResponse:
    """Represent BudgetResponse."""

    year: int
    month: int
    amount: int
    category_id: int = Field(..., serialization_alias="categoryId", validation_alias="categoryId")


@pydantic_dataclass(config=_DTO_CONFIG)
class IdResponse:
    """Represent IdResponse."""

    id: int | None


@pydantic_dataclass(config=_DTO_CONFIG)
class LedgerCatalog:
    """Reference data for editors that do not need a transaction ledger."""

    accounts: list[AccountResponse]
    groups: list[GroupResponse]
    categories: list[CategoryResponse]


@pydantic_dataclass(config=_DTO_CONFIG)
class SnapshotResponse(LedgerCatalog):
    """Represent SnapshotResponse."""

    transactions: list[TransactionResponse]
    transfers: list["TransferResponse"]
    budgets: list[BudgetResponse]
    connections: list[ConnectionResponse]
    rates: list[dict[str, str | float | bool]]
    base_currency: str = Field(
        ..., serialization_alias="baseCurrency", validation_alias="baseCurrency"
    )
    transactions_total: int = Field(
        ..., serialization_alias="transactionsTotal", validation_alias="transactionsTotal"
    )


def begin_ledger_read(c: DatabaseConnection, user_id: int) -> str:
    """Pin the revision, metadata and related financial rows to one database snapshot."""
    if isinstance(c, Connection):
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    else:
        c.execute("BEGIN")
    row = c.execute("SELECT ledger_revision FROM users WHERE id=?", (user_id,)).fetchone()
    if row is None:
        raise HTTPException(401, "Session expired")
    return str(db_int(row[0], "ledger_revision"))


def conn() -> dbmod.DatabaseConnection:
    """Handle conn."""
    return dbmod.connect()


def serialize_group(group: GroupRecord) -> GroupResponse:
    """Handle serialize group."""
    return GroupResponse(id=group.id, name=group.name, sort=group.sort, kind=group.kind)


def serialize_category(category: CategoryRecord) -> CategoryResponse:
    """Handle serialize category."""
    return CategoryResponse(
        id=category.id,
        group_id=category.group_id,
        name=category.name,
        keywords=category.keywords,
        sort=category.sort,
        archived=category.archived,
        goal_target=category.goal_target,
        goal_status=category.goal_status,
        goal_target_date=category.goal_target_date,
    )


def serialize_account(
    account: AccountRecord,
    c: DatabaseConnection | None = None,
    user_id: int | None = None,
    first_transaction_date: str | None = None,
    reporting_currency: str | None = None,
) -> AccountResponse:
    """Handle serialize account."""
    opening_base_amount = account.opening_balance
    if c is not None and user_id is not None:
        opening_base_amount = to_base(
            c,
            account.opening_balance,
            account.currency,
            reporting_currency or base_currency(c, user_id),
            account.opening_date or first_transaction_date or today_iso(),
        )
    return AccountResponse(
        id=account.id,
        name=account.name,
        type=account.type,
        icon=account.icon,
        color=account.color,
        icon_image=account.icon_image,
        currency=account.currency,
        sort=account.sort,
        archived=account.archived,
        off_budget=account.off_budget,
        opening_balance=account.opening_balance,
        opening_base_amount=opening_base_amount,
        opening_date=account.opening_date,
        connection_id=account.connection_id,
        bank_ref=account.bank_ref,
        card_tails=[tail for tail in account.card_tails.split(",") if tail],
    )


def serialize_accounts(
    c: DatabaseConnection,
    user_id: int,
    accounts: Iterable[AccountRecord],
) -> list[AccountResponse]:
    """
    Serialize accounts with one lookup for their earliest transaction dates.
    """
    records = list(accounts)
    if not records:
        return []
    account_ids = [account.id for account in records]
    reporting_currency = base_currency(c, user_id)
    first_dates = {
        row_int(row, "account_id"): row_str(row, "first_date")
        for row in c.execute(
            "SELECT account_id, MIN(date) AS first_date FROM transactions"
            " WHERE account_id IN (SELECT value FROM json_each(?)) GROUP BY account_id",
            (json.dumps(account_ids),),
        )
    }
    return [
        serialize_account(
            account,
            c,
            user_id,
            first_dates.get(account.id),
            reporting_currency,
        )
        for account in records
    ]


@dataclass
class RefundDetails:
    """
    Linked refund metadata for one transaction.
    """

    original_id: int | None = None
    amounts: dict[int, int] = field(default_factory=dict)
    part_id: str | None = None


def serialize_tx(
    c: DatabaseConnection,
    transaction: TransactionRecord,
    account_currency: str,
    splits: Iterable[SplitRecord] = (),
    refunds: RefundDetails | None = None,
) -> TransactionResponse:
    """Handle serialize tx."""
    account_amount = to_base(
        c,
        transaction.amount,
        transaction.currency,
        account_currency,
        transaction.date,
    )
    return TransactionResponse(
        id=transaction.id,
        date=transaction.date,
        amount=transaction.amount,
        currency=transaction.currency,
        base_amount=transaction.base_amount,
        account_amount=account_amount,
        description=transaction.description,
        bank_category=transaction.bank_category,
        mcc=transaction.mcc,
        category_id=transaction.category_id,
        account_id=transaction.account_id,
        transfer_id=transaction.transfer_id,
        comment=transaction.comment,
        source=transaction.source,
        hidden=transaction.hidden,
        card=transaction.card,
        bank_url=detail_url(transaction.bank_operation),
        refund_of_id=refunds.original_id if refunds else None,
        refund_part_id=refunds.part_id if refunds else None,
        refund_ids=sorted(refunds.amounts) if refunds else [],
        refund_amounts=refunds.amounts if refunds else {},
        splits=[
            SplitResponse(
                id=split.id,
                uid=split.uid,
                category_id=split.category_id,
                amount=split.amount,
                comment=split.comment,
            )
            for split in splits
        ],
    )


def serialize_transactions(
    cur: DatabaseCursor,
    rows: Iterable[DatabaseRow],
) -> list[TransactionResponse]:
    """Handle serialize transactions."""
    transactions = []
    account_currencies: dict[int, str] = {}
    for row in rows:
        transaction = TransactionRecord.from_row(row)
        transactions.append(transaction)
        keys = row.keys()
        if "account_currency" in keys:
            account_currencies[transaction.account_id] = row_str(row, "account_currency")
    if not transactions:
        return []
    ids = [transaction.id for transaction in transactions]
    account_ids = {transaction.account_id for transaction in transactions}
    if missing := account_ids - account_currencies.keys():
        for row in cur.execute(
            "SELECT id, currency FROM accounts WHERE id IN (SELECT value FROM json_each(?))",
            (json.dumps(sorted(missing)),),
        ):
            account_currencies[row_int(row, "id")] = row_str(row, "currency")
        if len(account_currencies) != len(account_ids):
            message = "transaction account currency is unavailable"
            raise RuntimeError(message)
    by_tx: dict[int, list[SplitRecord]] = {}
    refund_of: dict[int, int] = {}
    targets: dict[int, str] = {}
    refunds: dict[int, dict[int, int]] = {}
    requested = json.dumps(ids)
    for split in cur.execute(
        "SELECT id, transaction_id, category_id, amount, comment, CAST(uid AS TEXT) AS uid"
        " FROM splits WHERE transaction_id IN (SELECT value FROM json_each(?))"
        " ORDER BY transaction_id, sort, id",
        (requested,),
    ):
        record = SplitRecord.from_row(split)
        by_tx.setdefault(record.transaction_id, []).append(record)
    for link in cur.execute(
        """
        WITH requested(id) AS (SELECT value FROM json_each(?)),
        matching AS (
        SELECT r.refund_tx_id, r.original_tx_id, r.part_uid FROM refund_links r
        JOIN requested q ON q.id=r.refund_tx_id
        UNION
        SELECT r.refund_tx_id, r.original_tx_id, r.part_uid FROM refund_links r
        JOIN requested q ON q.id=r.original_tx_id)
        SELECT m.refund_tx_id, m.original_tx_id, refund.amount,
        CAST(m.part_uid AS TEXT) AS part_uid
        FROM matching m
        JOIN transactions refund ON refund.id=m.refund_tx_id
        JOIN accounts refund_account ON refund_account.id=refund.account_id
        JOIN transactions original ON original.id=m.original_tx_id
        JOIN accounts original_account ON original_account.id=original.account_id
        WHERE refund_account.user_id=original_account.user_id
        """,
        (requested,),
    ):
        refund_id = row_int(link, "refund_tx_id")
        original_id = row_int(link, "original_tx_id")
        refund_of[refund_id] = original_id
        if link["part_uid"] is not None:
            targets[refund_id] = row_str(link, "part_uid")
        refunds.setdefault(original_id, {})[refund_id] = row_int(link, "amount")
    return [
        serialize_tx(
            cur.conn if isinstance(cur, PostgresCursor) else cur.connection,
            tx,
            account_currencies[tx.account_id],
            by_tx.get(tx.id, ()),
            RefundDetails(refund_of.get(tx.id), refunds.get(tx.id, {}), targets.get(tx.id)),
        )
        for tx in transactions
    ]


def serialize_user(user: UserRecord) -> UserResponse:
    """Handle A user, without the password hash."""
    return UserResponse(
        id=user.id,
        email=user.email,
        created_at=user.created_at,
        is_admin=user.is_admin,
        last_login=user.last_login,
        base_currency=user.base_currency,
        default_account_id=user.default_account_id,
    )


def serialize_connection(connection: ConnectionRecord) -> ConnectionResponse:
    """Handle A bank connection, without any secret material (credentials/session)."""
    return ConnectionResponse(
        id=connection.id,
        bank=connection.bank,
        kind=connection.kind,
        status=connection.status,
        last_sync=connection.last_sync,
        last_error=connection.last_error,
        has_credentials=connection.has_credentials,
        created_at=connection.created_at,
        updated_at=connection.updated_at,
    )


def serialize_budget(budget: BudgetRecord) -> BudgetResponse:
    """Handle serialize budget."""
    return BudgetResponse(
        category_id=budget.category_id,
        year=budget.year,
        month=budget.month,
        amount=budget.amount,
    )


LIGHT_SNAPSHOT_TX_LIMIT = 500

TX_COLUMNS = (
    "SELECT t.id, t.date, t.amount, t.description, t.bank_category, t.mcc,"
    " t.category_id, t.account_id, t.transfer_id, t.comment, t.source, t.hidden,"
    " t.bank_operation, t.currency, t.card, t.base_amount, a.currency AS account_currency"
    " FROM transactions t JOIN accounts a ON a.id = t.account_id"
    " WHERE a.user_id=? AND t.hidden = 0"
)


def _snapshot_transactions(
    cur: DatabaseCursor,
    uid: tuple[int],
    tx_limit: int | None,
) -> list[TransactionResponse]:
    """
    Handle The newest ``tx_limit`` transactions, handed back in the canonical.

    ``date, id`` order the client keeps them in. ``None`` means all of them.
    """
    if tx_limit is None:
        return serialize_transactions(cur, cur.execute(f"{TX_COLUMNS} ORDER BY t.date, t.id", uid))
    rows = cur.execute(f"{TX_COLUMNS} ORDER BY t.date DESC, t.id DESC LIMIT ?", (*uid, tx_limit))
    return serialize_transactions(cur, reversed(list(rows)))


def ledger_catalog(cur: DatabaseCursor, user_id: int) -> LedgerCatalog:
    """Read the account and category catalog without history or balances."""
    uid = (user_id,)
    return LedgerCatalog(
        accounts=serialize_accounts(
            cur.conn if isinstance(cur, PostgresCursor) else cur.connection,
            user_id,
            (
                AccountRecord.from_row(r)
                for r in cur.execute(
                    "SELECT id, name, type, icon, color, icon_image, currency, sort, archived,"
                    " off_budget, opening_balance, opening_date, connection_id, bank_ref,"
                    " card_tails FROM accounts WHERE user_id=? ORDER BY sort, id",
                    uid,
                )
            ),
        ),
        groups=[
            serialize_group(GroupRecord.from_row(r))
            for r in cur.execute(
                "SELECT g.id, g.name, g.sort, t.type AS kind FROM category_groups g"
                " JOIN category_group_types t ON t.id=g.type_id WHERE g.user_id=?"
                " ORDER BY g.sort, g.id",
                uid,
            )
        ],
        categories=[
            serialize_category(CategoryRecord.from_row(r))
            for r in cur.execute(
                "SELECT c.id, c.group_id, c.name, c.keywords, c.sort, c.archived,"
                " c.goal_target, c.goal_status, c.goal_target_date"
                " FROM categories c JOIN category_groups g ON g.id = c.group_id"
                " WHERE g.user_id=? ORDER BY c.sort, c.id",
                uid,
            )
        ],
    )


def snapshot(c: DatabaseConnection, user_id: int, tx_limit: int | None = None) -> SnapshotResponse:
    """Handle snapshot."""
    cur = c.cursor()
    uid = (user_id,)
    transactions = _snapshot_transactions(cur, uid, tx_limit)

    if tx_limit is None or len(transactions) < tx_limit:
        transactions_total = len(transactions)
    else:
        count_row = cur.execute(
            "SELECT COUNT(*) FROM transactions t JOIN accounts a ON a.id = t.account_id"
            " WHERE a.user_id=? AND t.hidden = 0",
            uid,
        ).fetchone()
        if count_row is None:
            msg = "transaction count query returned no row"
            raise RuntimeError(msg)
        transactions_total = db_int(count_row[0], "count")
    catalog = ledger_catalog(cur, user_id)
    return SnapshotResponse(
        base_currency=base_currency(c, user_id),
        rates=rate_table(c),
        accounts=catalog.accounts,
        groups=catalog.groups,
        categories=catalog.categories,
        transactions=transactions,
        transactions_total=transactions_total,
        transfers=list_transfers(c, user_id),
        budgets=[
            serialize_budget(BudgetRecord.from_row(r))
            for r in cur.execute(
                "SELECT b.category_id, b.year, b.month, b.amount FROM budgets b"
                " JOIN categories c ON c.id = b.category_id"
                " JOIN category_groups g ON g.id = c.group_id"
                " WHERE g.user_id=? ORDER BY b.year, b.month, b.category_id",
                uid,
            )
        ],
        connections=[
            serialize_connection(ConnectionRecord.from_row(r))
            for r in cur.execute(
                "SELECT bc.id, bc.bank, bc.kind, CASE WHEN bc.status='awaiting_sms'"
                " AND l.expires_at<=? THEN 'disconnected' ELSE bc.status END AS status,"
                " bc.last_sync, bc.last_error, bc.credentials_encrypted,"
                " bc.created_at, bc.updated_at"
                " FROM bank_connections bc LEFT JOIN sync_leases l ON l.connection_id=bc.id"
                " WHERE bc.user_id=? ORDER BY bc.id",
                (sync_lease.database_time(c), user_id),
            )
        ],
    )
