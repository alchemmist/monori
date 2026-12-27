# Copyright (c) 2026
"""
Check MCP contracts independently of cached discovery and HTTP serialization.
"""

import asyncio
from typing import TYPE_CHECKING

import pytest
from fastapi import HTTPException

from monori.server.app.mcp_server import _expand, _read_only, call_tool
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
    with pytest.raises(ValueError, match=r"^Invalid financial record ID$"):
        asyncio.run(call_tool("undo_rules", {"event_id": "../other"}))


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
