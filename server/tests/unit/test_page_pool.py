# Copyright (c) 2026
"""Exercise lease ownership without a network database."""

from unittest.mock import Mock

import psycopg
import pytest
from fastapi.testclient import TestClient

from monori.server.app import pg_runtime
from monori.server.app.main import app


def test_page_pool_ownership(monkeypatch: pytest.MonkeyPatch) -> None:
    pool = pg_runtime.api_pool("postgresql:///isolated")
    assert pool.closed
    assert pool.min_size == 2
    assert pool.max_size == 8
    fake = Mock(conninfo="test")
    raw = fake.getconn.return_value
    connect = Mock()
    monkeypatch.setattr(pg_runtime.psycopg, "connect", connect)
    with pg_runtime.request_pool(fake):
        c = pg_runtime.Connection("test")
        cursor = c.execute("SELECT 1")
        assert cursor.description is raw.cursor.return_value.description
        c.lock()
        c.commit()
        c.close()
        c.close()
        with pytest.raises(psycopg.InterfaceError):
            cursor.execute("SELECT 2")
        raw.rollback.assert_called_once_with()
        fake.putconn.assert_called_once_with(raw)
        raw.close.assert_not_called()
        raw.rollback.side_effect = psycopg.OperationalError("disconnected")
        pg_runtime.Connection("test").close()
        raw.close.assert_called_once_with()
        assert fake.putconn.call_count == 2
        pg_runtime.Connection("other").close()
    pg_runtime.Connection("test").close()
    assert connect.call_count == 2
    assert connect.return_value.close.call_count == 2


def test_api_pool_lifespan(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MONORI_DATABASE_URL", raising=False)
    monkeypatch.setattr("monori.server.app.main.sync_schedule.enabled", lambda: False)
    with TestClient(app) as client:
        assert client.app_state["monori_pool"] is None


def test_hot_socket_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    ping = Mock()
    monkeypatch.setattr(pg_runtime.ConnectionPool, "check_connection", ping)
    monkeypatch.setattr(pg_runtime, "monotonic", Mock(side_effect=[10, 10, 11, 15, 15]))
    raw = Mock(checked_at=0)
    for _ in range(3):
        pg_runtime.check_socket(raw)
    assert raw.pgconn.consume_input.call_count == 3
    assert ping.call_count == 2
