# Copyright (c) 2026
import json
import sys
from pathlib import Path

import pytest

from monori.ci.lib.coverage_diff import (
    COVERAGE_REPORT_ADAPTER,
    CoverageReport,
    StackReport,
    normalize_lcov,
    write_report,
)
from monori.ci.lib.coverage_diff import (
    main as coverage_main,
)

CLEAN_BASE = json.dumps({"total": {"lines": {"pct": 91.0}}})
CLEAN_BACKEND = json.dumps({"totals": {"percent_covered": 82.0}})
CLEAN_BASELINE = json.dumps({"schema_version": 1, "stacks": {"backend": 82.0, "frontend": 91.0}})
CLEAN_DIFF = json.dumps(
    {
        "total_num_lines": 4,
        "total_num_violations": 0,
        "total_percent_covered": 100.0,
        "src_stats": {},
    }
)
BACKEND_SOURCE = "server/app/example.py"


def _seed(tmp_path: Path) -> dict[str, str]:
    """Write native, baseline and diff-cover fixtures and return path tokens."""
    frontend = tmp_path / "frontend.json"
    backend = tmp_path / "backend.json"
    baseline = tmp_path / "baseline.json"
    frontend_diff = tmp_path / "frontend-diff.json"
    backend_diff = tmp_path / "backend-diff.json"
    frontend.write_text(CLEAN_BASE)
    backend.write_text(CLEAN_BACKEND)
    baseline.write_text(CLEAN_BASELINE)
    frontend_diff.write_text(CLEAN_DIFF)
    backend_diff.write_text(CLEAN_DIFF)
    return {
        "FE": str(frontend),
        "BE": str(backend),
        "BL": str(baseline),
        "FD": str(frontend_diff),
        "BD": str(backend_diff),
    }


def _report_argv(paths: dict[str, str], coverage_exit: str) -> list[str]:
    """Build the argv for a full report invocation with the given job exit code."""
    return [
        "coverage-diff",
        "report",
        "--frontend",
        paths["FE"],
        "--backend",
        paths["BE"],
        "--frontend-diff",
        paths["FD"],
        "--backend-diff",
        paths["BD"],
        "--baseline",
        paths["BL"],
        "--base",
        "origin/main",
        "--coverage-exit",
        coverage_exit,
        "--output",
        paths["OUT"],
    ]


@pytest.fixture
def changed_paths_spy(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    """Stub changed_paths while recording the base revision it is asked about."""
    seen: list[str | None] = []

    def fake_changed(base: str) -> set[str]:
        seen.append(base)
        return {BACKEND_SOURCE}

    monkeypatch.setattr(
        "monori.ci.lib.coverage_diff.changed_paths",
        fake_changed,
    )
    return seen


def test_report_wires_resolved_paths_into_the_build(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    changed_paths_spy: list[str | None],
) -> None:
    """Run the real report pipeline so every ReportInputs field is exercised."""
    paths = _seed(tmp_path)
    output = tmp_path / "artifacts" / "coverage.json"
    paths["OUT"] = str(output)
    monkeypatch.setattr(
        sys,
        "argv",
        _report_argv(paths, "0"),
    )

    assert coverage_main() == 0
    assert changed_paths_spy == ["origin/main"]

    built = COVERAGE_REPORT_ADAPTER.validate_json(output.read_bytes())
    assert built.passed is True
    back, front = built.stacks
    assert back.name == "backend"
    assert back.touched is True
    assert back.total == 82.0
    assert back.baseline == 82.0
    assert back.patch == 100.0
    assert (back.covered_lines, back.changed_lines) == (4, 4)
    assert front.touched is False
    assert front.total == 91.0


def test_report_marks_coverage_job_failure_independently(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    changed_paths_spy: list[str | None],
) -> None:
    """A non-zero coverage job exit must flip coverage_ok even when the patch passes."""
    paths = _seed(tmp_path)
    output = tmp_path / "artifacts" / "coverage.json"
    paths["OUT"] = str(output)
    monkeypatch.setattr(
        sys,
        "argv",
        _report_argv(paths, "1"),
    )

    assert coverage_main() == 1
    assert changed_paths_spy == ["origin/main"]

    built = COVERAGE_REPORT_ADAPTER.validate_json(output.read_bytes())
    assert built.coverage_ok is False
    assert built.passed is False
    back, front = built.stacks
    assert (back.patch, front.touched) == (100.0, False)


def test_report_coerces_typed_flags_to_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    changed_paths_spy: list[str | None],
) -> None:
    """A missing diff-cover report must surface as a stack error, not a crash."""
    paths = _seed(tmp_path)
    missing = tmp_path / "does-not-exist.json"
    paths["BD"] = str(missing)
    output = tmp_path / "artifacts" / "coverage.json"
    paths["OUT"] = str(output)
    monkeypatch.setattr(
        sys,
        "argv",
        _report_argv(paths, "1"),
    )

    assert coverage_main() == 1
    assert changed_paths_spy == ["origin/main"]

    built = COVERAGE_REPORT_ADAPTER.validate_json(output.read_bytes())
    back, front = built.stacks
    assert back.error is not None
    assert front.error is None


