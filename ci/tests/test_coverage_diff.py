# Copyright (c) 2026
import json
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from monori.ci.lib.coverage_diff import (
    COVERAGE_REPORT_ADAPTER,
    CoverageReport,
    Finding,
    ReportInputs,
    StackReport,
    build_report,
    coverage_totals,
    diff_stats,
    function_name,
    group_findings,
    load_baseline,
    markdown_cell,
    normalize_lcov,
    python_function,
    render_summary,
    stack_touched,
    typescript_function,
    write_baseline,
    write_report,
)
from monori.ci.lib.coverage_diff import main as coverage_main
from monori.common import JsonValue

READ_ERROR = "unreadable"


def report(*, passed: bool = True) -> CoverageReport:
    backend = StackReport(
        name="backend",
        touched=True,
        total=90.0 if passed else 79.5,
        baseline=82.0,
        patch=100 if passed else 50,
        covered_lines=2 if passed else 1,
        changed_lines=2,
        findings=[]
        if passed
        else [Finding(path="server/app/example.py", function="calculate", start=4, end=4)],
    )
    frontend = StackReport(
        name="frontend",
        touched=False,
        total=91,
        patch=100,
        covered_lines=0,
        changed_lines=0,
        findings=[],
    )
    return CoverageReport(
        schema_version=1,
        coverage_ok=True,
        stacks=[backend, frontend],
    )


def test_reads_native_totals_and_writes_baseline(tmp_path: Path) -> None:
    frontend = tmp_path / "frontend.json"
    backend = tmp_path / "backend.json"
    output = tmp_path / "nested/deep/baseline.json"
    frontend.write_text(json.dumps({"total": {"lines": {"pct": 91.25}}}))
    backend.write_text(json.dumps({"totals": {"percent_covered": 82.5}}))

    assert coverage_totals(frontend, backend) == {"frontend": 91.25, "backend": 82.5}
    write_baseline(frontend, backend, output)

    assert output.read_text() == (
        '{\n  "schema_version": 1,\n  "stacks": {\n'
        '    "backend": 82.5,\n    "frontend": 91.25\n  }\n}\n'
    )
    write_baseline(frontend, backend, output)


@pytest.mark.parametrize(
    ("frontend_data", "backend_data", "message"),
    [
        ([], {"totals": {"percent_covered": 82.5}}, "Expected JSON object for frontend coverage"),
        ({}, {"totals": {"percent_covered": 82.5}}, "Expected JSON object for frontend total"),
        (
            {"total": {}},
            {"totals": {"percent_covered": 82.5}},
            "Expected JSON object for frontend lines",
        ),
        (
            {"total": {"lines": {}}},
            {"totals": {"percent_covered": 82.5}},
            "Expected JSON number for frontend line percent",
        ),
        (
            {"total": {"lines": {"pct": "bad"}}},
            {"totals": {"percent_covered": 82.5}},
            "Expected JSON number for frontend line percent",
        ),
        (
            {"total": {"lines": {"pct": 91.25}}},
            [],
            "Expected JSON object for backend coverage",
        ),
        (
            {"total": {"lines": {"pct": 91.25}}},
            {},
            "Expected JSON object for backend totals",
        ),
        (
            {"total": {"lines": {"pct": 91.25}}},
            {"totals": {}},
            "Expected JSON number for backend line percent",
        ),
        (
            {"total": {"lines": {"pct": 91.25}}},
            {"totals": {"percent_covered": "bad"}},
            "Expected JSON number for backend line percent",
        ),
    ],
)
def test_native_totals_reject_incomplete_inputs(
    tmp_path: Path, frontend_data: JsonValue, backend_data: JsonValue, message: str
) -> None:
    frontend = tmp_path / "frontend.json"
    backend = tmp_path / "backend.json"
    frontend.write_text(json.dumps(frontend_data))
    backend.write_text(json.dumps(backend_data))

    with pytest.raises(TypeError) as error:
        coverage_totals(frontend, backend)

    assert str(error.value) == message


