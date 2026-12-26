# Copyright (c) 2026
"""
Cover surviving mutation gaps in the flaky-test discovery module.
"""

from __future__ import annotations

import json
import sys
from typing import TYPE_CHECKING, override

import pytest

from monori.ci.lib import flaky_tests
from monori.ci.lib.findings import stable_finding_id
from monori.ci.lib.flaky_tests import (
    AttemptStatus,
    CollectedTest,
    CommandAttemptRunner,
    Lane,
    ProcessResult,
    RunnerStack,
    SubprocessExecutor,
    added_test_lines,
    main,
    parse_pytest_collection,
    parse_vitest_collection,
    write_manifest,
)

if TYPE_CHECKING:
    from pathlib import Path

PYTEST_SOURCE = "def test_value(value: int) -> None:\n    pass\n"


class _RecordingRunner:
    def __init__(self) -> None:
        self.edges: list[tuple[CollectedTest, int]] = []

    def run(self, test: CollectedTest, attempt: int) -> flaky_tests.AttemptResult:
        self.edges.append((test, attempt))
        return flaky_tests.AttemptResult(attempt, AttemptStatus.PASSED, 0.0)


def test_repeat_tests_routes_each_stack_to_its_own_runner() -> None:
    pytest_case = CollectedTest(
        RunnerStack.PYTEST,
        Lane.FAST,
        "server/tests/a.py",
        3,
        "first",
        "first",
    )
    vitest_case = CollectedTest(
        RunnerStack.VITEST,
        Lane.FAST,
        "web/src/a.test.ts",
        7,
        "second",
        "second",
    )
    pytest_runner = _RecordingRunner()
    vitest_runner = _RecordingRunner()

    results = flaky_tests.repeat_tests(
        (pytest_case, vitest_case),
        {RunnerStack.PYTEST: pytest_runner, RunnerStack.VITEST: vitest_runner},
    )

    assert [result.test for result in results] == [pytest_case, vitest_case]
    assert pytest_runner.edges == [
        (pytest_case, number) for number in range(1, flaky_tests.REPETITIONS + 1)
    ]
    assert vitest_runner.edges == [
        (vitest_case, number) for number in range(1, flaky_tests.REPETITIONS + 1)
    ]


def test_added_lines_ignore_deletion_without_shifting_next_line() -> None:
    patch = (
        "diff --git a/server/tests/test_x.py b/server/tests/test_x.py\n"
        "+++ b/server/tests/test_x.py\n"
        "@@ -10,0 +10,3 @@\n"
        "+first\n"
        "-stale\n"
        "+second\n"
    )
    lines = added_test_lines(patch)
    assert lines == {"server/tests/test_x.py": frozenset({10, 11})}


def test_pytest_collection_reports_stack_and_finding_id() -> None:
    tests = parse_pytest_collection("test_mod.py::test_value\n", {"test_mod.py": PYTEST_SOURCE})
    assert len(tests) == 1
    test = tests[0]
    assert test.stack is RunnerStack.PYTEST
    expected = stable_finding_id("pytest:test_mod.py:test_mod.py::test_value")
    assert test.finding_id == expected


def test_pytest_collection_strips_only_parameter_suffix_on_bracketed_name() -> None:
    source = "def test_value(value: object) -> None:\n    pass\n"
    node = "test_mod.py::test_value[a[b]\n"
    tests = parse_pytest_collection(node, {"test_mod.py": source})
    assert len(tests) == 1
    assert tests[0].line == 1
    assert tests[0].runner_id == "test_mod.py::test_value[a[b]"


def test_pytest_collection_ignores_path_without_definitions() -> None:
    tests = parse_pytest_collection("missing.py::test_value\n", {"test_mod.py": PYTEST_SOURCE})
    assert tests == ()


def test_vitest_collection_requires_location_when_file_present() -> None:
    payload = json.dumps(
        [
            {"name": "no-file", "location": {"line": 3}},
            {"name": "kept", "file": "web/src/a.test.ts", "location": {"line": 4}},
        ]
    )
    tests = parse_vitest_collection(payload)
    assert [test.name for test in tests] == ["kept"]
    assert tests[0].line == 4


def test_vitest_collection_requires_file_when_location_present() -> None:
    payload = json.dumps(
        [
            {"name": "no-location", "file": "web/src/a.test.ts"},
            {"name": "kept", "file": "web/src/a.test.ts", "location": {"line": 4}},
        ]
    )
    tests = parse_vitest_collection(payload)
    assert [test.name for test in tests] == ["kept"]


def test_vitest_collection_continues_past_non_integer_line() -> None:
    payload = json.dumps(
        [
            {"name": "bad", "file": "web/src/a.test.ts", "location": {"line": "7"}},
            {"name": "kept", "file": "web/src/a.test.ts", "location": {"line": 4}},
        ]
    )
    tests = parse_vitest_collection(payload)
    assert [test.name for test in tests] == ["kept"]


