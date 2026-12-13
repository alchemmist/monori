# Copyright (c) 2026
"""Private single-window sync protocol shared by local and remote execution."""

from typing import Protocol, override, runtime_checkable
from uuid import UUID, uuid4

from pydantic import ConfigDict, Field, TypeAdapter, ValidationError
from pydantic.dataclasses import dataclass

from monori.common import JsonObject
from monori.server.app.connectors.base import (
    Connector,
    ConnectorChallenge,
    ConnectorError,
    SmsRequiredError,
    SyncResult,
)
from monori.server.app.connectors.periods import (
    PeriodConnector,
    PullPlan,
    SyncBatch,
    SyncCapabilities,
)


@dataclass(frozen=True, kw_only=True, config=ConfigDict(extra="forbid"))
class Scope:
    """Bind an immutable plan to one authenticated source and attempt."""

    user_id: int = Field(gt=0)
    account_id: int = Field(gt=0)
    attempt_id: UUID
    plan: PullPlan


@dataclass(frozen=True, kw_only=True, config=ConfigDict(extra="forbid"))
class AnswerKey:
    """Single-use challenge identity, never the service's internal ownership token."""

    attempt_id: UUID
    challenge_id: UUID


class PeriodChallengeError(SmsRequiredError):
    """Carry the identity required for the next answer."""

    def __init__(self, error: SmsRequiredError, key: AnswerKey) -> None:
        """Preserve the adapter challenge and private login checkpoint."""
        super().__init__(error.challenge)
        self.key = key
        self.checkpoint = error.checkpoint


class PeriodResult(SyncResult):
    """Keep completion evidence alongside the legacy import view."""

    def __init__(self, batch: SyncBatch, session: JsonObject | None) -> None:
        """Expose the same rows to both protocol generations."""
        super().__init__(list(batch.rows), session)
        self.batch = batch


@runtime_checkable
class InteractivePull(PeriodConnector, Protocol):
    """Optional interactive continuation on the same adapter instance."""

    def resume_pull(self, plan: PullPlan, code: str) -> SyncBatch:
        """Continue the frozen request."""
        ...


@runtime_checkable
class PlannedConnector(PeriodConnector, Protocol):
    """Require adapters to confirm the capabilities used at planning time."""

    capabilities: SyncCapabilities


@dataclass(config=ConfigDict(extra="forbid"))
class PeriodReply:
    """Private reply; a typed batch is mandatory on success."""

    attempt: UUID
    status: str
    batch: SyncBatch | None = None
    session: JsonObject | None = None
    challenge: ConnectorChallenge | None = None
    checkpoint: JsonObject | None = None
    key: AnswerKey | None = None
    message: str | None = None


MAX_BATCH_ROWS = 10_000
MAX_BATCH_BYTES = 8 * 1024 * 1024
BATCH = TypeAdapter(SyncBatch)
REPLY = TypeAdapter(PeriodReply)
SCOPE = TypeAdapter(Scope)
ANSWER = TypeAdapter(AnswerKey)


class PeriodAttempt(Connector):
    """Park the plan with its live adapter, not in client-controlled answers."""

    def __init__(self, adapter: Connector, scope: Scope) -> None:
        """Reject incompatible adapters and multi-window plans before navigation."""
        plan = scope.plan
        if (
            not isinstance(adapter, PlannedConnector)
            or adapter.capabilities != plan.capabilities
            or next(plan.windows()) != plan.period
        ):
            adapter.close()
            msg = "Unsupported sync plan"
            raise ConnectorError(msg)
        self.adapter = adapter
        self.scope = scope
        self.key: AnswerKey | None = None

    @override
    def close(self) -> None:
        """Release the owned browser."""
        self.adapter.close()

    def advance(self, code: str | None = None) -> PeriodResult:
        """Keep retries on one plan; rotate the key after every challenge."""
        plan = self.scope.plan
        try:
            if code is None:
                batch = self.adapter.pull(plan, plan.period)
            elif isinstance(self.adapter, InteractivePull):
                batch = self.adapter.resume_pull(plan, code)
            else:
                msg = "Unsupported sync challenge"
                raise ConnectorError(msg)
        except SmsRequiredError as error:
            self.key = AnswerKey(attempt_id=self.scope.attempt_id, challenge_id=uuid4())
            raise PeriodChallengeError(error, self.key) from None
        except ValidationError:
            msg = "Invalid sync batch"
            raise ConnectorError(msg) from None
        if batch.window != plan.period:
            msg = "Unexpected sync window"
            raise ConnectorError(msg)
        if len(batch.rows) > MAX_BATCH_ROWS or len(BATCH.dump_json(batch)) > MAX_BATCH_BYTES:
            # Never truncate a day or certify an interval whose rows were not delivered.
            batch = SyncBatch(window=plan.period, rows=())
        return PeriodResult(batch, self.adapter.session)