@pytest.mark.parametrize(
    "contents",
    [
        "{",
        json.dumps({"schema_version": 2, "stacks": {"backend": 80, "frontend": 90}}),
        json.dumps({"schema_version": 1, "stacks": {"backend": 80}}),
        json.dumps({"schema_version": 1, "stacks": {"backend": 80, "frontend": "invalid"}}),
        json.dumps({"schema_version": 1, "stacks": {"backend": -1, "frontend": 90}}),
        json.dumps({"schema_version": 1, "stacks": {"backend": 101, "frontend": 90}}),
        json.dumps({"schema_version": 1, "stacks": {"backend": 80, "frontend": float("inf")}}),
        json.dumps({"schema_version": 1, "stacks": {"backend": 80, "frontend": float("nan")}}),
    ],
)
def test_baseline_validation_fails_closed(tmp_path: Path, contents: str | None) -> None:
    baseline = tmp_path / "baseline.json"
    if contents is not None:
        baseline.write_text(contents)

    with pytest.raises(ValueError, match="Coverage baseline"):
        load_baseline(baseline)


@pytest.mark.parametrize(
    ("contents", "message"),
    [
        ("{", "Coverage baseline is invalid"),
        (
            json.dumps({"schema_version": 2, "stacks": {"backend": 80, "frontend": 90}}),
            "Coverage baseline schema is unsupported",
        ),
        (
            json.dumps({"schema_version": 1, "stacks": {"backend": 80}}),
            "Coverage baseline must contain backend and frontend stacks",
        ),
        (
            json.dumps({"schema_version": 1, "stacks": {"backend": -1, "frontend": 90}}),
            "Coverage baseline values must be finite percentages",
        ),
    ],
)
def test_baseline_validation_reports_the_exact_failure(
    tmp_path: Path, contents: str, message: str
) -> None:
    baseline = tmp_path / "baseline.json"
    baseline.write_text(contents)

    with pytest.raises(ValueError, match=message) as error:
        load_baseline(baseline)

    assert str(error.value) == message


def test_loads_valid_baseline_as_floats(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.json"
    baseline.write_text(
        json.dumps({"schema_version": 1, "stacks": {"backend": 80, "frontend": 90.5}})
    )

    assert load_baseline(baseline) == {"backend": 80.0, "frontend": 90.5}


def test_missing_baseline_keeps_total_delta_neutral(tmp_path: Path) -> None:
    assert load_baseline(tmp_path / "missing.json") is None


def test_loads_baseline_at_inclusive_validation_boundaries(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.json"
    baseline.write_text(
        json.dumps({"schema_version": 1, "stacks": {"backend": 0, "frontend": 100}})
    )

    assert load_baseline(baseline) == {"backend": 0.0, "frontend": 100.0}


def test_normalizes_frontend_lcov_paths(tmp_path: Path) -> None:
    source = tmp_path / "lcov.info"
    output = tmp_path / "normalized.info"
    source.write_text("TN:\nSF:src/example.ts\nDA:1,1\nend_of_record\n")

    normalize_lcov(source, output)

    assert output.read_text() == "TN:\nSF:web/src/example.ts\nDA:1,1\nend_of_record\n"


def test_normalize_lcov_preserves_non_source_paths(tmp_path: Path) -> None:
    source = tmp_path / "lcov.info"
    output = tmp_path / "normalized.info"
    source.write_text("SF:web/src/example.ts\nSF:/absolute/example.ts\n")

    normalize_lcov(source, output)

    assert output.read_text() == "SF:web/src/example.ts\nSF:/absolute/example.ts\n"


def test_clean_removes_backend_coverage_xml() -> None:
    assert "server/coverage.xml" in Path("Makefile").read_text()


def test_coverage_diff_discards_stale_report_artifacts() -> None:
    makefile = Path("Makefile").read_text()

    assert "rm -rf coverage-report && mkdir -p coverage-report || exit 1" in makefile


def test_groups_uncovered_python_lines_by_function(tmp_path: Path) -> None:
    source = tmp_path / "example.py"
    source.write_text(
        "def calculate():\n    first = 1\n    second = 2\n    return first + second\n"
    )
    raw: dict[str, JsonValue] = {
        "src_stats": {
            str(source): {
                "violation_lines": [2, 3, 4],
            }
        }
    }

    assert group_findings(raw) == [Finding(path=str(source), function="calculate", start=2, end=4)]


def test_groups_sorted_disjoint_findings_and_ignores_non_integer_lines(tmp_path: Path) -> None:
    first = tmp_path / "a.py"
    second = tmp_path / "b.ts"
    first.write_text("value = 1\ndef later():\n    return 2\n")
    second.write_text("const run = () => {\n  return 1\n}\n")
    raw: dict[str, JsonValue] = {
        "src_stats": {
            str(second): {"violation_lines": [2]},
            str(first): {"violation_lines": [3, "bad", 1]},
        }
    }

    assert group_findings(raw) == [
        Finding(path=str(first), function="(module)", start=1, end=1),
        Finding(path=str(first), function="later", start=3, end=3),
        Finding(path=str(second), function="run", start=2, end=2),
    ]


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"src_stats": []}, "Expected JSON object for diff-cover src_stats"),
        (
            {"src_stats": {"file.py": []}},
            "Expected JSON object for diff-cover stats for file.py",
        ),
        (
            {"src_stats": {"file.py": {"violation_lines": {}}}},
            "Expected JSON array for file.py",
        ),
    ],
)
def test_group_findings_rejects_invalid_diff_cover_shapes(
    raw: dict[str, JsonValue], message: str
) -> None:
    with pytest.raises(TypeError) as error:
        group_findings(raw)

    assert str(error.value) == message


