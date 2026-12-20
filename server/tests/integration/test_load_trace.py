# Copyright (c) 2026
"""A complete signed-in browser load with an in-memory trace sink."""

import logging
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from monori.server.app import load_trace, main

pytestmark = pytest.mark.integration


def test_load_trace(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="uvicorn.error")
    sink = InMemorySpanExporter()
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "https://invalid.example")
    monkeypatch.setattr(load_trace, "OTLPSpanExporter", Mock(return_value=sink))
    provider = load_trace.provider()
    monkeypatch.setattr(load_trace, "tracer", provider.get_tracer("test"))
    auth = client.get("/api/auth/me")
    trace_id = auth.headers["X-Monori-Trace"]
    client.headers["traceparent"] = auth.headers["X-Monori-Parent"]
    for path in (
        "budgets/view?floor=2020",
        "budgets/view?floor=2020",
        "snapshot?light=1&limit=100",
        "transactions?q=private-description",
    ):
        response = client.get("/api/" + path)
        assert response.status_code == 200
        assert response.headers["X-Monori-Trace"] == trace_id
    assert (
        client.post("/api/performance/budget?paint=480&wasm=35&grid=8&fetch=195").status_code == 204
    )
    assert (
        client.post("/api/performance/budget?paint=-1&wasm=35&grid=8&fetch=195").status_code == 422
    )
    assert "X-Monori-Trace" not in client.get("/api/not-traced").headers
    monkeypatch.setattr(main, "snapshot", Mock(side_effect=RuntimeError("private-error")))
    with pytest.raises(RuntimeError, match="private-error"):
        client.get("/api/snapshot")
    provider.shutdown()
    spans = sink.get_finished_spans()
    assert {s.name for s in spans} >= {
        "db.snapshot",
        "db.budget.facts",
        "mfk.budget_basis",
        "db.transactions.page",
        "usage.record",
    }
    assert any(s.status.status_code == StatusCode.ERROR for s in spans)
    assert any(s.attributes and s.attributes.get("browser.grid_ms") == 8 for s in spans)
    assert any(s.attributes and s.attributes.get("budget.cache") == "hit" for s in spans)
    for span in spans:
        assert not span.events
        assert span.context
        assert span.context.trace_id == int(trace_id, 16)
        assert "private-" not in str(span.attributes)
    logs = "\n".join(record.message for record in caplog.records if "monori_load" in record.message)
    assert trace_id in logs
    assert "private-" not in logs
