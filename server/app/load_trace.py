# Copyright (c) 2026
"""Correlate allowlisted page loads without recording request or financial data."""

import logging
import os
from collections.abc import Awaitable, Callable
from contextlib import AbstractContextManager, nullcontext
from http import HTTPStatus
from time import perf_counter

from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Span, SpanKind, StatusCode, get_current_span
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from starlette.requests import Request
from starlette.responses import Response

_LOG = logging.getLogger("uvicorn.error")
_ROUTES = {
    "/api/auth/me",
    "/api/budgets/view",
    "/api/snapshot",
    "/api/transactions",
}


def provider() -> TracerProvider:
    """Keep production export opt-in, batched and independent of the sync worker."""
    result = TracerProvider(resource=Resource({"service.name": "monori-api"}))
    if os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
        result.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(timeout=5)))
    return result


tracer = provider().get_tracer("monori.load")


def stage(name: str) -> AbstractContextManager[Span]:
    """Do not capture exception text, stack traces or request parameters."""
    current = get_current_span()
    if not current.is_recording():
        return nullcontext(current)
    return tracer.start_as_current_span(name, record_exception=False, set_status_on_exception=False)


def is_startup_read(request: Request) -> bool:
    """Limit pooling and timing to the page-load API surface."""
    return request.method == "GET" and request.url.path in _ROUTES


async def trace_load(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Include auth, threadpool waits, serialization and usage accounting before headers."""
    route = request.url.path
    if not is_startup_read(request) and not (
        route == "/api/performance/budget" and request.method == "POST"
    ):
        return await call_next(request)
    started = perf_counter()
    context = TraceContextTextMapPropagator().extract(
        {} if route == "/api/auth/me" else {"traceparent": request.headers.get("traceparent", "")}
    )
    with tracer.start_as_current_span(
        f"{request.method} {route}",
        context=context,
        kind=SpanKind.SERVER,
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        trace_id = f"{span.get_span_context().trace_id:032x}"
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Monori-Trace"] = trace_id
            if route == "/api/auth/me":
                response.headers["X-Monori-Parent"] = (
                    f"00-{trace_id}-{span.get_span_context().span_id:016x}-01"
                )
            return response
        finally:
            duration = (perf_counter() - started) * 1000
            span.set_attribute("http.response.status_code", status)
            if status >= HTTPStatus.INTERNAL_SERVER_ERROR:
                span.set_status(StatusCode.ERROR)
            _LOG.info(
                "monori_load trace_id=%s route=%s status=%d server_ms=%.2f",
                trace_id,
                route,
                status,
                duration,
            )


def budget_timing(cache: str, started: float, read: float) -> None:
    """Expose the same phases as Server-Timing even without the exporter."""
    span = get_current_span()
    span.set_attribute("budget.cache", cache)
    _LOG.info(
        "monori_load trace_id=%032x cache=%s read_ms=%.2f project_ms=%.2f",
        span.get_span_context().trace_id,
        cache,
        (read - started) * 1000,
        (perf_counter() - read) * 1000,
    )