def test_function_resolution_handles_nested_and_invalid_sources(tmp_path: Path) -> None:
    nested = tmp_path / "nested.py"
    nested.write_text("def outer():\n    def inner():\n        return 1\n    return inner()\n")
    invalid = tmp_path / "invalid.py"
    invalid.write_text("def broken(\n")
    missing = tmp_path / "missing.py"

    assert python_function(nested, 3) == "inner"
    assert python_function(nested, 4) == "outer"
    assert python_function(nested, 1) == "outer"
    assert python_function(invalid, 1) == "(module)"
    assert python_function(missing, 1) == "(module)"
    assert function_name(str(nested), 3) == "inner"


@pytest.mark.parametrize(
    ("source", "line", "expected"),
    [
        ("function named() {\n  return 1\n}\n", 2, "named"),
        ("const arrow = () => {\n  return 1\n}\n", 2, "arrow"),
        ("let classic = function () {\n  return 1\n}\n", 2, "classic"),
        ("async method() {\n  return 1\n}\n", 2, "method"),
        ("if (ready) {\n  return 1\n}\n", 2, "(module)"),
    ],
)
def test_typescript_function_patterns(
    tmp_path: Path, source: str, line: int, expected: str
) -> None:
    path = tmp_path / "example.ts"
    path.write_text(source)

    assert typescript_function(path, line) == expected
    assert function_name(str(path), line) == expected


def test_failure_summary_explains_both_signals_and_names_function() -> None:
    body = render_summary(report(passed=False), workflow_passed=True)

    assert (
        body
        == """## ❌ Coverage

This check failed because:
- backend total coverage is below 90%
- new or changed executable lines are not covered

| Stack | Total | Delta | Patch |
| --- | ---: | ---: | ---: |
| backend | 79.50% | -2.50% | 1/2 (50.00%) |

Add tests that execute these changed lines:

| File | Function | Uncovered lines |
| --- | --- | ---: |
| `server/app/example.py` | `calculate` | 4 |
"""
    )


def test_failure_summary_reports_each_independent_failure() -> None:
    coverage_failure = report()
    coverage_failure.coverage_ok = False
    assert "existing absolute coverage floor failed" in render_summary(
        coverage_failure, workflow_passed=True
    )

    incomplete = report()
    incomplete.stacks[0].error = "missing diff"
    assert "coverage evidence was incomplete" in render_summary(incomplete, workflow_passed=True)

    workflow_failure = report()
    assert "coverage job" in render_summary(workflow_failure, workflow_passed=False)


UNCOVERED_REASON = "new or changed executable lines are not covered"


def test_patch_thresholds_are_independent_of_total_coverage() -> None:
    result = report()
    backend, frontend = result.stacks
    backend.patch = 80.0
    assert result.passed
    backend.patch = 79.99
    assert not result.passed
    backend.patch = 80.0
    frontend.touched = True
    frontend.patch = 99.99
    assert not result.passed
    frontend.patch = 100.0
    frontend.baseline = 92.0
    assert not result.passed
    frontend.baseline = None
    backend.baseline = None
    backend.total = 89.99
    assert not result.passed


