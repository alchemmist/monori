# Copyright (c) 2026
"""Define accounts request and response contracts."""

from fastapi import HTTPException
from pydantic import ConfigDict, Field, field_validator
from pydantic.dataclasses import dataclass as pydantic_dataclass
from typing_extensions import TypedDict

from monori.common import JsonValue
from monori.server.app.domain_types import AccountType
from monori.server.app.value_types import Money, TransactionDate


class _AccountTypeValidation:
    """Share the account type error contract on create and patch."""

    @field_validator("type", mode="before")
    @classmethod
    def validate_type(cls, value: JsonValue) -> AccountType | None:
        """Keep invalid account types as the existing 400 API response."""
        if value is None:
            return None
        if not isinstance(value, str):
            raise HTTPException(400, "type must be one of card, cash, savings, other")
        try:
            return AccountType(value)
        except ValueError as error:
            raise HTTPException(400, "type must be one of card, cash, savings, other") from error


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class AccountBody(_AccountTypeValidation):
    """Represent AccountBody."""

    name: str
    type: AccountType | None = None
    off_budget: bool = Field(default=False, alias="offBudget")
    icon: str | None = None
    color: str | None = None
    icon_image: str | None = Field(default=None, alias="iconImage")
    currency: str | None = None
    opening_balance: Money | None = Field(default=None, alias="openingBalance")
    opening_date: TransactionDate | None = Field(default=None, alias="openingDate")
    connection_id: int | None = Field(default=None, alias="connectionId")
    bank_ref: str | None = Field(default=None, alias="bankRef")
    card_tails: list[str] | None = Field(default=None, alias="cardTails")


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class AccountPatch(_AccountTypeValidation):
    """Represent AccountPatch."""

    name: str | None = None
    type: AccountType | None = None
    off_budget: bool | None = Field(default=None, alias="offBudget")
    icon: str | None = None
    color: str | None = None

    icon_image: str | None = Field(default=None, alias="iconImage")
    currency: str | None = None
    opening_balance: Money | None = Field(default=None, alias="openingBalance")
    opening_date: TransactionDate | None = Field(default=None, alias="openingDate")
    archived: bool | None = None

    connection_id: int | None = Field(default=None, alias="connectionId")
    bank_ref: str | None = Field(default=None, alias="bankRef")
    card_tails: list[str] | None = Field(default=None, alias="cardTails")


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class AccountIdResponse:
    """Represent AccountIdResponse."""

    id: int | None


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class Reorder:
    """Represent Reorder."""

    ids: list[int]


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class ReconcileBody:
    """Represent ReconcileBody."""

    actual_balance: Money = Field(alias="actualBalance")


class ReconcileReceipt(TypedDict):
    """Immutable balances with a nullable link to the live adjustment."""

    id: int
    createdAt: str
    actualBalance: int
    computedBalance: int
    delta: int
    adjustmentTxId: int | None
