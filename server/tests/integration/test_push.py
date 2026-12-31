# Copyright (c) 2026
"""Synthetic device data, ephemeral signing keys and in-process mock transport only."""

import json
import logging
import threading
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import httpx
import jwt
import pytest
from cryptography.fernet import InvalidToken
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from monori.server.app import apns, crypto, push
from monori.server.app.db_types import DatabaseCursor
from monori.server.app.deps import conn
from monori.server.tests.conftest import Api, login_as

DEVICE = f"/api/push/devices/{uuid4()}"
BODY = {"token": "ab" * 32, "environment": "sandbox"}
SEND = "/api/admin/announcements"
NOTICE = {"id": str(uuid4()), "title": "Private", "message": "Never put this in an alert"}


@pytest.fixture
def sender(client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> apns.Provider:
    key = ec.generate_private_key(ec.SECP256R1())
    path = tmp_path / "test.p8"
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    monkeypatch.setenv("MONORI_ENCRYPTION_KEY", crypto.generate_key())
    monkeypatch.setenv("MONORI_APNS_ENABLED", "1")
    monkeypatch.setenv("MONORI_APNS_ENVIRONMENT", "sandbox")
    monkeypatch.setenv("MONORI_APNS_TOPIC", "invalid.example.app")
    monkeypatch.setenv("MONORI_APNS_TEAM_ID", "SYNTHETIC1")
    monkeypatch.setenv("MONORI_APNS_KEY_ID", "SYNTHETIC2")
    monkeypatch.setenv("MONORI_APNS_KEY_FILE", str(path))
    configured = apns.configure()
    assert configured is not None
    client.app_state["apns"] = configured
    return configured


@pytest.fixture
def admin(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    monkeypatch.setenv("MONORI_ADMIN_EMAILS", "staff@example.invalid")
    return login_as(client, "staff@example.invalid")


def test_push_private_by_default(anon: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert anon.put(DEVICE, json=BODY).status_code == 401
    assert anon.delete(DEVICE).status_code == 401
    user = login_as(anon, "owner@example.invalid")
    monkeypatch.delenv("MONORI_APNS_ENABLED", raising=False)
    with anon:
        assert anon.put(DEVICE, json=BODY, headers=user).status_code == 503
        assert anon.delete(DEVICE, headers=user).json() == {"ok": True}
    monkeypatch.setenv("MONORI_APNS_ENABLED", "1")
    monkeypatch.delenv("MONORI_APNS_ENVIRONMENT", raising=False)
    assert apns.configure() is None


@pytest.mark.usefixtures("sender")
def test_push_ownership_and_optout(client: TestClient, admin: dict[str, str]) -> None:
    invalid = client.put(DEVICE, json={"token": BODY["token"]})
    assert invalid.status_code == 422
    assert BODY["token"] not in invalid.text
    assert client.put(DEVICE, json={**BODY, "userId": 2}).status_code == 422
    assert client.put(DEVICE, json={**BODY, "environment": "production"}).status_code == 422
    assert client.put(DEVICE, json={**BODY, "token": "abc"}).status_code == 422
    assert client.put(DEVICE, json=BODY).json() == {"ok": True}
    assert client.put(DEVICE, json=BODY, headers=admin).status_code == 409
    assert client.delete(DEVICE, headers=admin).is_success
    assert client.post(SEND, json=NOTICE).status_code == 403
    assert client.post(SEND, headers=admin, json=NOTICE).is_success
    with closing(conn()) as c:
        rows = c.execute("SELECT encrypted,digest FROM push_devices").fetchall()
        assert len(rows) == 1
        assert all(BODY["token"] not in field for field in rows[0])
        assert c.execute("SELECT registration FROM push_outbox").fetchone()
    client.app_state.clear()
    assert client.post(SEND, headers=admin, json={**NOTICE, "id": str(uuid4())}).is_success
    for _ in range(2):
        assert client.delete(DEVICE).json() == {"ok": True}
    with closing(conn()) as c:
        assert not c.execute("SELECT registration FROM push_devices").fetchone()
        assert not c.execute("SELECT registration FROM push_outbox").fetchone()


@pytest.mark.usefixtures("sender")
def test_push_device_limit(client: TestClient) -> None:
    paths = [f"/api/push/devices/{uuid4()}" for _ in range(10)]
    for index, path in enumerate(paths):
        assert client.put(path, json={**BODY, "token": f"{index:064x}"}).is_success
    assert client.put(DEVICE, json=BODY).status_code == 409
    assert client.put(paths[0], json=BODY).is_success
    with closing(conn()) as c:
        assert len(c.execute("SELECT registration FROM push_devices").fetchall()) == 10


def test_push_publish_once(
    client: TestClient,
    sender: apns.Provider,
    admin: dict[str, str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert client.put(DEVICE, json=BODY).is_success
    assert client.post(SEND, headers=admin, json=NOTICE).is_success
    assert client.put(DEVICE, json=BODY).is_success

    def accept(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.sandbox.push.apple.com/3/device/" + BODY["token"]
        assert request.headers["apns-topic"] == sender.topic
        assert request.headers["apns-push-type"] == "alert"
        bearer = request.headers["authorization"].removeprefix("bearer ")
        assert jwt.get_unverified_header(bearer)["kid"] == sender.key_id
        assert (
            jwt.decode(bearer, sender.key.public_key(), algorithms=["ES256"])["iss"] == sender.team
        )
        assert json.loads(request.content) == {
            "aps": {"alert": "New announcement in Monori.", "sound": "default"},
            "event": "announcement",
        }
        return httpx.Response(200)

    fake = httpx.MockTransport(accept)
    assert not push.deliver(replace(sender, topic="other"), fake)
    assert push.deliver(sender, fake)
    assert client.post(SEND, headers=admin, json=NOTICE).is_success
    assert not push.deliver(sender, fake)
    assert BODY["token"] not in caplog.text
    assert sender.bearer not in caplog.text


def test_push_recurring_is_private(
    client: TestClient,
    sender: apns.Provider,
    admin: dict[str, str],
    api: Api,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MONORI_RECURRING", "1")
    assert client.put(DEVICE, json=BODY).is_success
    assert client.put(DEVICE, headers=admin, json={**BODY, "token": "12" * 32}).is_success
    schedule = {
        "accountId": api.default_account(),
        "amount": -7032,
        "payee": "Private",
        "startDate": "2026-01-01",
        "endDate": "2026-01-02",
        "frequency": "daily",
        "autoCreate": False,
    }
    assert client.post("/api/recurring", json=schedule).is_success
    assert len(client.post("/api/recurring/process").json()["dueReminders"]) == 2

    def invalid(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith(BODY["token"])
        assert json.loads(request.content)["event"] == "recurring_reminder"
        assert b"Private" not in request.content
        assert b"7032" not in request.content
        assert client.put(DEVICE, json={**BODY, "token": "cd" * 32}).is_success
        return httpx.Response(410)

    fake = httpx.MockTransport(invalid)
    assert push.deliver(sender, fake)
    assert client.post("/api/recurring/process").is_success
    assert not push.deliver(sender, fake)
    with closing(conn()) as c:
        assert len(c.execute("SELECT registration FROM push_devices").fetchall()) == 2


def test_unreadable_device_consumes_retry_budget(
    client: TestClient,
    sender: apns.Provider,
    admin: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 100
    monkeypatch.setattr(push, "time", lambda: now)
    assert client.put(DEVICE, json=BODY).is_success
    assert client.post(SEND, headers=admin, json=NOTICE).is_success
    monkeypatch.setenv("MONORI_ENCRYPTION_KEY", crypto.generate_key())
    transport = httpx.MockTransport(Mock(side_effect=AssertionError))
    for delay in push.RETRY_DELAYS:
        with pytest.raises(InvalidToken):
            push.deliver(sender, transport)
        assert not push.deliver(sender, transport)
        now += delay
    assert push.deliver(sender, transport)
    assert not push.deliver(sender, transport)
    with closing(conn()) as c:
        assert not c.execute("SELECT 1 FROM push_outbox").fetchone()
        assert c.execute("SELECT 1 FROM push_devices").fetchone()


def test_push_retry_budget(
    client: TestClient,
    sender: apns.Provider,
    admin: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    now = 100
    monkeypatch.setattr(push, "time", lambda: now)
    assert client.put(DEVICE, json=BODY).is_success
    assert client.post(SEND, headers=admin, json=NOTICE).is_success
    responses = iter([429, 503, 0])

    def unavailable(request: httpx.Request) -> httpx.Response:
        status = next(responses)
        if not status:
            raise httpx.ReadTimeout(str(request.url))
        return httpx.Response(status)

    fake = httpx.MockTransport(unavailable)
    for delay in (60, 300, 300):
        assert push.deliver(sender, fake)
        assert not push.deliver(sender, fake)
        now += delay
    assert not push.deliver(sender, fake)
    assert BODY["token"] not in caplog.text
    assert client.post(SEND, headers=admin, json={**NOTICE, "id": str(uuid4())}).is_success
    bad = httpx.MockTransport(lambda _: httpx.Response(400, json={"reason": "BadDeviceToken"}))
    assert push.deliver(sender, bad)
    with closing(conn()) as c:
        assert not c.execute("SELECT registration FROM push_devices").fetchone()


@pytest.mark.usefixtures("sender")
def test_push_worker_resumes_pending_job(
    client: TestClient, admin: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert client.put(DEVICE, json=BODY).is_success
    assert client.post(SEND, headers=admin, json=NOTICE).is_success
    delivered = threading.Event()

    def reject(_request: httpx.Request) -> httpx.Response:
        delivered.set()
        return httpx.Response(403, json={"reason": "InvalidProviderToken"})

    factory = Mock(return_value=httpx.MockTransport(reject))
    monkeypatch.setattr(httpx, "HTTPTransport", factory)
    with client:
        assert delivered.wait(5)
    factory.assert_called_once_with(http1=False, http2=True, trust_env=False)
    with closing(conn()) as c:
        assert not c.execute("SELECT 1 FROM push_outbox").fetchone()
        assert c.execute("SELECT 1 FROM push_devices").fetchone()


def test_push_expired_job_is_not_sent(
    client: TestClient,
    sender: apns.Provider,
    admin: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert client.put(DEVICE, json=BODY).is_success
    monkeypatch.setattr(push, "time", lambda: 10)
    assert client.post(SEND, headers=admin, json=NOTICE).is_success
    monkeypatch.setattr(push, "time", lambda: 3610)
    transport = Mock()
    assert push.deliver(sender, transport)
    assert not push.deliver(sender, transport)
    transport.handle_request.assert_not_called()


def test_invalid_destination_and_malformed_rejection(
    sender: apns.Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert sender.environment == "sandbox"
    monkeypatch.setenv("MONORI_APNS_ENVIRONMENT", "unknown")
    assert apns.configure() is None

    def reject(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.sandbox.push.apple.com"
        return httpx.Response(400, content=b"not json")

    transport = httpx.MockTransport(reject)
    assert sender.send(transport, BODY["token"], "announcement") == apns.Result.REJECTED


def test_push_lost_claim_does_not_send(
    client: TestClient,
    sender: apns.Provider,
    admin: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert client.put(DEVICE, json=BODY).is_success
    assert client.post(SEND, headers=admin, json=NOTICE).is_success
    connection = conn()
    proxy = Mock(wraps=connection)

    def competing_claim(sql: str, values: tuple[str | int, ...]) -> DatabaseCursor:
        if sql.startswith("UPDATE push_outbox"):
            with closing(conn()) as other:
                other.execute("UPDATE push_outbox SET attempts=1,available=available+60")
                other.commit()
        return connection.execute(sql, values)

    proxy.execute.side_effect = competing_claim
    monkeypatch.setattr(push, "conn", lambda: proxy)
    send = Mock(side_effect=AssertionError)
    assert push.deliver(sender, httpx.MockTransport(send))
    send.assert_not_called()
    with closing(conn()) as c:
        row = c.execute("SELECT attempts FROM push_outbox").fetchone()
        assert row is not None
        assert row["attempts"] == 1


def test_push_missing_token_keeps_reservation(
    client: TestClient, sender: apns.Provider, admin: dict[str, str]
) -> None:
    assert client.put(DEVICE, json=BODY).is_success
    assert client.post(SEND, headers=admin, json=NOTICE).is_success
    with closing(conn()) as c:
        c.execute("UPDATE push_devices SET encrypted=?", (crypto.encrypt({}).decode(),))
        c.commit()
    transport = httpx.MockTransport(Mock(side_effect=AssertionError))
    assert push.deliver(sender, transport)
    assert not push.deliver(sender, transport)


@pytest.mark.usefixtures("sender")
def test_push_worker_redacts_unexpected_errors(
    client: TestClient,
    admin: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert client.put(DEVICE, json=BODY).is_success
    assert client.post(SEND, headers=admin, json=NOTICE).is_success
    attempted = threading.Event()

    def fail(request: httpx.Request) -> httpx.Response:
        logging.getLogger("hpack.hpack").warning("%s", request.url)
        attempted.set()
        message = f"private transport failure: {request.url}"
        raise RuntimeError(message)

    monkeypatch.setattr(httpx, "HTTPTransport", Mock(return_value=httpx.MockTransport(fail)))
    with client:
        assert attempted.wait(5)
    assert "APNs worker interrupted" in caplog.text
    assert "RuntimeError: Redacted" in caplog.text
    assert "private transport failure" not in caplog.text
    assert BODY["token"] not in caplog.text