def test_failure_summary_respects_backend_patch_threshold() -> None:
    threshold = report(passed=False)
    threshold.stacks[0].patch = 80.0
    threshold.stacks[0].findings = []
    assert UNCOVERED_REASON not in render_summary(threshold, workflow_passed=True)

    below = report(passed=False)
    below.stacks[0].patch = 79.99
    below.stacks[0].findings = []
    assert UNCOVERED_REASON in render_summary(below, workflow_passed=True)


def test_failure_summary_shows_baseline_unavailable_for_missing_delta() -> None:
    missing = report(passed=False)
    missing.stacks[0].baseline = None
    missing.stacks[0].findings = []

    rows = {
        line.split("|")[1].strip(): line
        for line in render_summary(missing, workflow_passed=True).splitlines()
        if line.startswith("| ")
    }
    delta_cells = [cell.strip() for cell in rows["backend"].split("|")]

    assert "baseline unavailable" in delta_cells


def test_failure_summary_escapes_untrusted_artifact_text() -> None:
    unsafe = report(passed=False)
    unsafe.stacks[0].findings = [
        Finding(path="bad|path\n## heading.py", function="`breakout`", start=4, end=4)
    ]

    body = render_summary(unsafe, workflow_passed=True)

    assert "bad\\|path ## heading.py" in body
    assert "&#x27;breakout&#x27;" in body
    assert markdown_cell("a|b\r\n`c`") == "a\\|b  &#x27;c&#x27;"


def test_clean_summary_collapses_to_one_line() -> None:
    assert render_summary(report(), workflow_passed=True) == ("✅ Coverage checks passed.\n")


def test_clean_summary_discloses_an_inactive_total_regression_gate() -> None:
    clean = report()
    clean.stacks[0].baseline = None
    assert clean.passed
    clean.stacks[1].touched = True

    summary = render_summary(clean, workflow_passed=True)

    assert summary == (
        "✅ Coverage checks passed.\n\n"
        "⚠️ Frontend total-coverage regression gate inactive: "
        "the base coverage baseline was unavailable.\n"
    )


def test_cli_baseline_and_normalize_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frontend = tmp_path / "frontend.json"
    backend = tmp_path / "backend.json"
    baseline = tmp_path / "baseline.json"
    frontend.write_text(json.dumps({"total": {"lines": {"pct": 91}}}))
    backend.write_text(json.dumps({"totals": {"percent_covered": 82}}))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "coverage-diff",
            "baseline",
            "--frontend",
            str(frontend),
            "--backend",
            str(backend),
            "--output",
            str(baseline),
        ],
    )
    assert coverage_main() == 0
    assert load_baseline(baseline) == {"backend": 82.0, "frontend": 91.0}

    source = tmp_path / "lcov.info"
    normalized = tmp_path / "normalized.info"
    source.write_text("SF:src/example.ts\n")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "coverage-diff",
            "normalize-lcov",
            "--input",
            str(source),
            "--output",
            str(normalized),
        ],
    )
    assert coverage_main() == 0
    assert normalized.read_text() == "SF:web/src/example.ts\n"


def test_cli_report_returns_report_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    output = tmp_path / "report.json"
    monkeypatch.setattr("monori.ci.lib.coverage_diff.build_report", lambda _inputs: report())
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "coverage-diff",
            "report",
            "--frontend",
            "frontend.json",
            "--backend",
            "backend.json",
            "--frontend-diff",
            "frontend-diff.json",
            "--backend-diff",
            "backend-diff.json",
            "--baseline",
            "baseline.json",
            "--base",
            "origin/main",
            "--coverage-exit",
            "0",
            "--output",
            str(output),
        ],
    )
    assert coverage_main() == 0
    assert COVERAGE_REPORT_ADAPTER.validate_json(output.read_bytes()).passed


def test_diff_stats_fails_closed_for_missing_and_invalid_reports(tmp_path: Path) -> None:
    assert diff_stats(tmp_path / "missing.json") == (
        0,
        0,
        0,
        [],
        "Diff coverage report was not produced",
    )
    invalid = tmp_path / "invalid.json"
    invalid.write_text("{")
    assert diff_stats(invalid)[4] is not None


