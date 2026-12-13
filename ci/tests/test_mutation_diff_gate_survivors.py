# Copyright (c) 2026
"""
Pin mutation-diff gate behavior that summary substring checks leave unpinned.

The existing suite checks the verdict exit code and a handful of substrings, which
lets HTML-template strings inside the ``<details>`` blocks, the score comparison
boundary, the omitted-annotations notice, and the diff line-tracking arithmetic survive
mutation. These tests assert the rendered artifacts and observable effects exactly.
"""

import contextlib
from pathlib import Path

import pytest
from dulwich import porcelain
from dulwich.repo import Repo

from monori.ci.lib import mutation_diff_gate as module

OMITTED_NOTICE = "::notice::Additional mutation findings are available in the Job Summary."


def _expected_summary(stats: module.MutationStats, threshold: float) -> str:
    """Render the step-summary the same way the gate does, for exact comparison."""
    score = 100 * stats.killed / stats.considered
    passed = score >= threshold and stats.new_survivors == 0
    gate_status = "✅ PASS" if passed else "❌ FAIL"
    summary = [
        "## Python mutation diff",
        "",
        "| Metric | Value |",
        "| --- | ---: |",
        f"| Status | {gate_status} |",
        f"| Killed | {stats.killed} |",
        f"| Survived | {stats.survived} |",
        f"| No coverage | {len(stats.no_coverage_keys)} |",
        f"| New survivors | {stats.new_survivors} |",
        f"| Considered | {stats.considered} |",
        f"| Score | {score:.2f}% |",
        f"| Threshold | {threshold:.0f}% |",
    ]
    if stats.survivor_keys:
        summary.extend(["", "<details>", "<summary>Surviving mutants</summary>", ""])
        summary.extend(f"- `{key}`" for key in stats.survivor_keys)
        summary.extend(["", "</details>"])
    if stats.no_coverage_keys:
        summary.extend(["", "<details>", "<summary>Mutants without coverage</summary>", ""])
        summary.extend(f"- `{key}`" for key in stats.no_coverage_keys)
        summary.extend(["", "</details>"])
    return "\n".join(summary) + "\n"


def _request(threshold: float = 80) -> module.GateRequest:
    return module.GateRequest(
        mutants_dir=Path(),
        baseline_dir=Path(),
        root=Path(),
        base="main",
        threshold=threshold,
        skip_new_survivors=False,
    )


def test_verdict_renders_survivor_and_coverage_detail_blocks_exactly(
    tmp_path: Path,
) -> None:
    summary = tmp_path / "summary.md"
    stats = module.MutationStats(
        killed=3,
        survived=2,
        new_survivors=2,
        survivor_keys=["a", "b"],
        no_coverage_keys=["c", "d"],
    )

    assert module.report_verdict(_request(), stats, summary) == 1
    assert summary.read_text() == _expected_summary(stats, 80)


def test_verdict_score_equal_to_threshold_passes_but_above_threshold_fails(
    tmp_path: Path,
) -> None:
    at_threshold = tmp_path / "at.md"
    above = tmp_path / "above.md"
    boundary = module.MutationStats(killed=8, survived=2)

    assert module.report_verdict(_request(threshold=80), boundary, at_threshold) == 0
    assert module.report_verdict(_request(threshold=80.01), boundary, above) == 1
    assert "✅ PASS" in at_threshold.read_text()
    assert "❌ FAIL" in above.read_text()


def test_verdict_publishes_omitted_notice_when_findings_exceed_limit(
    capsys: pytest.CaptureFixture[str],
) -> None:
    stats = module.MutationStats(
        killed=1,
        survived=12,
        new_survivors=12,
        source_findings=[("server/a.py", line + 1, f"finding {line}") for line in range(12)],
    )

    assert module.report_verdict(_request(threshold=80), stats, None) == 1
    stderr = capsys.readouterr().err
    assert OMITTED_NOTICE in stderr
    assert "Additional mutation findings" in stderr


def test_append_step_summary_strips_trailing_not_leading_whitespace(
    tmp_path: Path,
) -> None:
    summary = tmp_path / "summary.md"

    module.append_step_summary(summary, "  keep-leading  \n\n\n")

    assert summary.read_text() == "  keep-leading\n"


