# Copyright (c) 2026
"""Define connections request and response contracts."""

from uuid import UUID

from pydantic import ConfigDict, Field
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.common import JsonObject
from monori.server.app.connectors.base import (
    ConnectorChallenge,
)
from monori.server.app.domain_types import ConnectionStatus
from monori.server.app.routers import fns_receipts, manual_sync


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class ConnectionBody:
    """Represent ConnectionBody."""

    bank: str
    kind: str
    credentials: JsonObject
    pay_login_id: int | None = Field(default=None, alias="payLoginId")


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class SmsBody:
    """Represent SmsBody."""

    code: str
    challenge_id: UUID | None = Field(default=None, alias="challengeId")


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class AccountSyncSummary:
    """Represent AccountSyncSummary."""

    inserted: int
    skipped: int
    account_id: int = Field(serialization_alias="accountId")
    batch_id: int | None = Field(serialization_alias="batchId")
    date_from: str | None = Field(serialization_alias="dateFrom")
    date_to: str | None = Field(serialization_alias="dateTo")


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class UnmappedTail:
    """Represent UnmappedTail."""

    tail: str
    rows: int


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class SyncResponse:
    """Represent SyncResponse."""

    status: ConnectionStatus
    inserted: int
    skipped: int
    accounts: list[AccountSyncSummary]
    date_from: str | None = Field(serialization_alias="dateFrom")
    date_to: str | None = Field(serialization_alias="dateTo")
    unmapped_tails: list[UnmappedTail] = Field(serialization_alias="unmappedTails")
    receipts: fns_receipts.Report | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class SyncStatusResponse:
    """Represent SyncStatusResponse."""

    status: ConnectionStatus
    message: str | None = None
    challenge: ConnectorChallenge | None = None


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class ConnectionResponse:
    """Represent ConnectionResponse."""

    id: int
    bank: str
    kind: str
    status: ConnectionStatus
    last_sync: str | None = Field(serialization_alias="lastSync", validation_alias="lastSync")
    last_error: str | None = Field(serialization_alias="lastError", validation_alias="lastError")
    has_credentials: bool = Field(
        serialization_alias="hasCredentials", validation_alias="hasCredentials"
    )
    created_at: str = Field(serialization_alias="createdAt", validation_alias="createdAt")
    updated_at: str = Field(serialization_alias="updatedAt", validation_alias="updatedAt")


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class CredentialsPatch:
    """Represent CredentialsPatch."""

    credentials: JsonObject


@pydantic_dataclass(kw_only=True)
class ManualResponse(SyncResponse):
    """Include a separate outcome for each requested source."""

    periods: list[manual_sync.SourceResult]


@pydantic_dataclass(kw_only=True, config=ConfigDict(populate_by_name=True))
class ManualQuestion(SyncStatusResponse):
    """Expose only a rotating public challenge identifier."""

    challenge_id: UUID = Field(serialization_alias="challengeId")
    cancel_run_id: UUID = Field(exclude=True)
