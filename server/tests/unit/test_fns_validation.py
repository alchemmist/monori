# Copyright (c) 2026
"""Exercise receipt request limits and privacy-safe validation diagnostics."""

import httpx
import pytest

from monori.common import JsonValue, decode_json
from monori.server.app.connectors.base import PublicConnectorError
from monori.server.app.connectors.fns import FnsConnector
from monori.server.app.connectors.fns_validation import validation_suffix
from monori.server.tests.fns_responses import _SESSION, _responses


@pytest.mark.parametrize(
    ("body", "field"),
    [
        (b'{"detail":[{"loc":["body","limit"],"msg":"private"}]}', "limit"),
        (b'{"detail":[{"loc":["body","private"]}]}', "unknown"),
        (b"private", "unknown"),
    ],
)
def test_receipt_validation(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, body: bytes, field: str
) -> None:
    requests: list[httpx.Request] = []

    def send(_transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(422, content=body, request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", send)
    with pytest.raises(PublicConnectorError, match="FNS is unavailable") as error:
        FnsConnector({}, {"token": "private"}).sync()
    (request,) = requests
    query = decode_json(request.content)
    assert isinstance(query, dict)
    assert query["limit"] == 10
    assert f"status=422 field={field}" in caplog.text
    assert "private" not in caplog.text + str(error.value)


@pytest.mark.parametrize(("stage", "status"), [("fns_renew", 422), ("fns_receipts", 503)])
def test_other_provider_errors_have_no_validation_label(stage: str, status: int) -> None:
    request = httpx.Request("POST", "https://example.test/receipt")
    response = httpx.Response(status, request=request)
    with pytest.raises(httpx.HTTPStatusError) as error:
        response.raise_for_status()
    assert validation_suffix(error.value, stage) == ""


class _ReceiptReader(FnsConnector):
    def read_page(self) -> None:
        with httpx.Client(base_url="https://example.test/") as client:
            self._receipts(client, None)


@pytest.mark.parametrize(
    ("receipts", "message"),
    [
        (None, "Expected JSON array for FNS receipts"),
        ([None], "Expected JSON object for FNS receipt"),
        ([{"key": None}], "Expected JSON string for FNS receipt key"),
    ],
)
def test_invalid_receipt_page_identifies_the_malformed_field(
    monkeypatch: pytest.MonkeyPatch, receipts: JsonValue, message: str
) -> None:
    _responses(monkeypatch, {"receipts": receipts, "hasMore": False})
    with pytest.raises(TypeError) as error:
        _ReceiptReader({}, _SESSION).read_page()
    assert str(error.value) == message
