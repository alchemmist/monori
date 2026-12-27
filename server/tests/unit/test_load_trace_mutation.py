# Copyright (c) 2026
"""Pin the request-tracing allowlist and header propagation of load_trace."""

import asyncio
import logging
import re
from time import perf_counter
from typing import Any

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode
from starlette.requests import Request
from starlette.responses import PlainTextResponse

from monori.server.app import load_trace as mod
from monori.server.app.load_trace import budget_timing, is_startup_read, trace_load


def make_request(method: str, path: str, *, headers: dict[str, str] | None = None) -> Request:
    scope: dict[str, Any] = {
        "type": "http",
        "method": method,
        "path": path,
        "raw_path": path.encode(),
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
        "query_string": b"",
        "scheme": "http",
        "server": ("testserver", 80),
        "client": ("127.0.0.1", 1234),
        "http_version": "1.1",
        "app": None,
    }
    return Request(scope)


async def plain(_request: Request) -> PlainTextResponse:
    return PlainTextResponse("hi")


def test_only_get_reads_of_the_page_load_surface_are_traced() -> None:
    for path in ("/api/auth/me", "/api/budgets/view", "/api/snapshot", "/api/transactions"):
        assert is_startup_read(make_request("GET", path)) is True
        assert is_startup_read(make_request("POST", path)) is False
    assert is_startup_read(make_request("GET", "/api/budgets")) is False
    assert is_startup_read(make_request("POST", "/api/snapshot")) is False


def test_unrelated_requests_pass_through_without_trace_headers() -> None:
    seen: dict[str, str] = {}

    async def observing(request: Request) -> PlainTextResponse:
        seen["path"] = request.url.path
        return PlainTextResponse("hi")

    response = asyncio.run(trace_load(make_request("POST", "/api/budgets"), observing))
    assert isinstance(response, PlainTextResponse)
    assert "X-Monori-Trace" not in response.headers
    assert seen == {"path": "/api/budgets"}


def test_startup_reads_receive_a_trace_header() -> None:
    response = asyncio.run(trace_load(make_request("GET", "/api/transactions"), plain))
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["X-Monori-Trace"])
    assert "X-Monori-Parent" not in response.headers


def test_auth_me_propagates_the_parent_header_and_forwarded_trace() -> None:
    response = asyncio.run(
        trace_load(
            make_request(
                "GET",
                "/api/auth/me",
                headers={"traceparent": "00-0123456789abcdef0123456789abcdef-00f19c6deadbeef0-01"},
            ),
            plain,
        )
    )
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["X-Monori-Trace"])
    assert re.fullmatch(r"00-[0-9a-f]{32}-[0-9a-f]{16}-01", response.headers["X-Monori-Parent"])


def test_budget_posts_are_traced() -> None:
    with_trace = asyncio.run(trace_load(make_request("POST", "/api/performance/budget"), plain))
    assert "X-Monori-Trace" in with_trace.headers


def test_budget_timing_logs_its_phase_accounting(caplog: pytest.LogCaptureFixture) -> None:

    caplog.set_level(logging.INFO, logger="uvicorn.error")
    tracer = mod.tracer
    with tracer.start_as_current_span("budget"):
        started = perf_counter()
        read = perf_counter()
        budget_timing("reused", started, read)
        labels = [record.getMessage() for record in caplog.records]
    assert any("cache=reused" in message and "project_ms=" in message for message in labels)


def test_stage_never_records_exceptions_or_stack_traces() -> None:

    tracer = mod.tracer
    with tracer.start_as_current_span("outer") as outer:
        msg = "never record me"
        with pytest.raises(RuntimeError, match=msg), mod.stage("inner") as span:
            raise RuntimeError(msg)
        assert span.name == "inner"
        assert not span.events, "exception events must not be recorded"
        assert span.status.status_code is StatusCode.UNSET
    assert outer.status.status_code is StatusCode.UNSET


def test_stage_outside_a_span_is_a_noop() -> None:
    with mod.stage("lonely"):
        pass


def test_traced_requests_reach_the_handler_intact() -> None:
    seen: dict[str, str] = {}

    async def observing(request: Request) -> PlainTextResponse:
        seen["path"] = request.url.path
        seen["method"] = request.method
        return PlainTextResponse("hi")

    asyncio.run(trace_load(make_request("GET", "/api/transactions"), observing))
    assert seen == {"path": "/api/transactions", "method": "GET"}


def test_page_loads_continue_an_incoming_trace() -> None:
    upstream = "00-0123456789abcdef0123456789abcdef-00f19c6deadbeef0-01"
    response = asyncio.run(
        trace_load(
            make_request("GET", "/api/transactions", headers={"traceparent": upstream}), plain
        )
    )
    assert response.headers["X-Monori-Trace"] == "0123456789abcdef0123456789abcdef"


def test_auth_me_always_starts_a_fresh_trace() -> None:
    upstream = "00-0123456789abcdef0123456789abcdef-00f19c6deadbeef0-01"
    response = asyncio.run(
        trace_load(make_request("GET", "/api/auth/me", headers={"traceparent": upstream}), plain)
    )
    assert response.headers["X-Monori-Trace"] != "0123456789abcdef0123456789abcdef"


def test_traced_page_load_records_the_documented_span(monkeypatch: pytest.MonkeyPatch) -> None:

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(mod, "tracer", provider.get_tracer("test"))
    asyncio.run(trace_load(make_request("GET", "/api/transactions"), plain))
    captured = exporter.get_finished_spans()
    assert [span.name for span in captured] == ["GET /api/transactions"]
    assert captured[0].kind is SpanKind.SERVER


def test_handler_failures_log_a_500_and_propagate(caplog: pytest.LogCaptureFixture) -> None:
    async def broken(_request: Request) -> PlainTextResponse:
        msg = "boom"
        raise RuntimeError(msg)

    caplog.set_level(logging.INFO, logger="uvicorn.error")
    with pytest.raises(RuntimeError, match="boom"):
        asyncio.run(trace_load(make_request("GET", "/api/transactions"), broken))
    assert "route=/api/transactions status=500" in caplog.text


def test_page_load_log_line_format(caplog: pytest.LogCaptureFixture) -> None:

    caplog.set_level(logging.INFO, logger="uvicorn.error")
    asyncio.run(trace_load(make_request("GET", "/api/transactions"), plain))
    messages = [rec.getMessage() for rec in caplog.records]
    match = [m for m in messages if m.startswith("monori_load ")]
    assert match, messages
    assert re.fullmatch(
        r"monori_load trace_id=[0-9a-f]{32} route=/api/transactions status=200"
        r" server_ms=[0-9]+\.[0-9]{2}",
        match[0],
    )


def test_response_headers_use_the_documented_casing() -> None:
    response = asyncio.run(trace_load(make_request("GET", "/api/transactions"), plain))
    raw = dict(response.raw_headers)
    assert b"x-monori-trace" in raw
    response = asyncio.run(
        trace_load(
            make_request(
                "GET",
                "/api/auth/me",
                headers={"traceparent": "00-0123456789abcdef0123456789abcdef-00f19c6deadbeef0-01"},
            ),
            plain,
        )
    )
    raw = dict(response.raw_headers)
    assert b"x-monori-parent" in raw
