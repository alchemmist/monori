# Copyright (c) 2026
"""Content-free browser lifecycle events for Loki and optional OTLP/HTTP traces."""

from __future__ import annotations

import importlib
import logging
import os
from functools import cache
from time import monotonic
from typing import TYPE_CHECKING, Literal, cast
from uuid import uuid4

if TYPE_CHECKING:
    from opentelemetry.trace import Span, Tracer

Stage = Literal[
    "launch",
    "restore",
    "login",
    "navigation_timeout",
    "navigation_interrupted",
    "connection_reset",
    "dns_failure",
    "tls_failure",
    "tls_untrusted",
    "tls_date",
    "tls_hostname",
    "tls_revoked",
    "tls_protocol",
    "tls_version",
    "tls_certificate",
    "entry_retry",
    "fns_captcha",
    "fns_sms_start",
    "fns_sms",
    "fns_renew",
    "fns_receipts",
    "fns_fiscal_data",
    "operations_open",
    "operations_read",
    "operations_export",
    "scope_home",
    "scope_origin",
    "scope_path",
    "scope_subpath",
    "scope_auth",
    "scope_account",
    "scope_dates",
    "scope_extra",
    "scope_missing",
    "scope_reopen",
    "entry_failed",
    "csv_empty",
    "csv_header",
    "csv_short",
    "csv_date",
    "csv_amount",
    "csv_description",
    "csv_status",
    "csv_width",
    "csv_repeated",
    "csv_quoting",
    "csv_value",
    "pay_card_found",
    "pay_card_missing",
    "pay_card_no_source",
    "pay_card_no_dialog",
    "pay_card_no_navigation",
    "pay_card_scope",
    "pay_card_busy",
    "pay_card_link",
    "pay_typed",
    "pay_idle",
    "pay_prompt_visible",
    "pay_alert",
    "pay_resend",
    "pay_code_expired",
    "pay_code_rejected",
    "pay_busy",
    "pay_pin_panel",
    "pay_pin_buttons",
    "pay_pin_keyboard",
    "pay_pin_wait",
    "pay_pin_repeat",
    "pay_pin_unchanged",
    "pay_pin_not_entry",
    "pay_pin_history_check",
    "pay_pin_history_ready",
    "pay_pin_browser_error",
    "pay_keypad_input",
    "pay_password_input",
    "pay_other_input",
    "pay_dialog",
    "pay_frame",
    "pay_offsite",
    "pay_reopen",
    "browser_error",
    "access_blocked",
    "code_changed",
    "history_lost",
    "feed_heading_unknown",
    "feed_heading_missing",
    "feed_date_conflict",
    "feed_order",
    "feed_overlap",
    "feed_busy",
    "feed_no_items",
    "feed_stalled",
    "feed_nested_scroll",
    "feed_window_scroll",
    "feed_transactions",
    "feed_history_fallback",
    "feed_deadline",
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
    sdk = importlib.import_module("monori.server.app.connectors.worker_otel")
    return cast("Tracer", sdk.create_tracer())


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
        self.bank = bank if bank in {"yandex_pay", "split", "tbank", "fns"} else "unknown"
        if os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
            try:
                self.span = worker_tracer().start_span("bank.sync", attributes={"bank": self.bank})
                self.identity = f"{self.span.get_span_context().trace_id:032x}"
            except (ImportError, OSError, RuntimeError, ValueError):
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
            sdk = importlib.import_module("monori.server.app.connectors.worker_otel")
            sdk.set_outcome(self.span, finished=self.last == "finished")
            self.span.end()
            self.span = None
