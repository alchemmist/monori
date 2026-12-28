# Copyright (c) 2026
"""The browser may request only reviewed, provisionable focused cases."""

import json
from pathlib import Path

from monori.server.fixtures.focused import CASES


def test_focused_registry() -> None:
    path = Path(__file__).parents[1] / "focused.json"
    pairs = json.loads(path.read_text(), object_pairs_hook=list)
    assert len(pairs) == len(dict(pairs)), "duplicate focused.json key"
    assert dict(pairs).keys() == CASES.keys(), "reconcile focused.json with focused.py"
    for key, reason in pairs:
        assert len(reason.split()) >= 5, f"{key}: explain the exceptional initial state"