def test_build_and_write_report_use_touched_stack_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frontend = tmp_path / "frontend.json"
    backend = tmp_path / "backend.json"
    baseline = tmp_path / "baseline.json"
    frontend_diff = tmp_path / "frontend-diff.json"
    backend_diff = tmp_path / "backend-diff.json"
    output = tmp_path / "nested/report.json"
    frontend.write_text(json.dumps({"total": {"lines": {"pct": 91}}}))
    backend.write_text(json.dumps({"totals": {"percent_covered": 82}}))
    baseline.write_text(
        json.dumps({"schema_version": 1, "stacks": {"backend": 82, "frontend": 91}})
    )
    monkeypatch.setattr(
        "monori.ci.lib.coverage_diff.changed_paths", lambda _base: {"server/app/example.py"}
    )
    monkeypatch.setattr(
        "monori.ci.lib.coverage_diff.diff_stats", lambda _path: (100, 1, 1, [], None)
    )
    built = build_report(
        ReportInputs(
            frontend,
            backend,
            frontend_diff,
            backend_diff,
            baseline,
            "origin/main",
            0,
        )
    )
    assert [stack.touched for stack in built.stacks] == [True, False]
    write_report(built, output)
    assert COVERAGE_REPORT_ADAPTER.validate_json(output.read_bytes()) == built


def test_diff_stats_reads_actual_report_and_groups_ranges(tmp_path: Path) -> None:
    source = tmp_path / "example.py"
    source.write_text("def first():\n    return 1\ndef second():\n    return 2\n")
    diff = tmp_path / "diff.json"
    diff.write_text(
        json.dumps(
            {
                "total_num_lines": 10,
                "total_num_violations": 3,
                "total_percent_covered": 70,
                "src_stats": {str(source): {"violation_lines": [4, 2, 3]}},
            }
        )
    )

    assert diff_stats(diff) == (
        70.0,
        7,
        10,
        [
            Finding(path=str(source), function="first", start=2, end=2),
            Finding(path=str(source), function="second", start=3, end=4),
        ],
        None,
    )


def test_build_report_preserves_touched_evidence_and_ignores_untouched_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frontend = tmp_path / "frontend.json"
    backend = tmp_path / "backend.json"
    frontend.write_text(json.dumps({"total": {"lines": {"pct": 90}}}))
    backend.write_text(json.dumps({"totals": {"percent_covered": 80}}))
    backend_diff = tmp_path / "backend-diff.json"
    backend_diff.write_text(
        json.dumps(
            {
                "total_num_lines": 4,
                "total_num_violations": 1,
                "total_percent_covered": 75,
                "src_stats": {"server/app/missing.py": {"violation_lines": [2]}},
            }
        )
    )
    monkeypatch.setattr(
        "monori.ci.lib.coverage_diff.changed_paths", lambda _base: {"common/example.py"}
    )
    built = build_report(
        ReportInputs(
            frontend, backend, tmp_path / "missing", backend_diff, tmp_path / "base", "x", 0
        )
    )
    back, front = built.stacks
    assert (back.touched, back.patch, back.covered_lines, back.changed_lines, back.error) == (
        True,
        75,
        3,
        4,
        None,
    )
    assert back.findings == [
        Finding(path="server/app/missing.py", function="(module)", start=2, end=2)
    ]
    assert (
        front.touched,
        front.patch,
        front.covered_lines,
        front.changed_lines,
        front.findings,
        front.error,
    ) == (False, 100, 0, 0, [], None)
    assert not built.passed


def test_failure_summary_formats_ranges_and_escapes_html() -> None:
    failed = report(passed=False)
    failed.stacks[0].findings = [Finding(path="<script>|file.py", function="a&b", start=4, end=6)]
    assert "| `&lt;script&gt;\\|file.py` | `a&amp;b` | 4-6 |" in render_summary(
        failed, workflow_passed=True
    )


