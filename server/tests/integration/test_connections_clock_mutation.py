# Copyright (c) 2026
"""
Pin the timestamp format every bank-connection write shares.

``_now`` is the only clock in the connection router, and six statements feed its
result straight into ``created_at``, ``updated_at``, ``last_sync`` or an import
batch's ``created_at``. None of those columns is ever parsed back, so a format
mutant stays invisible unless a test reads the stored text, and a timezone mutant
stays invisible under a plain string comparison, because an aware and a naive
``datetime`` render to the same characters.

The clock is pinned from both sides: the rendered shape is checked on the value a
real create request persisted, and the argument handed to ``datetime.now`` is
recorded, which is what separates ``now(UTC)`` from a naive ``now(None)``.
"""

import re
from datetime import UTC, datetime, tzinfo
from typing import Any, ClassVar

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

import monori.server.app.connectors.fake
import monori.server.app.routers.connections as conns
from monori.server.tests.conftest import Api

STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")
CREDENTIALS = {"phone": "+70000000000", "password": "pw"}


class _ClockSpy:
    """
    Stand in for the ``datetime`` module the router reads its clock from.
    """

    calls: ClassVar[list[tzinfo | None]] = []

    def now(self, timezone: tzinfo | None = None) -> datetime:
        """
        Record the requested timezone and delegate to the real clock.
        """
        type(self).calls.append(timezone)
        return datetime.now(UTC if timezone is None else timezone)


@pytest.fixture(autouse=True)
def keyed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MONORI_ENCRYPTION_KEY", Fernet.generate_key().decode())


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[tzinfo | None]:
    recorded: list[tzinfo | None] = []

    class Spy:
        def now(self, timezone: tzinfo | None = None) -> datetime:
            recorded.append(timezone)
            return datetime.now(UTC if timezone is None else timezone)

    monkeypatch.setattr(conns, "datetime", Spy())
    return recorded


def _created_connection(client: TestClient) -> dict[str, Any]:
    response = client.post(
        "/api/connections",
        json={"bank": "fake", "kind": "fake", "credentials": CREDENTIALS},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_created_connection_stamps_a_second_resolution_local_timestamp(
    client: TestClient,
) -> None:
    body = _created_connection(client)

    assert STAMP.match(str(body["createdAt"])) is not None
    assert STAMP.match(str(body["updatedAt"])) is not None


def test_connection_clock_asks_for_utc_and_not_the_local_time_zone(
    client: TestClient, clock: list[tzinfo | None]
) -> None:
    _created_connection(client)

    assert clock, "the connection router never read its clock"
    assert set(clock) == {UTC}


def test_cancelled_pending_login_stamps_the_clearing_write(
    api: Api, client: TestClient, clock: list[tzinfo | None]
) -> None:
    created = _created_connection(client)
    client.patch(f"/api/accounts/{api.default_account()}", json={"connectionId": created["id"]})
    assert client.post(f"/api/connections/{created['id']}/sync").json()["status"] == (
        "awaiting_sms"
    )

    assert client.post(f"/api/connections/{created['id']}/cancel").status_code == 200

    connection = api.snapshot().connections[0]
    assert connection.status.value == "disconnected"
    assert STAMP.match(connection.updated_at) is not None
    assert set(clock) == {UTC}


def test_completed_sync_stamps_last_sync_in_the_same_shape(
    api: Api, client: TestClient, clock: list[tzinfo | None]
) -> None:
    created = _created_connection(client)
    client.patch(f"/api/accounts/{api.default_account()}", json={"connectionId": created["id"]})
    assert client.post(f"/api/connections/{created['id']}/sync").json()["status"] == (
        "awaiting_sms"
    )

    assert (
        client.post(f"/api/connections/{created['id']}/sms", json={"code": "0000"}).json()["status"]
        == "connected"
    )

    connection = api.snapshot().connections[0]
    assert STAMP.match(str(connection.last_sync)) is not None
    assert STAMP.match(connection.updated_at) is not None
    assert set(clock) == {UTC}
