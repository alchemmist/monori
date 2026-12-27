# Copyright (c) 2026
"""Sync selection and connector dispatch shared by local and remote runs."""

from dataclasses import dataclass

from monori.common import JsonObject
from monori.server.app.connectors import base as connectors
from monori.server.app.connectors.base import ConnectorError, SyncResult
from monori.server.app.connectors.fns import FnsConnector
from monori.server.app.connectors.periods import PullPlan
from monori.server.app.sync_protocol import Scope


@dataclass(frozen=True, slots=True)
class SyncRequest:
    """Represent one account pull requested from a sync runner."""

    connection_id: int
    bank: str
    kind: str
    credentials: JsonObject
    session: JsonObject | None
    since: str | None
    account_ref: str | None = None
    scope: Scope | None = None
    receipt_plan: PullPlan | None = None

    def __post_init__(self) -> None:
        """Keep legacy and typed selection mutually exclusive."""
        if self.receipt_plan is not None and (self.since is not None or self.scope is not None):
            msg = "Cannot combine a receipt period with another selection"
            raise ValueError(msg)
        if self.scope is not None and self.since is not None:
            msg = "Cannot combine since and a period"
            raise ValueError(msg)


def start_connector(
    connector: connectors.Connector, since: str | None, receipt_plan: PullPlan | None
) -> SyncResult:
    """Receipt periods use the account-independent login and result flow."""
    if receipt_plan is None:
        return connector.sync(since)
    if since is not None or not isinstance(connector, FnsConnector):
        msg = "Invalid receipt period"
        raise ConnectorError(msg)
    return connector.sync_receipts(receipt_plan)
