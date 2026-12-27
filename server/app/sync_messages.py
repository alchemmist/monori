# Copyright (c) 2026
"""Request and response models for the private sync service."""

from pydantic import ConfigDict, Field
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.common import JsonObject
from monori.server.app.connectors import base as connectors
from monori.server.app.fns import Receipt
from monori.server.app.sync_protocol import AnswerKey


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class RunStatusResponse:
    """Represent RunStatusResponse."""

    status: str
    message: str | None = None
    challenge: connectors.ConnectorChallenge | None = None
    checkpoint: JsonObject | None = None


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class RunDoneResponse:
    """Represent RunDoneResponse."""

    status: str
    rows: list[connectors.SyncRow]
    session: JsonObject | None
    receipts: list[Receipt] | None = Field(default=None, exclude_if=lambda value: value is None)
    manual_receipts: bool = Field(default=False, exclude_if=lambda value: not value)


@pydantic_dataclass(config=ConfigDict(populate_by_name=True, extra="forbid"))
class RunBody:
    """Represent RunBody."""

    bank: str
    kind: str
    credentials: JsonObject
    session: JsonObject | None = None
    since: str | None = None
    receipt_plan: JsonObject | None = None
    account_ref: str | None = Field(default=None, alias="accountRef")


@pydantic_dataclass(config=ConfigDict(populate_by_name=True, extra="forbid"))
class SmsBody:
    """Represent SmsBody."""

    code: str


@pydantic_dataclass(config=ConfigDict(extra="forbid"), kw_only=True)
class PeriodBody(RunBody):
    """The nested JSON preserves strict calendar and timezone validation."""

    scope: JsonObject


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class PeriodAnswer:
    """No plan overrides are accepted while a challenge is parked."""

    code: str
    key: AnswerKey