def _playwright_spec(
    title: str | None,
    case_id: str | None,
    file: str | int | None,
    line: int | str | None,
) -> dict[str, str | int | None]:
    return {"title": title, "id": case_id, "file": file, "line": line}


def test_playwright_spec_requires_all_identity_fields() -> None:
    payload = json.dumps(
        {
            "suites": [
                {
                    "specs": [
                        _playwright_spec("missing-id", None, "a.spec.ts", 2),
                        _playwright_spec("kept", "case", "a.spec.ts", 5),
                    ]
                }
            ]
        }
    )
    tests = flaky_tests.parse_playwright_collection(payload)
    assert [test.runner_id for test in tests] == ["case"]


def test_playwright_spec_rejects_non_string_file() -> None:
    payload = json.dumps({"suites": [{"specs": [_playwright_spec("bad", "case", 7, 5)]}]})
    tests = flaky_tests.parse_playwright_collection(payload)
    assert tests == ()


def test_playwright_recurses_into_nested_suites() -> None:
    payload = json.dumps(
        {
            "suites": [
                {
                    "title": "outer",
                    "specs": [_playwright_spec("top", "one", "a.spec.ts", 2)],
                    "suites": [{"specs": [_playwright_spec("inner", "two", "a.spec.ts", 9)]}],
                }
            ]
        }
    )
    tests = flaky_tests.parse_playwright_collection(payload)
    assert [test.runner_id for test in tests] == ["one", "two"]


class _RecordingExecutor:
    def __init__(self, result: ProcessResult) -> None:
        self.result = result
        self.commands: list[tuple[str, ...]] = []

    def run(self, command: tuple[str, ...], _cwd: str, _timeout: float) -> ProcessResult:
        self.commands.append(command)
        return self.result


class _ConcreteRunner(CommandAttemptRunner):
    @override
    def command(self, _test: CollectedTest) -> tuple[tuple[str, ...], str]:
        return (("true",), ".")


def _attempt() -> CollectedTest:
    return CollectedTest(RunnerStack.PYTEST, Lane.FAST, "p.py", 1, "node", "name")


def test_attempt_result_records_number_duration_and_output() -> None:
    runner = _ConcreteRunner(_RecordingExecutor(ProcessResult(0, "ok", 0.25)))
    result = runner.run(_attempt(), 3)
    assert result.number == 3
    assert result.status is AttemptStatus.PASSED
    assert result.duration_seconds == 0.25
    assert result.output == "ok"


def test_subprocess_decodes_invalid_bytes_without_raising(tmp_path: Path) -> None:
    executor = SubprocessExecutor()
    code = "import sys; sys.stdout.buffer.write(b'\\xff\\xfe'); sys.stdout.buffer.flush()"
    result = executor.run((sys.executable, "-c", code), str(tmp_path), 10)
    assert result.returncode == 0
    assert "\ufffd" in result.output


def test_subprocess_timeout_reports_bounded_duration(tmp_path: Path) -> None:
    executor = SubprocessExecutor()
    command = (sys.executable, "-c", "import time; time.sleep(30)")
    result = executor.run(command, str(tmp_path), 0.05)
    assert result.timed_out
    assert result.duration_seconds is not None
    assert result.duration_seconds < 60


def test_subprocess_success_reports_bounded_duration(tmp_path: Path) -> None:
    executor = SubprocessExecutor()
    result = executor.run((sys.executable, "-c", "print(1)"), str(tmp_path), 10)
    assert result.duration_seconds < 60


def test_write_manifest_bytes_are_deterministic(tmp_path: Path) -> None:
    test = CollectedTest(RunnerStack.PYTEST, Lane.FAST, "server/tests/t.py", 1, "node", "nm")
    manifest = tmp_path / "manifest.json"
    write_manifest(manifest, [test])
    text = manifest.read_text()
    assert text.endswith("\n")
    assert '\n  {\n    "lane": "fast",\n' in text
    keys = [line.strip().split('"')[1] for line in text.splitlines() if line.startswith('    "')]
    assert keys == ["lane", "line", "name", "path", "runnerId", "stack"]


def test_write_manifest_creates_missing_parents(tmp_path: Path) -> None:
    test = CollectedTest(RunnerStack.PYTEST, Lane.FAST, "server/tests/t.py", 1, "node", "nm")
    manifest = tmp_path / "deep" / "nested" / "manifest.json"
    write_manifest(manifest, [test])
    assert manifest.is_file()


@pytest.mark.parametrize("argv", [["--manifest", "missing-manifest.json"], ["--base", "main"]])
def test_main_requires_discovery_flags(
    argv: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom(_base: str, _executor: SubprocessExecutor) -> tuple[CollectedTest, ...]:
        msg = "discovery must not run when a flag is missing"
        raise AssertionError(msg)

    monkeypatch.setattr(flaky_tests, "discover_repository", _boom)
    monkeypatch.setattr(sys, "argv", ["flaky_tests", *argv])
    with pytest.raises(SystemExit) as exit_info:
        main()
    assert exit_info.value.code == 2