def test_cli_report_returns_failure_and_writes_artifact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "failed.json"
    monkeypatch.setattr(
        "monori.ci.lib.coverage_diff.build_report", lambda _inputs: report(passed=False)
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "coverage-diff",
            "report",
            "--frontend",
            "f",
            "--backend",
            "b",
            "--frontend-diff",
            "fd",
            "--backend-diff",
            "bd",
            "--baseline",
            "base",
            "--base",
            "main",
            "--coverage-exit",
            "1",
            "--output",
            str(output),
        ],
    )
    assert coverage_main() == 1
    assert not COVERAGE_REPORT_ADAPTER.validate_json(output.read_bytes()).passed


def test_stack_touched_requires_source_directory_boundary() -> None:
    assert stack_touched(("server/app", "common"), {"common/example.py"})
    assert stack_touched(("server/app", "common"), {"server/app/example.py"})
    assert not stack_touched(
        ("server/app", "common"), {"server/application/example.py", "commonality/x.py"}
    )


@pytest.mark.parametrize(
    ("total", "coverage_ok", "expected"),
    [(89.99, True, False), (90.0, True, True), (90.0, False, False)],
)
def test_touched_stack_regression_and_coverage_job_independently_fail(
    total: float, *, coverage_ok: bool, expected: bool
) -> None:
    artifact = report()
    artifact.stacks[0].baseline = 99.01
    artifact.stacks[0].total = total
    artifact.coverage_ok = coverage_ok
    assert artifact.passed is expected


def test_untouched_stack_errors_do_not_fail_coverage() -> None:
    artifact = report()
    artifact.stacks[1].total = 0
    artifact.stacks[1].baseline = 100
    artifact.stacks[1].error = "missing"
    assert artifact.passed


def build_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, backend_error: bool
) -> ReportInputs:
    """
    Build touched-backend / untouched-frontend inputs that keep frontend evidence live.

    Only ``server/`` paths count as changed, so the backend is touched while the
    frontend stays untouched yet still points at a non-empty diff-cover report; this
    makes the untouched-stack evidence clearing observable.
    """
    frontend = tmp_path / "frontend.json"
    backend = tmp_path / "backend.json"
    baseline = tmp_path / "baseline.json"
    frontend_diff = tmp_path / "frontend-diff.json"
    backend_diff = tmp_path / "backend-diff.json"
    frontend.write_text(json.dumps({"total": {"lines": {"pct": 90.0}}}))
    backend.write_text(json.dumps({"totals": {"percent_covered": 80.0}}))
    baseline.write_text(
        json.dumps({"schema_version": 1, "stacks": {"backend": 70.0, "frontend": 85.0}})
    )
    frontend_diff.write_text(
        json.dumps(
            {
                "total_num_lines": 8,
                "total_num_violations": 4,
                "total_percent_covered": 50.0,
                "src_stats": {"web/src/widget.ts": {"violation_lines": [3]}},
            }
        )
    )
    if backend_error:
        backend_diff.write_text(json.dumps({"total_num_lines": 10, "total_percent_covered": 70.0}))
    else:
        backend_diff.write_text(
            json.dumps(
                {
                    "total_num_lines": 4,
                    "total_num_violations": 2,
                    "total_percent_covered": 50.0,
                    "src_stats": {"server/app/example.py": {"violation_lines": [2]}},
                }
            )
        )
    monkeypatch.setattr(
        "monori.ci.lib.coverage_diff.changed_paths", lambda _base: {"server/app/x.py"}
    )
    return ReportInputs(
        frontend,
        backend,
        frontend_diff,
        backend_diff,
        baseline,
        "origin/main",
        0,
    )


def test_build_report_records_trusted_baseline_per_stack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    built = build_report(build_inputs(tmp_path, monkeypatch, backend_error=False))
    back, front = built.stacks

    assert (back.baseline, front.baseline) == (70.0, 85.0)


def test_build_report_marks_backend_touched_when_only_server_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inputs = build_inputs(tmp_path, monkeypatch, backend_error=False)
    built = build_report(inputs)
    back, front = built.stacks

    assert (back.touched, front.touched) == (True, False)
    assert back.patch == 50
    assert back.covered_lines == 2
    assert back.changed_lines == 4
    assert back.findings == [
        Finding(path="server/app/example.py", function="(module)", start=2, end=2)
    ]
    assert (front.patch, front.covered_lines, front.changed_lines) == (100, 0, 0)
    assert front.findings == []
    assert front.error is None


