# Copyright (c) 2026
"""Define admin request and response contracts."""

from pydantic import ConfigDict, Field
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.server.app.deps import UserResponse

_CONFIG = ConfigDict(extra="forbid", populate_by_name=True)


@pydantic_dataclass(config=_CONFIG)
class AdminTotals:
    """Represent AdminTotals."""

    users: int
    transactions: int
    accounts: int
    connections: int


@pydantic_dataclass(config=_CONFIG)
class RegistrationCount:
    """Represent RegistrationCount."""

    month: str
    count: int


@pydantic_dataclass(config=_CONFIG)
class OverviewResponse:
    """Represent OverviewResponse."""

    totals: AdminTotals
    registrations: list[RegistrationCount]
    db_size_bytes: int = Field(serialization_alias="dbSizeBytes")
    new_users_7d: int = Field(serialization_alias="newUsers7d")
    new_users_30d: int = Field(serialization_alias="newUsers30d")
    active_users_7d: int = Field(serialization_alias="activeUsers7d")


@pydantic_dataclass(config=_CONFIG)
class AdminConnectionSummary:
    """Represent AdminConnectionSummary."""

    status: str
    last_sync: str | None = Field(serialization_alias="lastSync")
    last_error: str | None = Field(serialization_alias="lastError")


@pydantic_dataclass(config=_CONFIG)
class AdminUserSummary:
    """Represent AdminUserSummary."""

    id: int
    email: str
    accounts: int
    transactions: int
    budgets: int
    connection: AdminConnectionSummary | None
    created_at: str = Field(serialization_alias="createdAt")
    last_login: str | None = Field(serialization_alias="lastLogin")
    is_admin: bool = Field(serialization_alias="isAdmin")
    last_transaction: str | None = Field(serialization_alias="lastTransaction")


@pydantic_dataclass(config=_CONFIG)
class AdminAccountSummary:
    """Represent AdminAccountSummary."""

    id: int
    name: str
    type: str
    currency: str
    archived: bool
    balance: int
    transactions: int


@pydantic_dataclass(config=_CONFIG)
class AdminTransactionSummary:
    """Represent AdminTransactionSummary."""

    id: int
    date: str
    amount: int
    description: str
    account: str
    category: str | None


@pydantic_dataclass(config=_CONFIG)
class AdminTransactionDetail(AdminTransactionSummary):
    """Represent AdminTransactionDetail."""

    mcc: str
    comment: str
    source: str


@pydantic_dataclass(config=_CONFIG)
class FeatureCount:
    """Represent FeatureCount."""

    feature: str
    count: int


@pydantic_dataclass(config=_CONFIG)
class UserDetailResponse:
    """Represent UserDetailResponse."""

    user: UserResponse
    accounts: list[AdminAccountSummary]
    recent_transactions: list[AdminTransactionSummary] = Field(
        serialization_alias="recentTransactions"
    )
    feature_usage: list[FeatureCount] = Field(serialization_alias="featureUsage")
    recent_logins: list[str] = Field(serialization_alias="recentLogins")


@pydantic_dataclass(config=_CONFIG)
class DayCount:
    """Represent DayCount."""

    day: str
    count: int


@pydantic_dataclass(config=_CONFIG)
class LoginEvent:
    """Represent LoginEvent."""

    email: str
    at: str


@pydantic_dataclass(config=_CONFIG)
class ActivityResponse:
    """Represent ActivityResponse."""

    features: list[FeatureCount]
    daily: list[DayCount]
    recent_logins: list[LoginEvent] = Field(serialization_alias="recentLogins")


@pydantic_dataclass(config=_CONFIG)
class DeleteTransactionsBody:
    """Represent DeleteTransactionsBody."""

    ids: list[int]


@pydantic_dataclass(config=_CONFIG)
class CreateUserBody:
    """Represent CreateUserBody."""

    email: str
    password: str
