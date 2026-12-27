# Copyright (c) 2026
"""Define transactions request and response contracts."""

from typing import Annotated

from fastapi import Query
from pydantic import ConfigDict, Field
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.server.app.deps import (
    SplitResponse,
    TransactionResponse,
)
from monori.server.app.value_types import Money, TransactionDate

_CONFIG = ConfigDict(extra="forbid", populate_by_name=True)


@pydantic_dataclass(config=_CONFIG)
class TxCreate:
    """Represent TxCreate."""

    date: TransactionDate
    amount: Money
    account_id: int = Field(alias="accountId")
    description: str = ""
    currency: str = Field(default="", pattern="^([A-Z]{3})?$")
    card: str = Field(default="", pattern=r"^(\*[0-9]{4})?$")
    bank_category: str = Field(default="", alias="bankCategory")
    mcc: str = ""
    category_id: int | None = Field(default=None, alias="categoryId")
    comment: str = ""


@pydantic_dataclass(config=_CONFIG)
class TxPatch:
    """Represent TxPatch."""

    date: TransactionDate | None = None
    amount: Money | None = None
    account_id: int | None = Field(default=None, alias="accountId")
    description: str | None = None
    bank_category: str | None = Field(default=None, alias="bankCategory")
    mcc: str | None = None
    category_id: int | None = Field(default=None, alias="categoryId")
    comment: str | None = None
    hidden: bool | None = None


@pydantic_dataclass(config=_CONFIG)
class SplitPart:
    """Represent SplitPart."""

    uid: str | None = Field(default=None, kw_only=True)

    amount: Money
    category_id: int = Field(alias="categoryId")
    comment: str = ""


@pydantic_dataclass(config=_CONFIG)
class SplitBody:
    """Represent SplitBody."""

    parts: list[SplitPart]


@pydantic_dataclass(config=_CONFIG)
class RefundBody:
    """
    Represent a refund link request.
    """

    original_id: int = Field(alias="originalId")
    source_uid: str | None = Field(default=None, alias="sourceUid")
    source_amount: Money | None = Field(default=None, alias="sourceAmount")
    part_uid: str | None = Field(default=None, alias="partUid")


@pydantic_dataclass(config=_CONFIG)
class TransactionListResponse:
    """Represent TransactionListResponse."""

    total: int
    rows: list[TransactionResponse]


@pydantic_dataclass(config=_CONFIG)
class TransactionListFilters:
    """Represent query parameters for the transaction list."""

    from_: Annotated[str | None, Query(alias="from")] = None
    to: str | None = None
    category_id: Annotated[int | None, Query(alias="categoryId")] = None
    account_id: Annotated[int | None, Query(alias="accountId")] = None
    uncategorized: bool = False
    hidden: bool = False
    q: str | None = None
    limit: Annotated[int, Query(ge=1, le=5000)] = 100
    offset: Annotated[int, Query(ge=0)] = 0


@pydantic_dataclass(config=_CONFIG)
class OkResponse:
    """Represent OkResponse."""

    ok: bool


@pydantic_dataclass(config=_CONFIG)
class SplitsResponse:
    """Represent SplitsResponse."""

    splits: list[SplitResponse]


@pydantic_dataclass(config=_CONFIG)
class BulkResponse:
    """Represent BulkResponse."""

    affected: int


@pydantic_dataclass(config=_CONFIG)
class RefundLinkResponse:
    """
    Represent a linked refund.
    """

    ok: bool
    refund_of_id: int = Field(serialization_alias="refundOfId")
    refund_part_id: str | None = Field(serialization_alias="refundPartId")
    category_id: int | None = Field(serialization_alias="categoryId")


@pydantic_dataclass(config=_CONFIG)
class RefundUnlinkResponse:
    """
    Represent an unlinked refund.
    """

    ok: bool
    category_id: int | None = Field(serialization_alias="categoryId")


@pydantic_dataclass(config=_CONFIG)
class RefundSuggestionsResponse:
    """
    Represent candidate purchases for a refund.
    """

    rows: list[TransactionResponse]
