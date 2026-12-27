# Copyright (c) 2026
"""Pin the browser preview contract of the sync worker beyond raw status checks."""

import logging
import time
from unittest.mock import Mock

import httpx
import pytest
from cryptography.fernet import Fernet

from monori.server.app.connectors.preview import (
    MAX_PREVIEW_BYTES,
    PREVIEW_TIMEOUT,
)
from monori.server.app.remote_runner import RemoteRunner, _decrypt_preview

KEY = Fernet.generate_key()
TICKET = "preview:7"


def test_preview_bytes_boundary_includes_the_maximum_frame() -> None:
    cipher = Fernet(KEY)
    full = cipher.encrypt(TICKET.encode() + b"x" * MAX_PREVIEW_BYTES)
    oversized = cipher.encrypt(TICKET.encode() + b"x" * (MAX_PREVIEW_BYTES + 1))
    assert _decrypt_preview(httpx.Response(200, content=full), cipher, TICKET) == (
        b"x" * MAX_PREVIEW_BYTES
    )
    assert _decrypt_preview(httpx.Response(200, content=oversized), cipher, TICKET) is None


def test_preview_rejects_substituted_or_stale_tickets() -> None:
    cipher = Fernet(KEY)
    other = cipher.encrypt(b"preview:8" + b"x" * 10)
    fresh = cipher.encrypt(TICKET.encode() + b"y" * 10)
    assert _decrypt_preview(httpx.Response(200, content=other), cipher, TICKET) is None
    assert _decrypt_preview(httpx.Response(404, content=fresh), cipher, TICKET) is None
    assert _decrypt_preview(httpx.Response(200, content=b"not fernet"), cipher, TICKET) is None
    assert _decrypt_preview(httpx.Response(200, content=fresh), cipher, TICKET) == b"y" * 10


def test_expired_preview_ciphertext_is_rejected() -> None:
    cipher = Fernet(KEY)
    stale = cipher.encrypt_at_time(TICKET.encode() + b"z", int(time.time()) - 3600)
    assert _decrypt_preview(httpx.Response(200, content=stale), cipher, TICKET) is None


def test_preview_cipher_ttl_matches_the_screen_refresh_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = Fernet(KEY)
    recorder = Mock(wraps=real)
    monkeypatch.setattr("monori.server.app.remote_runner.preview_key", lambda: "raw-ticket")
    monkeypatch.setattr("monori.server.app.remote_runner.preview_cipher", lambda: recorder)
    body: dict[str, bytes] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        ticket = request.headers["X-Monori-Preview"]
        body["frame"] = real.encrypt(ticket.encode() + b"frame")
        return httpx.Response(200, content=body["frame"])

    client = httpx.Client(
        transport=httpx.MockTransport(handler),
        base_url="http://sync",
    )
    assert RemoteRunner("http://sync", client=client).preview(7) == b"frame"
    recorder.decrypt.assert_called_once_with(body["frame"], ttl=15)


def _local_plain(monkeypatch: pytest.MonkeyPatch) -> None:
    """Enable the ticketed plain preview path without a deployed cipher."""
    monkeypatch.setattr("monori.server.app.remote_runner.preview_key", lambda: "local-key")
    monkeypatch.setattr("monori.server.app.remote_runner.preview_cipher", lambda: None)


def test_plain_preview_requires_the_loopback_worker(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _local_plain(monkeypatch)
    caplog.set_level(logging.WARNING)
    image = b"p" * 100

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=image, headers={"content-type": "image/png"})

    local = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://127.0.0.1")
    assert RemoteRunner("http://127.0.0.1", client=local).preview(7) == image
    remote = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://example.com")
    assert RemoteRunner("http://example.com", client=remote).preview(7) is None
    assert any(
        "Browser preview requires an http://127.0.0.1 worker" in record.getMessage()
        for record in caplog.records
    )


def test_plain_preview_rejects_non_png_frames(monkeypatch: pytest.MonkeyPatch) -> None:
    _local_plain(monkeypatch)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"<html>oops</html>" * 400,
            headers={"content-type": "text/html; charset=utf-8"},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://127.0.0.1")
    assert RemoteRunner("http://127.0.0.1", client=client).preview(7) is None


def test_plain_preview_rejects_oversized_frames(monkeypatch: pytest.MonkeyPatch) -> None:
    _local_plain(monkeypatch)
    big = b"q" * (MAX_PREVIEW_BYTES + 1)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=big, headers={"content-type": "image/png"})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://127.0.0.1")
    assert RemoteRunner("http://127.0.0.1", client=client).preview(7) is None


def test_plain_preview_sends_an_extra_ping_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    _local_plain(monkeypatch)
    captured: list[httpx.Request] = []

    def handler(_request: httpx.Request) -> httpx.Response:
        captured.append(_request)
        return httpx.Response(200, content=b"w" * 10, headers={"content-type": "image/png"})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://127.0.0.1")
    assert RemoteRunner("http://127.0.0.1", client=client).preview(7) == b"w" * 10
    values = captured[0].extensions["timeout"]
    assert values["read"] == pytest.approx(PREVIEW_TIMEOUT + 2)
    assert values["connect"] == pytest.approx(10)


def test_preview_never_fires_without_a_preview_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("monori.server.app.remote_runner.preview_key", lambda: "")

    handler = Mock(return_value=httpx.Response(200))
    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://sync")
    assert RemoteRunner("http://sync", client=client).preview(7) is None
    handler.assert_not_called()


def test_preview_transport_failures_come_back_as_none(monkeypatch: pytest.MonkeyPatch) -> None:
    _local_plain(monkeypatch)
    handler = Mock(side_effect=httpx.ConnectError("worker down"))

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://127.0.0.1")
    assert RemoteRunner("http://127.0.0.1", client=client).preview(7) is None
    handler.assert_called_once()


def test_decrypted_frames_flow_through_the_cipher_ticket(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("monori.server.app.remote_runner.preview_key", lambda: "raw-ticket")
    secret = Fernet.generate_key()
    monkeypatch.setattr(
        "monori.server.app.remote_runner.preview_cipher",
        lambda: Fernet(secret),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        ticket = request.headers["X-Monori-Preview"]
        assert ticket.startswith("gAAAA")
        body = Fernet(secret).encrypt(ticket.encode() + b"png-frame")
        return httpx.Response(200, content=body)

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://sync")
    assert RemoteRunner("http://sync", client=client).preview(7) == b"png-frame"
