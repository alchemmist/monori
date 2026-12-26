# Copyright (c) 2026
"""
Connector interface and registry.

A connector is built from a connection's decrypted credentials and cached
session, then asked to :meth:`sync`. Sync returns freshly parsed rows plus an
updated session to cache. If the bank needs an interactive OTP mid-login, sync
raises :class:`SmsRequiredError`; the caller parks the live connector and later calls
:meth:`resume_sync` with the code the user entered.
"""

import importlib
from functools import cache
from typing import ClassVar, Literal

from pydantic import ConfigDict, Field, TypeAdapter
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.common import JsonObject
from monori.server.app.fns import Receipt

CAPTCHA_REFRESH = "__refresh_captcha__"
MAX_RETRY_AFTER = 86_400
PUBLIC_ERROR_STATUS = "public_error"


@pydantic_dataclass
class ConnectorParam:
    """Represent ConnectorParam."""

    name: str
    label: str = ""
    secret: bool = False
    required: bool = False
    help: str | None = None


@pydantic_dataclass(config=ConfigDict(populate_by_name=True, serialize_by_alias=True))
class ConnectorInfo:
    """Represent ConnectorInfo."""

    bank: str
    kind: str
    label: str
    connection_params: list[ConnectorParam] = Field(serialization_alias="connectionParams")
    account_params: list[ConnectorParam] = Field(serialization_alias="accountParams")

    schedule_sync: bool | None = Field(
        default=None, serialization_alias="scheduleSync", exclude_if=lambda value: value is None
    )
    background_sync: bool = Field(
        default=False, serialization_alias="backgroundSync", exclude_if=lambda value: not value
    )
    archive_sync: bool = Field(
        default=False, serialization_alias="archiveSync", exclude_if=lambda value: not value
    )
    browser_preview: bool = Field(
        default=False, serialization_alias="browserPreview", exclude_if=lambda value: not value
    )
    verified_refresh: bool = Field(
        default=False, serialization_alias="verifiedRefresh", exclude_if=lambda value: not value
    )
    manual_periods: dict[str, str] | None = Field(
        default=None, serialization_alias="manualPeriods", exclude_if=lambda value: value is None
    )

    def __getattr__(self, name: str) -> list[ConnectorParam]:
        """Provide camelCase compatibility aliases for serialized connector params."""
        if name == "connectionParams":
            return self.connection_params
        if name == "accountParams":
            return self.account_params
        raise AttributeError(name)


@pydantic_dataclass
class SyncRow:
    """Represent SyncRow."""

    date: str
    amount: int
    description: str
    bank_category: str
    mcc: str
    card: str
    account_id: int | None = None
    category_id: int | None = None
    duplicate: bool = False
    hash: str = ""
    currency: str = ""
    bank_operation: str | None = Field(
        default=None, repr=False, exclude_if=lambda value: value is None
    )


class ConnectorError(Exception):
    """A sync failed for a reason the user should see (auth rejected, bank down)."""

    checkpoint: JsonObject | None = None


class TemporaryReadError(ConnectorError):
    """An idempotent read failed without changing authentication or provider state."""

    def __init__(self, *, retry_after: int = 0) -> None:
        """Use a provider minimum in seconds, never a raw message or response body."""
        if type(retry_after) is not int or not 0 <= retry_after <= MAX_RETRY_AFTER:
            msg = "Invalid retry delay"
            raise ValueError(msg)
        super().__init__("Temporary read failure")
        self.retry_after = retry_after


class PublicConnectorError(ConnectorError):
    """A sync failed with a sanitized message safe to return through the API."""


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class ConnectorChallenge:
    """
    Describe user input required to continue a connector run.
    """

    kind: Literal["code", "captcha", "captcha_checkbox", "account", "pin", "year", "phrase"]
    prompt: str
    accounts: list[str] = Field(default_factory=list)
    code_length: int | None = Field(
        default=None, serialization_alias="codeLength", validation_alias="codeLength"
    )
    image_url: str | None = Field(
        default=None, serialization_alias="imageUrl", validation_alias="imageUrl"
    )
    can_resend: bool = Field(
        default=False, serialization_alias="canResend", validation_alias="canResend"
    )


