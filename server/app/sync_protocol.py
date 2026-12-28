# Copyright (c) 2026
"""Private bounded sync protocol shared by local and remote execution."""

from dataclasses import replace
from typing import Protocol, override, runtime_checkable
from uuid import UUID, uuid4

from pydantic import ConfigDict, Field, TypeAdapter, ValidationError
from pydantic.dataclasses import dataclass

from monori.common import JsonObject
from monori.server.app.connectors.base import (
    MAX_RETRY_AFTER,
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
    SyncPeriod,
)


@dataclass(frozen=True, kw_only=True, config=ConfigDict(extra="forbid"))
class StreamStep:
    """Bind a future calendar window to its durable receipt identity."""

    attempt_id: UUID
    period: SyncPeriod


@dataclass(frozen=True, kw_only=True, config=ConfigDict(extra="forbid"))
class BatchAck:
    """Acknowledge one delivery on one live worker generation."""

    stream_id: UUID
    attempt_id: UUID


@dataclass(frozen=True, kw_only=True, config=ConfigDict(extra="forbid"))
class StreamClose:
    """Finish with a committed final delivery or abort only this live generation."""

    stream_id: UUID
    final_attempt: UUID | None = None


class StaleAckError(Exception):
    """Reject unknown or already superseded deliveries without touching the worker."""


@dataclass(frozen=True, kw_only=True, config=ConfigDict(extra="forbid"))
class Scope:
    """Bind an immutable plan to one authenticated source and attempt."""

    user_id: int = Field(gt=0)
    account_id: int = Field(gt=0)
    attempt_id: UUID
    plan: PullPlan
    stream_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    following: tuple[StreamStep, ...] = Field(
        default=(), max_length=31, exclude_if=lambda value: not value
    )

    def ack(self) -> BatchAck:
        """Identify the current batch without exposing any bank cursor."""
        if self.stream_id is None:
            raise StaleAckError
        return BatchAck(stream_id=self.stream_id, attempt_id=self.attempt_id)

    def valid_stream(self) -> bool:
        """Require bounded, contiguous, newest-first windows with distinct receipts."""
        if self.stream_id is None:
            return not self.following and self.plan.capabilities.stream_days is None
        limit = self.plan.capabilities.stream_days
        if limit is None:
            return False
        seen = set()
        end = self.plan.period.end.toordinal()
        for step in (
            StreamStep(attempt_id=self.attempt_id, period=self.plan.period),
            *self.following,
        ):
            period = step.period
            if (
                period.start is None
                or period.end.toordinal() != end
                or end - period.start.toordinal() >= limit
                or step.attempt_id in seen
            ):
                return False
            seen.add(step.attempt_id)
            end = period.start.toordinal() - 1
        return True


@dataclass(frozen=True, kw_only=True, config=ConfigDict(extra="forbid"))
class AnswerKey:
    """Single-use challenge identity, never the service's internal ownership token."""

    attempt_id: UUID
    challenge_id: UUID
    stream_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)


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
class StreamingPull(PeriodConnector, Protocol):
    """Continue the same feed only after the previous closed window commits."""

    def pull_next(self, plan: PullPlan) -> SyncBatch:
        """Return the next whole window using the existing adapter session."""
        ...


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
    stream_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    batch: SyncBatch | None = None
    session: JsonObject | None = None
    challenge: ConnectorChallenge | None = None
    checkpoint: JsonObject | None = None
    key: AnswerKey | None = None
    message: str | None = None
    retry_after: int | None = Field(
        default=None, strict=True, ge=0, le=MAX_RETRY_AFTER, exclude_if=lambda value: value is None
    )


MAX_BATCH_ROWS = 10_000
MAX_BATCH_BYTES = 8 * 1024 * 1024
RECEIPT_PLAN = TypeAdapter(PullPlan)


class NoPendingLoginError(Exception):
    """The login or batch is no longer parked for this connection."""


