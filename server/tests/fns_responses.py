# Copyright (c) 2026
"""Synthetic FNS sessions and HTTP responses."""

from http import HTTPStatus

import httpx
import pytest

from monori.common import JsonObject

_SESSION: JsonObject = {"token": "old", "refreshToken": "saved", "sourceDeviceId": "device"}
_CREDENTIALS: JsonObject = {"phone": "+7 (000) 000-00-00", "consent": "yes"}
_FISCAL: JsonObject = {
    "fiscalDriveNumber": "100",
    "fiscalDocumentNumber": 12,
    "fiscalSign": "13",
    "operationType": 1,
    "totalSum": "12.30",
    "ecashTotalSum": "10.00",
    "dateTime": "2026-01-15T12:30:00",
}
_EMPTY: JsonObject = {"receipts": [], "hasMore": False}


def _responses(monkeypatch: pytest.MonkeyPatch, *replies: JsonObject | int) -> list[httpx.Request]:
    pending = iter(replies)
    requests: list[httpx.Request] = []

    def send(_transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        requests.append(request)
        reply = next(pending)
        if isinstance(reply, int):
            return httpx.Response(reply, text="private provider error", request=request)
        return httpx.Response(HTTPStatus.OK, json=reply, request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", send)
    return requests
