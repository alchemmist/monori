# Copyright (c) 2026
"""Exercise the worker's content-free OTLP path without sending any telemetry."""

import logging
import re
from unittest.mock import Mock

import pytest
from opentelemetry.exporter.otlp.proto.http import trace_exporter
from opentelemetry.sdk.trace import export
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from monori.server.app.connectors import diagnostics


def test_without_collector(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", raising=False)
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(diagnostics, "monotonic", Mock(side_effect=[10, 10, 11, 12]))
    journey = diagnostics.Journey()
    assert journey.bank == "unknown"
    assert journey.last is None
    journey.start("private")
    journey.mark("login")
    journey.mark("login")
    journey.end()
    assert journey.span is None
    assert re.fullmatch("[0-9a-f]{32}", journey.identity)
    assert [line.split("elapsed_ms=")[-1] for line in caplog.messages] == ["0", "1000", "2000"]
    for stage, message in zip(["launch", "login", "failed"], caplog.messages, strict=True):
        assert re.fullmatch(
            f"bank_sync trace_id={journey.identity} bank=unknown stage={stage} elapsed_ms=[0-9]+",
            message,
        )


def test_unavailable_exporter(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger=diagnostics.log.name)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "https://example.invalid")
    monkeypatch.setattr(diagnostics, "worker_tracer", Mock(side_effect=RuntimeError("private")))
    journey = diagnostics.Journey()
    journey.start("tbank")
    journey.end()
    assert caplog.messages == ["bank_trace unavailable"]
    assert journey.last == "failed"


@pytest.mark.parametrize(
    ("bank", "status"), [("tbank", StatusCode.OK), ("yandex_pay", StatusCode.ERROR)]
)
def test_trace_correlates_to_loki(
    bank: str, status: StatusCode, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    sink = InMemorySpanExporter()
    factory = Mock(return_value=sink)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "https://example.invalid")
    monkeypatch.setattr(trace_exporter, "OTLPSpanExporter", factory)
    monkeypatch.setattr(export, "BatchSpanProcessor", export.SimpleSpanProcessor)
    diagnostics.worker_tracer.cache_clear()
    try:
        journey = diagnostics.Journey()
        journey.start(bank)
        journey.mark("login")
        if status == StatusCode.OK:
            journey.mark("finished")
        journey.end()
        assert journey.span is None
        journey.end()
    finally:
        diagnostics.worker_tracer.cache_clear()
    factory.assert_called_once_with(timeout=5)
    (span,) = sink.get_finished_spans()
    assert span.status.status_code == status
    assert span.name == "bank.sync"
    assert span.instrumentation_scope is not None
    assert span.instrumentation_scope.name == "monori.sync"
    assert span.resource.attributes["service.name"] == "monori-sync"
    assert span.attributes == {"bank": bank}
    assert span.context is not None
    assert journey.identity == f"{span.context.trace_id:032x}"
    assert f"trace_id={journey.identity} bank={bank}" in caplog.text
    assert [event.name for event in span.events] == [
        "launch",
        "login",
        "finished" if status == StatusCode.OK else "failed",
    ]
