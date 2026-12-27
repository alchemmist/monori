# Copyright (c) 2026
"""Exercise receipt request limits and privacy-safe validation diagnostics."""

import httpx
import pytest

from monori.common import decode_json
from monori.server.app.connectors.base import PublicConnectorError
from monori.server.app.connectors.fns import FnsConnector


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
