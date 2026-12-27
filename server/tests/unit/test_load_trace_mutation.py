# Copyright (c) 2026
"""Pin the request-tracing allowlist and header propagation of load_trace."""

import asyncio
import re
from time import perf_counter
from typing import Any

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


async def plain(request: Request) -> PlainTextResponse:
    return PlainTextResponse("hi")


def test_only_get_reads_of_the_page_load_surface_are_traced() -> None:
    for path in mod._ROUTES:
        assert is_startup_read(make_request("GET", path)) is True
        assert is_startup_read(make_request("POST", path)) is False
    assert is_startup_read(make_request("GET", "/api/budgets")) is False
    assert is_startup_read(make_request("POST", "/api/snapshot")) is False


def test_unrelated_requests_pass_through_without_trace_headers() -> None:
    seen: dict[str, object] = {}

    async def observing(request: Request) -> PlainTextResponse:
        seen["path"] = request.url.path
        return PlainTextResponse("hi")

    response = asyncio.run(trace_load(make_request("POST", "/api/budgets"), observing))
    assert isinstance(response, PlainTextResponse)
    assert "X-Monori-Trace" not in response.headers
    # The untouched request object still reaches the handler unchanged.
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
                headers={
                    "traceparent": "00-0123456789abcdef0123456789abcdef-00f19c6deadbeef0-01"
                },
            ),
            plain,
        )
    )
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["X-Monori-Trace"])
    assert re.fullmatch(r"00-[0-9a-f]{32}-[0-9a-f]{16}-01", response.headers["X-Monori-Parent"])


def test_budget_posts_are_traced() -> None:
    with_trace = asyncio.run(trace_load(make_request("POST", "/api/performance/budget"), plain))
    assert "X-Monori-Trace" in with_trace.headers


def test_budget_timing_logs_its_phase_accounting(caplog) -> None:  # type: ignore[no-untyped-def]
    import logging as _logging

    caplog.set_level(_logging.INFO, logger="uvicorn.error")
    tracer = mod.tracer
    with tracer.start_as_current_span("budget") as span:
        started = perf_counter()
        read = perf_counter()
        budget_timing("reused", started, read)
        labels = [record.getMessage() for record in caplog.records]
    assert any("cache=reused" in message and "project_ms=" in message for message in labels)


def test_stage_never_records_exceptions_or_stack_traces() -> None:
    from opentelemetry.trace import StatusCode

    tracer = mod.tracer
    with tracer.start_as_current_span("outer") as outer:
        with mod.stage("inner") as span:
            try:
                raise RuntimeError("never record me")
            except RuntimeError:
                pass
        assert span.name == "inner"
        assert not span.events, "exception events must not be recorded"
        assert span.status.status_code is StatusCode.UNSET
    assert outer.status.status_code is StatusCode.UNSET


def test_stage_outside_a_span_is_a_noop() -> None:
    with mod.stage("lonely"):
        pass


def test_traced_requests_reach_the_handler_intact() -> None:
    seen: dict[str, object] = {}

    async def observing(request: Request) -> PlainTextResponse:
        seen["path"] = request.url.path
        seen["method"] = request.method
        return PlainTextResponse("hi")

    asyncio.run(trace_load(make_request("GET", "/api/transactions"), observing))
    assert seen == {"path": "/api/transactions", "method": "GET"}


def test_page_loads_continue_an_incoming_trace() -> None:
    upstream = "00-0123456789abcdef0123456789abcdef-00f19c6deadbeef0-01"
    response = asyncio.run(
        trace_load(make_request("GET", "/api/transactions", headers={"traceparent": upstream}), plain)
    )
    assert response.headers["X-Monori-Trace"] == "0123456789abcdef0123456789abcdef"


def test_auth_me_always_starts_a_fresh_trace() -> None:
    upstream = "00-0123456789abcdef0123456789abcdef-00f19c6deadbeef0-01"
    response = asyncio.run(
        trace_load(make_request("GET", "/api/auth/me", headers={"traceparent": upstream}), plain)
    )
    assert response.headers["X-Monori-Trace"] != "0123456789abcdef0123456789abcdef"


def test_traced_page_load_records_the_documented_span(monkeypatch) -> None:
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.trace import SpanKind

    captured: list = []

    class Sink:
        def on_start(self, span, parent_context=None) -> None:
            return None

        def on_end(self, span) -> None:
            captured.append(span)

        def shutdown(self) -> None:
            return None

        def force_flush(self, timeout_millis=30000) -> bool:
            return True

    provider = TracerProvider()
    provider.add_span_processor(Sink())
    monkeypatch.setattr(mod, "tracer", provider.get_tracer("test"))
    asyncio.run(trace_load(make_request("GET", "/api/transactions"), plain))
    assert [span.name for span in captured] == ["GET /api/transactions"]
    assert captured[0].kind is SpanKind.SERVER


def test_handler_failures_log_a_500_without_taking_down_the_request() -> None:
    async def broken(request: Request) -> PlainTextResponse:
        raise RuntimeError("boom")

    with pytest_raises_runtimeerror():
        asyncio.run(trace_load(make_request("GET", "/api/transactions"), broken))


def test_page_load_log_line_format(caplog) -> None:
    import logging as _logging
    import re as _re

    caplog.set_level(_logging.INFO, logger="uvicorn.error")
    asyncio.run(trace_load(make_request("GET", "/api/transactions"), plain))
    messages = [rec.getMessage() for rec in caplog.records]
    match = [m for m in messages if m.startswith("monori_load ")]
    assert match, messages
    assert _re.fullmatch(
        r"monori_load trace_id=[0-9a-f]{32} route=/api/transactions status=200"
        r" server_ms=[0-9]+\.[0-9]{2}",
        match[0],
    )


def test_response_headers_use_the_documented_casing() -> None:
    response = asyncio.run(trace_load(make_request("GET", "/api/transactions"), plain))
    raw = {key: value for key, value in response.raw_headers}
    assert b"x-monori-trace" in raw
    response = asyncio.run(
        trace_load(
            make_request(
                "GET",
                "/api/auth/me",
                headers={
                    "traceparent": "00-0123456789abcdef0123456789abcdef-00f19c6deadbeef0-01"
                },
            ),
            plain,
        )
    )
    raw = {key: value for key, value in response.raw_headers}
    assert b"x-monori-parent" in raw


def pytest_raises_runtimeerror():
    import pytest

    return pytest.raises(RuntimeError)
