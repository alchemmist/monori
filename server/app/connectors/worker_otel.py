# Copyright (c) 2026
"""Optional SDK bindings loaded only on a trace-enabled browser worker."""

from opentelemetry.exporter.otlp.proto.http import trace_exporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider, export
from opentelemetry.trace import Span, StatusCode, Tracer


def create_tracer() -> Tracer:
    """Use a private provider without installing global instrumentation."""
    provider = TracerProvider(resource=Resource({"service.name": "monori-sync"}))
    provider.add_span_processor(
        export.BatchSpanProcessor(trace_exporter.OTLPSpanExporter(timeout=5))
    )
    return provider.get_tracer("monori.sync")


def set_outcome(span: Span, *, finished: bool) -> None:
    """Never record raw exceptions or set the status message."""
    span.set_status(StatusCode.OK if finished else StatusCode.ERROR)