def test_build_report_clears_evidence_for_untouched_stack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inputs = build_inputs(tmp_path, monkeypatch, backend_error=True)
    built = build_report(inputs)
    back, front = built.stacks

    assert back.error is not None
    assert front.error is None


def test_build_report_links_coverage_job_exit_to_coverage_ok(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    passing = build_report(build_inputs(tmp_path, monkeypatch, backend_error=False))
    assert passing.coverage_ok is True

    failing_inputs = build_inputs(tmp_path, monkeypatch, backend_error=False)
    failing = build_report(
        ReportInputs(
            failing_inputs.frontend,
            failing_inputs.backend,
            failing_inputs.frontend_diff,
            failing_inputs.backend_diff,
            failing_inputs.baseline_path,
            failing_inputs.base,
            1,
        )
    )
    assert failing.coverage_ok is False
    assert failing.passed is False


def test_diff_stats_reports_bounded_zero_tuple_for_infrastructure_errors(
    tmp_path: Path,
) -> None:
    missing = diff_stats(tmp_path / "absent.json")
    assert missing[:4] == (0, 0, 0, [])
    assert missing[4] == "Diff coverage report was not produced"

    non_object = tmp_path / "array.json"
    non_object.write_text("[1, 2]")
    non_object_stats = diff_stats(non_object)
    assert non_object_stats[:4] == (0, 0, 0, [])
    assert non_object_stats[4] == (
        f"Invalid diff coverage report: Expected JSON object for {non_object}"
    )

    incomplete = tmp_path / "incomplete.json"
    incomplete.write_text(json.dumps({"total_percent_covered": 50.0}))
    incomplete_stats = diff_stats(incomplete)
    assert incomplete_stats[:4] == (0, 0, 0, [])
    assert incomplete_stats[4] == (
        "Invalid diff coverage report: Expected JSON integer for changed coverage lines"
    )


def test_diff_stats_names_the_invalid_field_for_each_required_value(tmp_path: Path) -> None:
    cases = {
        "total_num_violations": "Expected JSON integer for uncovered changed lines",
    }
    changed_only = tmp_path / "changed-only.json"
    changed_only.write_text(json.dumps({"total_num_lines": 5, "total_percent_covered": 50.0}))
    assert diff_stats(changed_only)[4] == (
        f"Invalid diff coverage report: {cases['total_num_violations']}"
    )

    patch_only = tmp_path / "patch-only.json"
    patch_only.write_text(json.dumps({"total_num_lines": 5, "total_num_violations": 1}))
    assert diff_stats(patch_only)[4] == (
        "Invalid diff coverage report: Expected JSON number for patch coverage"
    )


def test_load_baseline_fails_closed_on_malformed_documents(tmp_path: Path) -> None:
    non_object_root = tmp_path / "root.json"
    non_object_root.write_text("[1, 2, 3]")
    with pytest.raises(ValueError, match="Coverage baseline is invalid") as error:
        load_baseline(non_object_root)
    assert str(error.value) == "Coverage baseline is invalid"

    stack_list = tmp_path / "stacks.json"
    stack_list.write_text(json.dumps({"schema_version": 1, "stacks": ["backend", "frontend"]}))
    with pytest.raises(ValueError, match="Coverage baseline is invalid") as error:
        load_baseline(stack_list)
    assert str(error.value) == "Coverage baseline is invalid"

    non_numeric = tmp_path / "non-numeric.json"
    non_numeric.write_text(
        json.dumps({"schema_version": 1, "stacks": {"backend": "high", "frontend": 85.0}})
    )
    with pytest.raises(ValueError, match="Coverage baseline is invalid") as error:
        load_baseline(non_numeric)
    assert str(error.value) == "Coverage baseline is invalid"


def test_normalize_lcov_creates_missing_parent_directories(tmp_path: Path) -> None:
    source = tmp_path / "lcov.info"
    source.write_text("SF:src/example.ts\n")
    output = tmp_path / "nested/deep/normalized.info"

    normalize_lcov(source, output)

    assert output.read_text() == "SF:web/src/example.ts\n"


def test_write_report_creates_missing_parent_directories(tmp_path: Path) -> None:
    output = tmp_path / "nested/deep/report.json"

    write_report(report(), output)

    assert COVERAGE_REPORT_ADAPTER.validate_json(output.read_bytes()) == report()


def test_function_name_routes_python_sources_to_python_resolver(tmp_path: Path) -> None:
    source = tmp_path / "example.py"
    source.write_text("def outer():\n    return 1\n")

    assert function_name(str(source), 2) == "outer"
    assert function_name(str(source), 2) != "(module)"


@pytest.mark.parametrize("marker", ["XX(module)XX", "(MODULE)"])
def test_typescript_function_reports_lowercase_module_placeholder_when_unreadable(
    tmp_path: Path, marker: str
) -> None:
    unreadable = tmp_path / "widget.ts"
    unreadable.mkdir()

    resolved = typescript_function(unreadable, 1)

    assert resolved == "(module)"
    assert resolved != marker


def test_function_name_reports_lowercase_module_placeholder_when_unreadable(
    tmp_path: Path,
) -> None:
    unreadable = tmp_path / "broken.ts"
    unreadable.mkdir()

    assert function_name(str(unreadable), 1) == "(module)"


def test_coverage_artifact_requires_exactly_one_of_each_stack() -> None:
    backend = StackReport(
        name="backend",
        touched=True,
        total=50.0,
        patch=100.0,
        covered_lines=1,
        changed_lines=1,
        findings=[],
    )
    frontend = StackReport(
        name="frontend",
        touched=False,
        total=90.0,
        patch=100.0,
        covered_lines=0,
        changed_lines=0,
        findings=[],
    )

    with pytest.raises(ValidationError) as error:
        CoverageReport(schema_version=1, coverage_ok=True, stacks=[backend, backend])

    assert "Coverage artifact must contain backend and frontend stacks" in str(error.value)
    valid = CoverageReport(schema_version=1, coverage_ok=True, stacks=[backend, frontend])
    assert {stack.name for stack in valid.stacks} == {"backend", "frontend"}


@pytest.mark.parametrize(("total", "expected"), [(89, 1), (90, 0), (99, 0)])
def test_independent_coverage_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, total: int, expected: int
) -> None:
    monkeypatch.chdir(tmp_path)
    frontend = Path("frontend.json")
    backend = Path("backend.json")
    frontend.write_text(json.dumps({"total": {"lines": {"pct": 91}}}))
    backend.write_text(json.dumps({"totals": {"percent_covered": 82}}))
    write_baseline(frontend, backend, Path("coverage-baseline/baseline.json"))
    backend.write_text(json.dumps({"totals": {"percent_covered": total}}))
    monkeypatch.setattr(
        sys, "argv", ["coverage", "check-total", "backend", str(backend), "--base", "main"]
    )
    monkeypatch.setattr(
        "monori.ci.lib.coverage_diff.changed_paths", lambda _base: {"server/app/api.py"}
    )
    assert coverage_main() == expected
    monkeypatch.setattr(
        "monori.ci.lib.coverage_diff.changed_paths", lambda _base: {"web/src/api.ts"}
    )
    assert coverage_main() == 0
    backend.write_text(json.dumps({"totals": {"percent_covered": 101}}))
    with pytest.raises(ValueError, match="Invalid backend coverage percentage"):
        coverage_main()


@pytest.mark.parametrize(("front", "back"), [(0, 100), (100, 0)])
def test_coverage_totals_accept_percentage_endpoints(tmp_path: Path, front: int, back: int) -> None:
    frontend = tmp_path / "frontend.json"
    backend = tmp_path / "backend.json"
    frontend.write_text(json.dumps({"total": {"lines": {"pct": front}}}))
    backend.write_text(json.dumps({"totals": {"percent_covered": back}}))

    assert coverage_totals(frontend, backend) == {"frontend": front, "backend": back}


def test_coverage_totals_reject_negative_frontend_percentage(tmp_path: Path) -> None:
    frontend = tmp_path / "frontend.json"
    frontend.write_text(json.dumps({"total": {"lines": {"pct": -0.01}}}))

    with pytest.raises(ValueError, match="Invalid frontend coverage percentage"):
        coverage_totals(frontend, tmp_path / "backend.json")
