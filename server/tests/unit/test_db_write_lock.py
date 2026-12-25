# Copyright (c) 2026
import sqlite3
from unittest.mock import Mock

import pytest

from monori.server.app import pg_runtime
from monori.server.app.db import begin_write


def _in_transaction(connection: sqlite3.Connection) -> bool:
    return connection.in_transaction


def test_begin_write_starts_once_and_is_idempotent() -> None:
    connection = sqlite3.connect(":memory:")
    try:
        assert not _in_transaction(connection)
        begin_write(connection)
        assert _in_transaction(connection)
        begin_write(connection)
        assert _in_transaction(connection)
    finally:
        connection.close()


def test_begin_write_locks_pg_connection_without_begin_immediate() -> None:
    """Route PostgreSQL connections through the advisory lock, not raw SQL."""
    connection = Mock(spec=pg_runtime.Connection)
    connection.lock.return_value = None
    begin_write(connection)
    connection.lock.assert_called_once_with()
    connection.execute.assert_not_called()
