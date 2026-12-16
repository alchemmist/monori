# Copyright (c) 2026
"""Content-free browser lifecycle events for Loki and optional OTLP/HTTP traces."""

from __future__ import annotations

import logging
import os
from functools import cache
from time import monotonic
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

if TYPE_CHECKING:
    from opentelemetry.trace import Span, Tracer

Stage = Literal[
    "launch",
    "restore",
    "login",
    "navigation_timeout",
    "browser_error",
    "access_blocked",
    "code_changed",
    "history_lost",
    "sso",
    "phone",
    "password",
    "confirmation",
    "answer",
    "account_picker",
    "pay",
    "pin",
    "checkpoint",
    "history",
    "login_exhausted",
    "history_redirect",
    "save",
    "finished",
    "failed",
]
log = logging.getLogger("uvicorn.error.monori")


@cache
def worker_tracer() -> Tracer:
    """Load optional worker dependencies only on the configured exporter path."""
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter  # noqa: PLC0415
    from opentelemetry.sdk.resources import Resource  # noqa: PLC0415
    from opentelemetry.sdk.trace import TracerProvider  # noqa: PLC0415
    from opentelemetry.sdk.trace.export import BatchSpanProcessor  # noqa: PLC0415

    provider = TracerProvider(resource=Resource({"service.name": "monori-sync"}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(timeout=5)))
    return provider.get_tracer("monori.sync")


class Journey:
    """One random correlation ID per browser launch, never an account or run ID."""

    def __init__(self) -> None:
        """Do not allocate a browser trace until the worker starts."""
        self.span: Span | None = None
        self.identity = uuid4().hex
        self.started = monotonic()
        self.last: Stage | None = None
        self.bank = "unknown"

    def start(self, bank: str) -> None:
        """Trace only known adapters and never record exception messages or stacks."""
        self.bank = bank if bank in {"yandex_pay", "tbank"} else "unknown"
        if os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
            try:
                self.span = worker_tracer().start_span("bank.sync", attributes={"bank": self.bank})
                self.identity = f"{self.span.get_span_context().trace_id:032x}"
            except Exception:  # noqa: BLE001
                log.warning("bank_trace unavailable")
        self.mark("launch")

    def mark(self, stage: Stage) -> None:
        """Collapse repeated polls while retaining step transitions and elapsed time."""
        if stage == self.last:
            return
        self.last = stage
        log.info(
            "bank_sync trace_id=%s bank=%s stage=%s elapsed_ms=%d",
            self.identity,
            self.bank,
            stage,
            (monotonic() - self.started) * 1000,
        )
        if self.span is not None:
            self.span.add_event(stage)

    def end(self) -> None:
        """Close failed spans as errors, without exporting any provider response."""
        if self.last != "finished":
            self.mark("failed")
        if self.span is not None:
            from opentelemetry.trace import StatusCode  # noqa: PLC0415

            self.span.set_status(StatusCode.OK if self.last == "finished" else StatusCode.ERROR)
            self.span.end()
