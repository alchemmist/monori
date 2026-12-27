# Copyright (c) 2026
import runpy
from pathlib import Path
from typing import TypedDict

import pytest


class _Space(TypedDict):
    name: str
    kind: str
    start_line: int
    spaces: list["_Space"]
    metrics: dict[str, dict[str, int]]


adapter = runpy.run_path("scripts/maintainability.py")


def test_rename_baseline_and_nested_scores(capsys: pytest.CaptureFixture[str]) -> None:
    names = adapter["renamed_paths"](b"R100\0a.ts\0b.ts\0R099\0a b.ts\0c.ts\0")
    assert names == {"a.ts": "b.ts", "a b.ts": "c.ts"}
    assert adapter["renamed_paths"](b"") == {}
    with pytest.raises(ValueError, match="zip"):
        adapter["renamed_paths"](b"R100\0old.ts\0")

    def function(name: str, total: int) -> _Space:
        return {
            "name": name,
            "kind": "function",
            "start_line": 1,
            "spaces": [],
            "metrics": {"cyclomatic": {"sum": total}},
        }

    middle = function("inner", 18)
    middle["spaces"] = [function("leaf", 6)]
    parent = function("outer", 28)
    parent["spaces"] = [middle]
    tree = {"spaces": [parent]}
    old = dict(adapter["scores"](tree, (names["a.ts"],)))
    assert list(old.values()) == [(10, 1), (12, 1), (6, 1)]
    compare = adapter["complexity"]
    assert compare(old, old) == "Cyclomatic regressions: 0; debt: 2 -> 2"
    parent["metrics"] = {"cyclomatic": {"sum": 29}}
    new = dict(adapter["scores"](tree, ("b.ts",)))
    assert compare(old, new) == "Cyclomatic regressions: 1; debt: 2 -> 3"
    assert "file=b.ts,line=1::outer complexity: 10 -> 11" in capsys.readouterr().out
    assert compare(new, old) == "Cyclomatic regressions: 0; debt: 3 -> 2"


def test_workflow_annotations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    summary = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    path = "web/src/é [id],x:%.tsx"
    assert adapter["relative"](tmp_path, "./" + path) == path
    assert adapter["relative"](tmp_path, str(tmp_path / path)) == path
    adapter["warn"](path, 3, "<test>\n::error::")
    assert (
        capsys.readouterr().out
        == "::warning file=web/src/é [id]%2Cx%3A%25.tsx,line=3::<test>%0A::error::\n"
    )
    assert "&lt;test&gt;" in summary.read_text()
