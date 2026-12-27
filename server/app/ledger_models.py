# Copyright (c) 2026
"""Define ledger read request and response contracts."""

from pydantic import ConfigDict, Field
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.server.app.domain_types import (
    AccountType,
    CategoryGroupKind,
    ConnectionStatus,
    GoalStatus,
    TransactionSource,
)
from monori.server.app.transfer_service import TransferResponse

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
    description: str
    mcc: str
    comment: str
    source: TransactionSource
    hidden: bool
    splits: list[SplitResponse]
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
    currency: str = Field(default="", exclude_if=lambda value: not value)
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
    transfers: list[TransferResponse]
    budgets: list[BudgetResponse]
    connections: list[ConnectionResponse]
    transactions_total: int = Field(
        ..., serialization_alias="transactionsTotal", validation_alias="transactionsTotal"
    )