BATCH = TypeAdapter(SyncBatch)
REPLY = TypeAdapter(PeriodReply)
SCOPE = TypeAdapter(Scope)
ANSWER = TypeAdapter(AnswerKey)
ACK = TypeAdapter(BatchAck)
CLOSE = TypeAdapter(StreamClose)


class PeriodAttempt(Connector):
    """Park the plan with its live adapter, not in client-controlled answers."""

    def __init__(self, adapter: Connector, scope: Scope) -> None:
        """Reject incompatible adapters and multi-window plans before navigation."""
        plan = scope.plan
        if (
            not isinstance(adapter, PlannedConnector)
            or adapter.capabilities != plan.capabilities
            or next(plan.windows()) != plan.period
            or not scope.valid_stream()
            or (scope.stream_id is not None and not isinstance(adapter, StreamingPull))
        ):
            adapter.close()
            msg = "Unsupported sync plan"
            raise ConnectorError(msg)
        self.adapter = adapter
        self.scope = scope
        self.key: AnswerKey | None = None
        self.pending: PeriodResult | None = None
        self.previous: BatchAck | None = None

    def matches(self, close: StreamClose) -> bool:
        """Never release another generation or accept a premature final ACK."""
        return self.scope.stream_id == close.stream_id and (
            close.final_attempt is None
            or (
                self.pending is not None
                and not self.scope.following
                and self.scope.attempt_id == close.final_attempt
            )
        )

    def accept(self, ack: BatchAck, expected: Scope | None = None) -> PeriodResult | None:
        """Claim under the owner lock or replay the sole outstanding response."""
        if self.pending is None:
            raise StaleAckError
        if self.previous == ack:
            if expected is not None and expected != self.scope:
                raise StaleAckError
            return self.pending
        if self.scope.ack() != ack or not self.scope.following:
            raise StaleAckError
        step = self.scope.following[0]
        plan = replace(self.scope.plan, period=step.period)
        successor = replace(
            self.scope, plan=plan, attempt_id=step.attempt_id, following=self.scope.following[1:]
        )
        if expected is not None and expected != successor:
            raise StaleAckError
        self.scope = successor
        self.previous = ack
        self.pending = None
        return None

    @override
    def close(self) -> None:
        """Release the owned browser."""
        self.adapter.close()

    def _pull(self, plan: PullPlan, code: str | None) -> SyncBatch:

        if code is None and self.previous is not None and isinstance(self.adapter, StreamingPull):
            batch = self.adapter.pull_next(plan)
        elif code is None:
            batch = self.adapter.pull(plan, plan.period)
        elif isinstance(self.adapter, InteractivePull):
            batch = self.adapter.resume_pull(plan, code)
        else:
            msg = "Unsupported sync challenge"
            raise ConnectorError(msg)

        return batch

    def advance(self, code: str | None = None) -> PeriodResult:
        """Rotate challenge keys on a frozen plan. Reject oversize batches without truncation."""
        plan = self.scope.plan
        try:
            batch = self._pull(plan, code)
        except SmsRequiredError as error:
            self.key = AnswerKey(
                attempt_id=self.scope.attempt_id,
                challenge_id=uuid4(),
                stream_id=self.scope.stream_id,
            )
            raise PeriodChallengeError(error, self.key) from None
        except ValidationError:
            msg = "Invalid sync batch"
            raise ConnectorError(msg) from None
        if batch.window != plan.period:
            msg = "Unexpected sync window"
            raise ConnectorError(msg)
        if len(batch.rows) > MAX_BATCH_ROWS or len(BATCH.dump_json(batch)) > MAX_BATCH_BYTES:
            batch = SyncBatch(window=plan.period, rows=())
        if self.scope.stream_id is not None and batch.status == "partial":
            msg = "Stream window was not closed"
            raise ConnectorError(msg)
        return PeriodResult(batch, self.adapter.session)