class SmsRequiredError(Exception):
    """
    Login reached the OTP step. The caller must collect a code from the user.

    and continue the same connector instance via :meth:`Connector.resume_sync`.
    """

    checkpoint: JsonObject | None = None

    def __init__(self, challenge: ConnectorChallenge) -> None:
        """
        Attach a typed challenge to the control-flow exception.
        """
        super().__init__(challenge.prompt)
        self.challenge = challenge


@pydantic_dataclass
class SyncResult:
    """Rows or receipts pulled in one sync, plus the session to cache for next time."""

    rows: list[SyncRow]
    session: JsonObject | None = None
    receipts: list[Receipt] | None = Field(default=None, exclude_if=lambda value: value is None)
    manual_receipts: bool = Field(default=False, exclude_if=lambda value: not value)


JSON_OBJECT_ADAPTER: TypeAdapter[JsonObject] = TypeAdapter(JsonObject)
SYNC_RESULT_ADAPTER: TypeAdapter[SyncResult] = TypeAdapter(SyncResult)
CONNECTOR_CHALLENGE_ADAPTER: TypeAdapter[ConnectorChallenge] = TypeAdapter(ConnectorChallenge)


class Connector:
    """Represent Connector."""

    bank = ""
    kind = ""
    label = ""

    hidden = False
    single_source = False
    scheduled_session = False

    connection_params: ClassVar[list[ConnectorParam]] = []

    account_params: ClassVar[list[ConnectorParam]] = []

    def __init__(
        self,
        credentials: JsonObject | None,
        session: JsonObject | None = None,
        account_ref: str | None = None,
    ) -> None:
        """Initialize the instance."""
        self.credentials: JsonObject = credentials or {}

        self.session: JsonObject | None = session

        self.account_ref: str | None = account_ref or None

    def sync(self, since: str | None = None) -> SyncResult:
        """
        Pull transactions changed since ``since`` (ISO date string or None for.

        a full pull). Returns a :class:`SyncResult`. Raise :class:`SmsRequiredError`
        to defer to :meth:`resume_sync`, or :class:`ConnectorError` on failure.
        """
        raise NotImplementedError

    def resume_sync(self, code: str) -> SyncResult:
        """Continue a login that raised :class:`SmsRequiredError`, using the OTP code."""
        raise NotImplementedError

    def close(self) -> None:
        """
        Release any live resources (browser, session, worker thread). Called.

        when a pending login is replaced, cancelled or deleted. Safe to call more.
        than once and on a connector that never started.
        """


REGISTRY: dict[tuple[str, str], type[Connector]] = {}


@cache
def _load_builtin_connectors() -> None:
    importlib.import_module("monori.server.app.connectors.tbank_playwright")
    importlib.import_module("monori.server.app.connectors.yandex_pay")
    importlib.import_module("monori.server.app.connectors.fns")


def register(cls: type[Connector]) -> type[Connector]:
    """Handle register."""
    REGISTRY[(cls.bank, cls.kind)] = cls
    return cls


def get_connector_class(bank: str, kind: str) -> type[Connector]:
    """Handle get connector class."""
    _load_builtin_connectors()
    cls = REGISTRY.get((bank, kind))
    if cls is None:
        msg = f"no connector registered for {bank}/{kind}"
        raise ConnectorError(msg)
    return cls


def available_connectors() -> list[ConnectorInfo]:
    """Handle The connectors offered in the UI (registration order, demos excluded)."""
    _load_builtin_connectors()
    return [
        ConnectorInfo(
            bank=cls.bank,
            kind=cls.kind,
            label=cls.label or cls.bank,
            connection_params=cls.connection_params,
            account_params=cls.account_params,
        )
        for cls in REGISTRY.values()
        if not cls.hidden
    ]