@pytest.mark.parametrize(
    ("subcommand", "flag"),
    [
        ("baseline", "--frontend"),
        ("baseline", "--backend"),
        ("baseline", "--output"),
        ("normalize-lcov", "--input"),
        ("normalize-lcov", "--output"),
    ],
)
def test_baseline_and_normalize_flags_are_required(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    subcommand: str,
    flag: str,
) -> None:
    """Dropping any mandatory baseline/normalize flag must abort argument parsing."""
    paths = _seed(tmp_path)
    paths["OUT"] = str(tmp_path / "out.json")
    if subcommand == "baseline":
        full = [
            "coverage-diff",
            "baseline",
            "--frontend",
            paths["FE"],
            "--backend",
            paths["BE"],
            "--output",
            paths["OUT"],
        ]
    else:
        full = [
            "coverage-diff",
            "normalize-lcov",
            "--input",
            paths["FE"],
            "--output",
            paths["OUT"],
        ]
    index = full.index(flag)
    omitted = full[:index] + full[index + 2 :]
    monkeypatch.setattr(sys, "argv", omitted)

    with pytest.raises(SystemExit) as exit_error:
        coverage_main()

    assert exit_error.value.code == 2


@pytest.mark.parametrize(
    "flag",
    [
        "--frontend",
        "--backend",
        "--frontend-diff",
        "--backend-diff",
        "--baseline",
        "--base",
        "--coverage-exit",
        "--output",
    ],
)
def test_report_flags_are_required(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    flag: str,
) -> None:
    """Dropping any mandatory report flag must abort argument parsing before running."""
    paths = _seed(tmp_path)
    paths["OUT"] = str(tmp_path / "out.json")
    full = _report_argv(paths, "0")
    index = full.index(flag)
    omitted = full[:index] + full[index + 2 :]
    monkeypatch.setattr(sys, "argv", omitted)

    with pytest.raises(SystemExit) as exit_error:
        coverage_main()

    assert exit_error.value.code == 2


def test_cli_requires_a_subcommand(monkeypatch: pytest.MonkeyPatch) -> None:
    """The coverage CLI must reject an invocation without a subcommand."""
    monkeypatch.setattr(sys, "argv", ["coverage-diff"])

    with pytest.raises(SystemExit) as exit_error:
        coverage_main()

    assert exit_error.value.code == 2


def test_write_report_indent_is_two_spaces(tmp_path: Path) -> None:
    """Serialize with two-space indentation, rejecting compact and three-space output."""
    stacks = [
        StackReport(
            name="backend",
            touched=True,
            total=82.0,
            patch=100.0,
            covered_lines=4,
            changed_lines=4,
            findings=[],
        ),
        StackReport(
            name="frontend",
            touched=False,
            total=91.0,
            patch=100.0,
            covered_lines=0,
            changed_lines=0,
            findings=[],
        ),
    ]
    built = CoverageReport(schema_version=1, coverage_ok=True, stacks=stacks)
    output = tmp_path / "nested" / "deeper" / "report.json"

    write_report(built, output)

    payload = output.read_bytes()
    assert payload.endswith(b"\n")
    assert not payload.endswith(b"XX\nXX")
    assert payload.startswith(b'{\n  "schema_version": 1,')
    assert b'\n  "coverage_ok": true,\n  "stacks": [\n    {' in payload


def test_write_report_creates_two_level_parents(tmp_path: Path) -> None:
    """write_report must create every missing parent, not just the immediate one."""
    stacks = [
        StackReport(
            name="backend",
            touched=False,
            total=82.0,
            patch=100.0,
            covered_lines=0,
            changed_lines=0,
            findings=[],
        ),
        StackReport(
            name="frontend",
            touched=False,
            total=91.0,
            patch=100.0,
            covered_lines=0,
            changed_lines=0,
            findings=[],
        ),
    ]
    built = CoverageReport(schema_version=1, coverage_ok=True, stacks=stacks)
    output = tmp_path / "a" / "b" / "report.json"

    write_report(built, output)

    assert output.is_file()


def test_normalize_lcov_creates_two_level_parents(tmp_path: Path) -> None:
    """normalize_lcov must create every missing parent directory."""
    source = tmp_path / "lcov.info"
    source.write_text("SF:src/app.ts\n")
    output = tmp_path / "x" / "y" / "normalized.info"

    normalize_lcov(source, output)

    assert output.read_text() == "SF:web/src/app.ts\n"