def test_append_empty_summary_logs_and_capitalizes_the_message(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    summary = tmp_path / "empty.md"

    with caplog.at_level("INFO", logger="monori.ci.lib.mutation_diff_gate"):
        assert module.append_empty_summary("no changed Python functions", summary) == 0

    assert caplog.messages == ["mutation-diff: no changed Python functions — pass"]
    assert summary.read_text() == (
        "## Python mutation diff\n\nNo changed python functions — **pass**.\n"
    )


MULTI_HUNK_DIFF = (
    "diff --git a/server/app/example.py b/server/app/example.py\n"
    "--- a/server/app/example.py\n"
    "+++ b/server/app/example.py\n"
    "@@ -1,2 +1,3 @@\n"
    " context\n"
    "+added\n"
    "-removed\n"
    "@@ -20 +21 @@\n"
    "-old\n"
    "+new\n"
    "+tail\n"
)


def test_parse_changed_lines_tracks_increment_across_hunks() -> None:
    assert module.parse_changed_lines(MULTI_HUNK_DIFF) == {"server/app/example.py": {2, 20, 21, 22}}


def test_changed_functions_skips_missing_files_and_non_python(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("def gone():\n    return 1\n")

    result = module.changed_functions(
        tmp_path,
        {"missing.py": {1}, "notes.txt": {1}},
    )

    assert result == {}


def test_changed_functions_detects_changes_inside_nested_method_body(tmp_path: Path) -> None:
    source = tmp_path / "server/app/example.py"
    source.parent.mkdir(parents=True)
    source.write_text(
        "class Account:\n"
        "    def save(self):\n"
        "        if self.ok:\n"
        "            return True\n"
        "        return False\n"
    )

    result = module.changed_functions(tmp_path, {"server/app/example.py": {5}})

    assert result == {"server/app/example.py": {("save", "Account")}}


def test_mutant_function_splits_first_marker_and_returns_last_segment() -> None:
    assert module.mutant_function("a.b.c.value") == ("value", None)
    assert module.mutant_function("a.b.c.value__mutmut_1") == ("value", None)
    assert module.mutant_function("x.yǁAccǁx_save__mutmut_1__mutmut_2") == ("save", "Acc")


def _init_repository(tmp_path: Path) -> str:
    repository = Repo.init(tmp_path)
    paths = {
        "server/app/svc.py": "def svc():\n    return 1\n",
        "ci/lib/dep.py": "def dep():\n    return 1\n",
        "common/pkg.py": "def pkg():\n    return 1\n",
        "ci/quality_graph/chk.py": "def chk():\n    return 1\n",
        "docs/readme.py": "value = 1\n",
    }
    for relative, text in paths.items():
        file_path = tmp_path / relative
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(text)
        porcelain.add(repository, paths=[relative])
    base = porcelain.commit(
        repository,
        message=b"base",
        author=b"Test <test@example.com>",
        committer=b"Test <test@example.com>",
    )
    for relative in paths:
        (tmp_path / relative).write_text("# inserted\n" + (tmp_path / relative).read_text())
        porcelain.add(repository, paths=[relative])
    porcelain.commit(
        repository,
        message=b"head",
        author=b"Test <test@example.com>",
        committer=b"Test <test@example.com>",
    )
    repository.close()
    return base.decode()


def test_changed_lines_keeps_only_gate_scoped_source_prefixes(tmp_path: Path) -> None:
    base = _init_repository(tmp_path)
    with contextlib.chdir(tmp_path):
        lines = module.changed_lines(base)

    assert set(lines) == {
        "server/app/svc.py",
        "ci/lib/dep.py",
        "common/pkg.py",
        "ci/quality_graph/chk.py",
    }


def test_gate_python_reports_no_changed_functions_when_diff_lacks_scoped_source(
    tmp_path: Path,
) -> None:
    repository = Repo.init(tmp_path)
    docs = tmp_path / "docs/readme.py"
    docs.parent.mkdir(parents=True)
    docs.write_text("value = 1\n")
    porcelain.add(repository, paths=["docs/readme.py"])
    base = porcelain.commit(
        repository,
        message=b"base",
        author=b"Test <test@example.com>",
        committer=b"Test <test@example.com>",
    )
    docs.write_text("value = 2\n")
    porcelain.add(repository, paths=["docs/readme.py"])
    porcelain.commit(
        repository,
        message=b"head",
        author=b"Test <test@example.com>",
        committer=b"Test <test@example.com>",
    )
    repository.close()
    summary = tmp_path / "summary.md"
    request = module.GateRequest(
        mutants_dir=tmp_path / "mutants",
        baseline_dir=tmp_path / "baseline",
        root=tmp_path,
        base=base.decode(),
        threshold=90,
        skip_new_survivors=False,
    )
    (tmp_path / "mutants").mkdir()

    with contextlib.chdir(tmp_path):
        result = module.gate_python(request, summary)

    assert result == 0
    assert summary.read_text() == (
        "## Python mutation diff\n\nNo changed python functions — **pass**.\n"
    )


def test_gate_python_reports_no_tested_mutants_with_exact_summary_message(
    tmp_path: Path,
) -> None:
    repository = Repo.init(tmp_path)
    source = tmp_path / "server/app/svc.py"
    source.parent.mkdir(parents=True)
    source.write_text("def svc():\n    return 1\n")
    porcelain.add(repository, paths=["server/app/svc.py"])
    base = porcelain.commit(
        repository,
        message=b"base",
        author=b"Test <test@example.com>",
        committer=b"Test <test@example.com>",
    )
    source.write_text("def svc():\n    return 2\n")
    porcelain.add(repository, paths=["server/app/svc.py"])
    porcelain.commit(
        repository,
        message=b"head",
        author=b"Test <test@example.com>",
        committer=b"Test <test@example.com>",
    )
    repository.close()
    summary = tmp_path / "summary.md"
    request = module.GateRequest(
        mutants_dir=tmp_path / "mutants",
        baseline_dir=tmp_path / "baseline",
        root=tmp_path,
        base=base.decode(),
        threshold=90,
        skip_new_survivors=False,
    )
    meta = tmp_path / "mutants/monori/server/app/svc.py.meta"
    meta.parent.mkdir(parents=True)
    meta.write_text('{"exit_code_by_key": {"mod.svc__mutmut_1": 5}}')

    with contextlib.chdir(tmp_path):
        result = module.gate_python(request, summary)

    assert result == 0
    assert summary.read_text() == (
        "## Python mutation diff\n\nChanged functions have no tested mutants — **pass**.\n"
    )
