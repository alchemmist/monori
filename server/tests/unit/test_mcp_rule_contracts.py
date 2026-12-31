# Copyright (c) 2026
"""
Check MCP contracts independently of cached discovery and HTTP serialization.
"""

import asyncio
import importlib
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, Mock, call

import jsonschema
import pytest
from fastapi import HTTPException
from mcp import types

from monori.server.app import mcp_server
from monori.server.app.db_records import RowTypeError
from monori.server.app.mcp_server import _expand, _read_only, _tool_path
from monori.server.app.routers import rules
from monori.server.app.routers.rules import (
    Confirmation,
    Prediction,
    Preview,
    PreviewTransaction,
    _selected_updates,
)
from monori.server.app.rules import MAX_DEPTH

if TYPE_CHECKING:
    from monori.common.json_values import JsonObject


def test_recursive_schema_keeps_sibling_branches_independent() -> None:
    ref: JsonObject = {"$ref": "#/components/schemas/Node"}
    definitions: JsonObject = {"Node": {"children": [ref], "required": ["field"]}}
    expected: JsonObject = {"not": {}}
    for _ in range(MAX_DEPTH):
        expected = {"children": [expected], "required": ["field"]}
    assert _expand([ref, ref], definitions) == [expected, expected]


def test_refresh_policy_only_accepts_explicit_read_only_metadata() -> None:
    assert _read_only("get", {})
    assert _read_only("post", {"x-mcp-read-only": True})
    assert not _read_only("post", {})
    assert not _read_only("post", {"x-mcp-read-only": False})
    assert not _read_only("post", {"x-mcp-read-only": "true"})


def test_undo_rejects_path_segments_before_dispatch() -> None:
    # Register the financial routes before the first cached catalogue lookup.
    importlib.import_module("monori.server.app.main")
    with pytest.raises(jsonschema.ValidationError, match="is not of type 'integer'"):
        _tool_path("undo_rules", {"event_id": "../other"})


def test_history_selection_is_exact_and_preserves_pending_order() -> None:
    token = "a" * 64
    tx = PreviewTransaction("Cafe", "2026-03-01", -1500, "RUB", 9, None)
    preview = Preview(
        rows=[
            Prediction(4, 12, ["coffee"], pending=True, comment="Lunch", tx=tx),
            Prediction(5, None, [], pending=False, comment="", tx=tx),
            Prediction(6, 13, ["bread"], pending=True, comment="", tx=tx),
        ],
        token=token,
    )
    assert _selected_updates(Confirmation(token), preview) == [(12, "Lunch", 4), (13, "", 6)]
    assert _selected_updates(Confirmation(token, []), preview) == []
    assert _selected_updates(Confirmation(token, [6]), preview) == [(13, "", 6)]
    for ids, code, detail in [
        ([4, 4], 422, "Duplicate transaction IDs."),
        ([4, 5], 409, "Selection includes unavailable transactions."),
        ([99], 409, "Selection includes unavailable transactions."),
    ]:
        with pytest.raises(HTTPException) as exc:
            _selected_updates(Confirmation(token, ids), preview)
        assert (exc.value.status_code, exc.value.detail) == (code, detail)


def test_receipt_requires_a_locked_selection_and_valid_event_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Confirm the pending rows under lock and only fingerprint the post-write ledger.
    """
    db = Mock()
    user = Mock(id=17)
    engine = Mock()
    tx = PreviewTransaction("Cafe", "2026-03-01", -1500, "RUB", 9, None)
    row = Prediction(4, 12, ["coffee"], pending=True, comment="Lunch", tx=tx)
    body = Confirmation("a" * 64, [4])
    sequence = Mock()
    sequence.predict.side_effect = [Preview([row], body.token), Preview([], "b" * 64)]
    sequence.load_engine.return_value = engine
    monkeypatch.setattr(rules, "conn", lambda: db)
    monkeypatch.setattr(rules, "begin_write", sequence.begin_write)
    monkeypatch.setattr(rules, "load_engine", sequence.load_engine)
    monkeypatch.setattr(rules, "predict", sequence.predict)
    db.execute.return_value.lastrowid = None
    with pytest.raises(RowTypeError, match="SQL column 'event_id' must be an int"):
        rules.apply_with_receipt(body, user)
    assert sequence.mock_calls == [
        call.begin_write(db),
        call.load_engine(db, 17),
        call.predict(db, 17, engine, scope="pending"),
        call.predict(db, 17, engine, scope="token"),
    ]
    uid, kind, timestamp, _ = db.execute.call_args.args[1]
    assert (uid, kind) == (17, "rules.applied")
    assert datetime.fromisoformat(timestamp).tzinfo == UTC
    db.commit.assert_not_called()
    db.close.assert_called_once_with()


def test_stale_confirmation_requires_a_new_preview(monkeypatch: pytest.MonkeyPatch) -> None:
    db = Mock()
    monkeypatch.setattr(rules, "conn", lambda: db)
    monkeypatch.setattr(rules, "begin_write", Mock())
    monkeypatch.setattr(rules, "load_engine", Mock())
    monkeypatch.setattr(rules, "predict", Mock(return_value=Preview([], "b" * 64)))
    with pytest.raises(HTTPException) as exc:
        rules.apply_with_receipt(Confirmation("a" * 64, [4]), Mock(id=17))
    assert (exc.value.status_code, exc.value.detail) == (
        409,
        "Ledger or rules changed. Preview again.",
    )
    db.executemany.assert_not_called()
    db.commit.assert_not_called()
    db.close.assert_called_once_with()


@pytest.mark.parametrize(("read_only", "success"), [(True, True), (False, False), (False, True)])
def test_publish_only_after_successful_writes(
    monkeypatch: pytest.MonkeyPatch, *, read_only: bool, success: bool
) -> None:
    op = Mock(method="post", read_only=read_only, query_keys=(), path="/rules")
    monkeypatch.setattr(mcp_server, "_tool_path", Mock(return_value=(op, {})))
    client = AsyncMock()
    client.__aenter__.return_value.request.return_value = Mock(is_success=success, text="{}")
    monkeypatch.setattr(mcp_server, "AsyncClient", Mock(return_value=client))
    monkeypatch.setattr(mcp_server, "principal", Mock(get=Mock(return_value=Mock(id=17))))
    publish = Mock()
    monkeypatch.setattr(mcp_server.live, "publish", publish)
    params = types.CallToolRequestParams(name="rules", arguments={})
    result = asyncio.run(mcp_server.call_tool(Mock(), params))
    assert result.is_error is not success
    if success and not read_only:
        publish.assert_called_once_with(17)
    else:
        publish.assert_not_called()
