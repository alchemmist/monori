# Copyright (c) 2026
import json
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
    assert compare(old, old) == (0, "Cyclomatic regressions: 0; debt: 2 -> 2")
    parent["metrics"] = {"cyclomatic": {"sum": 29}}
    new = dict(adapter["scores"](tree, ("b.ts",)))
    assert compare(old, new) == (1, "Cyclomatic regressions: 1; debt: 2 -> 3")
    assert "file=b.ts,line=1::outer complexity: 10 -> 11" in capsys.readouterr().out
    assert compare(new, old) == (0, "Cyclomatic regressions: 0; debt: 3 -> 2")


def test_workflow_annotations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    summary = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    path = "web/src/é [id],x:%.tsx"
    assert adapter["relative"](tmp_path, "./" + path) == path
    assert adapter["relative"](tmp_path, str(tmp_path / path)) == path
    adapter["annotate"](path, 3, "<test>\n::error::")
    assert (
        capsys.readouterr().out
        == "::error file=web/src/é [id]%2Cx%3A%25.tsx,line=3::<test>%0A::error::\n"
    )
    assert "&lt;test&gt;" in summary.read_text()


def test_copy_is_new_and_existing_function_is_not(capsys: pytest.CaptureFixture[str]) -> None:
    old = {("original.ts", ("fn", 1)): (11, 4)}
    new = {**old, ("copy.ts", ("fn", 1)): (11, 4)}
    assert adapter["complexity"](old, new) == (1, "Cyclomatic regressions: 1; debt: 1 -> 2")
    assert capsys.readouterr().out == "::error file=copy.ts,line=4::fn complexity: 0 -> 11\n"


def test_invalid_report_is_not_a_clean_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "metrics"

    def invalid_report(_args: list[str], *, cwd: Path, check: bool) -> None:
        assert cwd == tmp_path
        assert check
        (out / "broken.json").write_text("{")

    monkeypatch.setattr("subprocess.run", invalid_report)
    with pytest.raises(ValueError, match=r"Invalid metrics report: .*broken\.json"):
        adapter["metrics"](tmp_path, out, {})


def test_ratchet_is_per_function_not_total_debt() -> None:
    old = {("a.ts",): (20, 1), ("b.ts",): (11, 2)}
    new = {("a.ts",): (10, 1), ("b.ts",): (12, 2)}
    assert adapter["publish"](*adapter["complexity"](old, new)) == 1
    assert adapter["publish"](*adapter["complexity"](old, old)) == 0
    assert adapter["publish"](*adapter["complexity"]({}, {("a.ts",): (10, 1)})) == 0


def test_clone_exit_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def run(_args: list[str], *, cwd: Path, check: bool) -> None:
        assert cwd == tmp_path
        assert check

    monkeypatch.setattr("subprocess.run", run)
    report = tmp_path / "jscpd-report.json"
    report.write_text('{"duplicates":[]}')
    scan = adapter["duplicates"]
    assert adapter["publish"](*scan("base", tmp_path, tmp_path)) == 0
    report.write_text(
        '{"duplicates":[{"firstFile":{"name":"a.ts","start":1},"secondFile":{"name":"b.ts","start":4}}]}'
    )
    assert adapter["publish"](*scan("base", tmp_path, tmp_path)) == 1


@pytest.mark.parametrize("tool", ["jscpd", "rust-code-analysis"])
def test_graph_blocks_on_tool_failure(tool: str) -> None:
    manifest = json.loads(Path(".quality-graph/manifest.json").read_text())
    operation = manifest["operations"][tool]
    assert operation["policy"]["blocking"] is True
    assert operation["result"]["adapter"] == "exit-code"
