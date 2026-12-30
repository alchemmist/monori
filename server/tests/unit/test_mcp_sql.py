# Copyright (c) 2026
"""Check the SQL filter's protocol and resource boundaries independently of MCP transport."""

import asyncio
import json
import sys
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from monori.server.app import mcp_sql
from monori.server.app.auth import AuthenticatedUser
from monori.server.app.mcp_server import _add_body
from monori.server.app.mcp_sql import _PROJECTION, _SCRIPT, _execute, _project

_USER = AuthenticatedUser(
    41, "test@example.com", "2026-01-01", is_admin=False, last_login=None, default_account_id=None
)
_QUERY = "SELECT id FROM transactions WHERE description='Кофе'"


def test_projection_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    db = Mock()
    rows = [(1, "Кофе"), (2, "Чай")]
    db.execute.return_value.fetchall.return_value = rows
    monkeypatch.setattr(mcp_sql, "conn", lambda: db)
    payload = json.dumps([_QUERY, rows, 100, 0], ensure_ascii=False).encode()
    monkeypatch.setattr(mcp_sql, "_MAX_ROWS", 2)
    monkeypatch.setattr(mcp_sql, "_MAX_BYTES", len(payload))
    assert _project(41, _QUERY, 100, 0) == payload
    db.execute.assert_called_once_with(_PROJECTION, (41, 3))
    db.close.assert_called_once()
    for key, limit, message in [
        ("_MAX_BYTES", len(payload) - 1, "Ledger exceeds the SQL filter size limit."),
        ("_MAX_ROWS", 1, "Ledger exceeds the 100,000 row SQL filter limit."),
    ]:
        monkeypatch.setattr(mcp_sql, key, limit)
        with pytest.raises(HTTPException) as exc:
            _project(41, _QUERY, 100, 0)
        assert (exc.value.status_code, exc.value.detail) == (413, message)


def test_process_protocol(monkeypatch: pytest.MonkeyPatch) -> None:
    process = Mock(returncode=0, communicate=AsyncMock(return_value=(b"[1]", None)))
    spawn = AsyncMock(return_value=process)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    assert asyncio.run(_execute(b"payload")) == b"[1]"
    spawn.assert_awaited_once_with(
        sys.executable,
        "-I",
        str(_SCRIPT),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env={},
    )
    process.communicate.assert_awaited_once_with(b"payload")
    process.kill.assert_not_called()
    process.returncode = 1
    with pytest.raises(HTTPException) as exc:
        asyncio.run(_execute(b"payload"))
    assert (exc.value.status_code, exc.value.detail) == (
        422,
        "SQL filter exceeded execution limits.",
    )


def test_default_window_and_error_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    pool = Mock()
    project = Mock(return_value=b"projected")
    execute = AsyncMock(return_value=json.dumps(list(range(101))).encode())
    monkeypatch.setattr(mcp_sql, "_WORKERS", pool)
    monkeypatch.setattr(mcp_sql, "_project", project)
    monkeypatch.setattr(mcp_sql, "_execute", execute)
    assert asyncio.run(mcp_sql.filter_transactions_sql(_USER, _QUERY)) == {
        "total": 101,
        "ids": list(range(100)),
    }
    project.assert_called_once_with(41, _QUERY, 100, 0)
    execute.assert_awaited_once_with(b"projected")
    pool.acquire.assert_called_once_with(blocking=False)
    pool.release.assert_called_once()
    execute.return_value = b'"invalid query"'
    for available, status, message in [
        (True, 422, "invalid query"),
        (False, 429, "SQL filters are busy. Retry shortly."),
    ]:
        pool.acquire.return_value = available
        with pytest.raises(HTTPException) as exc:
            asyncio.run(mcp_sql.filter_transactions_sql(_USER, _QUERY))
        assert (exc.value.status_code, exc.value.detail) == (status, message)
    assert pool.release.call_count == 2
    pool.acquire.return_value = True
    execute.side_effect = TimeoutError
    with pytest.raises(HTTPException) as exc:
        asyncio.run(mcp_sql.filter_transactions_sql(_USER, _QUERY))
    assert (exc.value.status_code, exc.value.detail) == (
        422,
        "SQL filter exceeded execution limits.",
    )


def test_non_mapping_request_content_does_not_expose_a_body() -> None:
    assert not _add_body({"content": []}, {}, [])
