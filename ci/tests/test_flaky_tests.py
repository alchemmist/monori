# Copyright (c) 2026
from __future__ import annotations

import json
import sys
from pathlib import Path
from threading import Barrier

import pytest

from monori.ci.lib import flaky_tests, vitest_attempt
from monori.ci.lib.flaky_tests import (
    MAX_ATTEMPT_OUTPUT,
    AttemptResult,
    AttemptStatus,
    CollectedTest,
    Lane,
    PlaywrightRunner,
    ProcessResult,
    PytestRunner,
    RunnerStack,
    SubprocessExecutor,
    VitestRunner,
    added_test_lines,
    discover_repository,
    eligible_test_path,
    parse_playwright_collection,
    parse_pytest_collection,
    parse_vitest_collection,
    patch_for_base,
    read_manifest,
    repeat_tests,
    repository_path,
    select_added_tests,
    write_manifest,
)
from monori.ci.quality_graph.checks.flaky_tests import execute_manifest

PATCH = (
    "diff --git a/server/tests/test_budget.py b/server/tests/test_budget.py\n"
    "--- a/server/tests/test_budget.py\n"
    "+++ b/server/tests/test_budget.py\n"
    "@@ -10,0 +11,2 @@\n"
    "+def test_new_budget():\n"
    "+    assert True\n"
    "diff --git a/web/src/budget.test.ts b/web/src/budget.test.ts\n"
    "--- a/web/src/budget.test.ts\n"
    "+++ b/web/src/budget.test.ts\n"
    "@@ -20,0 +21 @@\n"
    '+it.each([1, 2])("renders %s", () => {})\n'
    "diff --git a/ci/tests/test_internal.py b/ci/tests/test_internal.py\n"
    "--- a/ci/tests/test_internal.py\n"
    "+++ b/ci/tests/test_internal.py\n"
    "@@ -0,0 +1 @@\n"
    "+def test_internal(): pass\n"
)


def test_added_test_lines_include_only_product_test_paths() -> None:
    assert added_test_lines(PATCH) == {
        "server/tests/test_budget.py": frozenset({11, 12}),
        "web/src/budget.test.ts": frozenset({21}),
    }


@pytest.mark.parametrize(
    "path",
    [
        "server/tests/unit/test_api.py",
        "server/tests/integration/test_api.PY",
        "web/src/api.test.ts",
        "web/src/Api.test.TSX",
        "web/e2e/api.spec.ts",
        "web/e2e/api.spec.tsx",
    ],
)
def test_product_test_path_scope_accepts_supported_paths(path: str) -> None:
    assert eligible_test_path(path)


@pytest.mark.parametrize(
    "path",
    [
        "server/test_api.py",
        "ci/tests/test_api.py",
        "web/src/api.spec.ts",
        "web/e2e/api.test.ts",
        "other/web/src/api.test.ts",
    ],
)
def test_product_test_path_scope_rejects_unsupported_paths(path: str) -> None:
    assert not eligible_test_path(path)


def test_patch_parser_tracks_context_deletions_markers_and_file_boundaries() -> None:
    patch = (
        "diff --git a/server/tests/test_first.py b/server/tests/test_first.py\n"
        "--- a/server/tests/test_first.py\n"
        "+++ b/server/tests/test_first.py\n"
        "@@ -4,2 +4,3 @@\n"
        " context\n"
        "-removed\n"
        "\\ No newline at end of file\n"
        "+def test_first(): pass\n"
        " context\n"
        "diff --git a/server/tests/incomplete.py b/server/tests/incomplete.py\n"
        "@@ -0,0 +1 @@\n"
        "+def test_ignored(): pass\n"
        "diff --git a/web/e2e/second.spec.ts b/web/e2e/second.spec.ts\n"
        "--- a/web/e2e/second.spec.ts\n"
        "+++ b/web/e2e/second.spec.ts\n"
        "@@ -0,0 +8 @@\n"
        "+test('second', () => {})\n"
    )

    assert added_test_lines(patch) == {
        "server/tests/test_first.py": frozenset({5}),
        "web/e2e/second.spec.ts": frozenset({8}),
    }


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("/repo/server/tests/test_api.py", "server/tests/test_api.py"),
        ("/repo/web/src/api.test.ts", "web/src/api.test.ts"),
        ("./relative.test.ts", "relative.test.ts"),
    ],
)
def test_collected_paths_are_repository_relative(value: str, expected: str) -> None:
    assert repository_path(value) == expected


def test_native_collection_selects_each_expanded_case_on_an_added_definition() -> None:
    collected = (
        CollectedTest(
            RunnerStack.PYTEST,
            Lane.FAST,
            "server/tests/test_budget.py",
            11,
            "server/tests/test_budget.py::test_new_budget",
            "test_new_budget",
        ),
        CollectedTest(
            RunnerStack.VITEST,
            Lane.FAST,
            "web/src/budget.test.ts",
            21,
            "budget.test.ts::renders 1",
            "renders 1",
        ),
        CollectedTest(
            RunnerStack.VITEST,
            Lane.FAST,
            "web/src/budget.test.ts",
            21,
            "budget.test.ts::renders 2",
            "renders 2",
        ),
        CollectedTest(
            RunnerStack.VITEST,
            Lane.FAST,
            "web/src/budget.test.ts",
            8,
            "budget.test.ts::existing",
            "existing",
        ),
        CollectedTest(
            RunnerStack.PLAYWRIGHT,
            Lane.SLOW,
            "web/e2e/unrelated.spec.ts",
            3,
            "unrelated-id",
            "unrelated",
        ),
    )

    selected = select_added_tests(collected, added_test_lines(PATCH))

    assert [test.runner_id for test in selected] == [
        "server/tests/test_budget.py::test_new_budget",
        "budget.test.ts::renders 1",
        "budget.test.ts::renders 2",
    ]
    assert len({test.finding_id for test in selected}) == 3


def test_pytest_collection_expands_parameterized_node_ids() -> None:
    source = (
        "import pytest\n\n"
        "@pytest.mark.parametrize('value', [1, 2])\n"
        "def test_value(value: int) -> None:\n"
        "    assert value\n\n"
        "class TestGroup:\n"
        "    async def test_method(self) -> None:\n"
        "        assert True\n"
    )
    output = (
        "server/tests/test_values.py::test_value[1]\n"
        "server/tests/test_values.py::test_value[2]\n"
        "server/tests/test_values.py::TestGroup::test_method\n"
    )

    tests = parse_pytest_collection(output, {"server/tests/test_values.py": source})

    assert [(test.runner_id, test.line) for test in tests] == [
        ("server/tests/test_values.py::test_value[1]", 4),
        ("server/tests/test_values.py::test_value[2]", 4),
        ("server/tests/test_values.py::TestGroup::test_method", 8),
    ]
    assert tests[0].lane is Lane.FAST


def test_pytest_integration_collection_ignores_noise_and_unknown_nodes() -> None:
    source = (
        "def test_first() -> None:\n"
        "    assert True\n\n"
        "def test_second() -> None:\n"
        "    assert True\n"
    )
    output = (
        "server/tests/integration/test_api.py::test_first\n"
        "server/tests/integration/test_api.py::test_missing\n"
        "2 tests collected in 0.01s\n"
        "server/tests/integration/test_api.py::test_second\n"
    )

    tests = parse_pytest_collection(output, {"server/tests/integration/test_api.py": source})

    assert [(test.name, test.line, test.lane) for test in tests] == [
        ("test_first", 1, Lane.MEDIUM),
        ("test_second", 4, Lane.MEDIUM),
    ]


def test_vitest_collection_uses_expanded_names_and_native_locations() -> None:
    payload = json.dumps(
        [
            {
                "name": "budget > renders 1",
                "file": "/repo/web/src/budget.test.tsx",
                "location": {"line": 21, "column": 5},
            },
            {
                "name": "budget > renders 2",
                "file": "/repo/web/src/budget.test.tsx",
                "location": {"line": 21, "column": 5},
            },
        ]
    )

    tests = parse_vitest_collection(payload)

    assert [(test.runner_id, test.lane, test.line) for test in tests] == [
        ("budget > renders 1", Lane.MEDIUM, 21),
        ("budget > renders 2", Lane.MEDIUM, 21),
    ]


def test_vitest_collection_rejects_non_array_and_skips_malformed_entries() -> None:
    with pytest.raises(TypeError, match="Vitest collection must be a JSON array"):
        parse_vitest_collection("{}")

    payload = json.dumps(
        [
            None,
            {"name": 1, "file": "x", "location": {}},
            {
                "name": "valid",
                "file": "/repo/web/src/value.test.ts",
                "location": {"line": 3},
            },
        ]
    )

    assert parse_vitest_collection(payload) == (
        CollectedTest(
            RunnerStack.VITEST,
            Lane.FAST,
            "web/src/value.test.ts",
            3,
            "valid",
            "valid",
        ),
    )


def test_playwright_collection_flattens_specs_into_slow_cases() -> None:
    payload = json.dumps(
        {
            "suites": [
                {
                    "title": "budget.spec.ts",
                    "suites": [
                        {
                            "title": "budget",
                            "specs": [
                                {
                                    "title": "creates a category",
                                    "id": "case-id",
                                    "file": "budget.spec.ts",
                                    "line": 17,
                                    "column": 3,
                                }
                            ],
                        }
                    ],
                    "specs": [],
                }
            ]
        }
    )

    tests = parse_playwright_collection(payload)

    assert tests == (
        CollectedTest(
            RunnerStack.PLAYWRIGHT,
            Lane.SLOW,
            "web/e2e/budget.spec.ts",
            17,
            "case-id",
            "budget > creates a category",
        ),
    )


def test_playwright_collection_rejects_missing_suites() -> None:
    with pytest.raises(TypeError, match="Playwright collection must contain suites"):
        parse_playwright_collection("{}")


def test_playwright_collection_does_not_duplicate_reporter_e2e_prefix() -> None:
    payload = json.dumps(
        {
            "suites": [
                {
                    "title": "budget.spec.ts",
                    "specs": [
                        {
                            "title": "works",
                            "id": "case-id",
                            "file": "e2e/budget.spec.ts",
                            "line": 4,
                        }
                    ],
                }
            ]
        }
    )

    assert parse_playwright_collection(payload)[0].path == "web/e2e/budget.spec.ts"


class FakeRunner:
    def __init__(self, failures: set[int]) -> None:
        self.failures = failures
        self.calls: list[tuple[str, int]] = []

    def run(self, test: CollectedTest, attempt: int) -> AttemptResult:
        self.calls.append((test.runner_id, attempt))
        status = AttemptStatus.FAILED if attempt in self.failures else AttemptStatus.PASSED
        return AttemptResult(attempt, status, 0.1, "boom" if attempt in self.failures else "")


def test_each_added_case_runs_ten_times_without_stopping_after_failure() -> None:
    test = CollectedTest(
        RunnerStack.PYTEST,
        Lane.FAST,
        "server/tests/test_budget.py",
        11,
        "server/tests/test_budget.py::test_new_budget",
        "test_new_budget",
    )
    runner = FakeRunner({4})

    results = repeat_tests((test,), {RunnerStack.PYTEST: runner})

    assert [attempt.status for attempt in results[0].attempts] == [
        AttemptStatus.PASSED,
        AttemptStatus.PASSED,
        AttemptStatus.PASSED,
        AttemptStatus.FAILED,
        AttemptStatus.PASSED,
        AttemptStatus.PASSED,
        AttemptStatus.PASSED,
        AttemptStatus.PASSED,
        AttemptStatus.PASSED,
        AttemptStatus.PASSED,
    ]
    assert results[0].unstable
    assert results[0].test == test
    assert runner.calls == [(test.runner_id, attempt) for attempt in range(1, 11)]


class FakeExecutor:
    def __init__(self, result: ProcessResult) -> None:
        self.result = result
        self.calls: list[tuple[tuple[str, ...], str, float]] = []

    def run(self, command: tuple[str, ...], cwd: str, timeout_seconds: float) -> ProcessResult:
        self.calls.append((command, cwd, timeout_seconds))
        return self.result


def test_runner_adapters_select_one_case_and_disable_retries() -> None:
    executor = FakeExecutor(ProcessResult(0, "ok", 0.2))
    pytest_test = CollectedTest(
        RunnerStack.PYTEST,
        Lane.FAST,
        "server/tests/test_budget.py",
        11,
        "server/tests/test_budget.py::test_new_budget[usd]",
        "test_new_budget[usd]",
    )
    vitest_test = CollectedTest(
        RunnerStack.VITEST,
        Lane.MEDIUM,
        "web/src/Budget.test.tsx",
        21,
        "budget > renders [usd]",
        "budget > renders [usd]",
    )
    playwright_test = CollectedTest(
        RunnerStack.PLAYWRIGHT,
        Lane.SLOW,
        "web/e2e/budget.spec.ts",
        17,
        "playwright-id",
        "budget > creates [usd]",
    )

    assert PytestRunner(executor).run(pytest_test, 1).status is AttemptStatus.PASSED
    assert VitestRunner(executor).run(vitest_test, 2).status is AttemptStatus.PASSED
    assert PlaywrightRunner(executor).run(playwright_test, 3).status is AttemptStatus.PASSED

    pytest_command, pytest_cwd, pytest_timeout = executor.calls[0]
    assert pytest_command[-1] == pytest_test.runner_id
    assert pytest_cwd == "."
    assert pytest_timeout == 60
    vitest_command, vitest_cwd, vitest_timeout = executor.calls[1]
    assert "--retry=0" in vitest_command
    assert r"^budget\ >\ renders\ \[usd\]$" in vitest_command
    assert vitest_cwd == "web"
    assert vitest_timeout == 120
    playwright_command, playwright_cwd, playwright_timeout = executor.calls[2]
    assert "--retries=0" in playwright_command
    assert "e2e/budget.spec.ts:17" in playwright_command
    assert r"creates\ \[usd\]$" in playwright_command
    assert playwright_cwd == "web"
    assert playwright_timeout == 180


def test_adapter_classifies_timeout_runner_error_and_test_failure() -> None:
    test = CollectedTest(
        RunnerStack.PYTEST,
        Lane.FAST,
        "server/tests/test_budget.py",
        11,
        "server/tests/test_budget.py::test_new_budget",
        "test_new_budget",
    )

    assert (
        PytestRunner(FakeExecutor(ProcessResult(None, "late", 60, timed_out=True)))
        .run(test, 1)
        .status
        is AttemptStatus.TIMED_OUT
    )
    assert (
        PytestRunner(FakeExecutor(ProcessResult(1, "assertion", 0.2))).run(test, 1).status
        is AttemptStatus.FAILED
    )
    assert (
        PytestRunner(FakeExecutor(ProcessResult(2, "usage error", 0.2))).run(test, 1).status
        is AttemptStatus.RUNNER_ERROR
    )


def test_vitest_collection_is_read_from_the_json_file() -> None:
    patch = """
diff --git a/web/src/Added.test.tsx b/web/src/Added.test.tsx
+++ b/web/src/Added.test.tsx
@@ -0,0 +11 @@
+    it("added", () => {})
"""

    class WritingExecutor:
        def __init__(self) -> None:
            self.commands: list[tuple[str, ...]] = []

        def run(
            self,
            command: tuple[str, ...],
            _cwd: str,
            _timeout_seconds: float,
        ) -> ProcessResult:
            self.commands.append(command)
            if command[0] == "git":
                return ProcessResult(0, patch, 0.1)
            path = Path(command[command.index("--json") + 1])
            path.write_text(
                json.dumps(
                    [
                        {
                            "name": "added",
                            "file": "/repo/web/src/Added.test.tsx",
                            "location": {"line": 11, "column": 1},
                        }
                    ]
                )
            )
            return ProcessResult(0, "truncated-tail", 0.1)

    executor = WritingExecutor()
    tests = discover_repository("main", executor)
    assert [test.line for test in tests] == [11]
    assert "--json" in executor.commands[1]
    assert executor.commands[1][executor.commands[1].index("--json") + 1].endswith(".json")
    written = Path(executor.commands[1][executor.commands[1].index("--json") + 1])
    assert not written.exists()


def test_vitest_collection_file_is_removed_when_collection_fails() -> None:
    patch = """
diff --git a/web/src/Added.test.tsx b/web/src/Added.test.tsx
+++ b/web/src/Added.test.tsx
@@ -0,0 +11 @@
+    it("added", () => {})
"""

    class FailingExecutor:
        def __init__(self) -> None:
            self.path: Path | None = None

        def run(
            self,
            command: tuple[str, ...],
            _cwd: str,
            _timeout_seconds: float,
        ) -> ProcessResult:
            if command[0] == "git":
                return ProcessResult(0, patch, 0.1)
            self.path = Path(command[command.index("--json") + 1])
            self.path.write_text("{}")
            return ProcessResult(1, "vitest failed", 0.1)

    executor = FailingExecutor()
    failed = False
    try:
        discover_repository("main", executor)
    except RuntimeError:
        failed = True
    assert failed
    assert executor.path is not None
    assert not executor.path.exists()


def test_discover_repository_collects_each_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    unit = tmp_path / "server/tests/unit"
    unit.mkdir(parents=True)
    (unit / "test_deps.py").write_text(
        "\n" * 6 + "def test_serialize_transactions_chunks_split_lookup() -> None: pass\n"
    )
    (unit / "test_emails.py").write_text(
        "\n" * 37 + "def test_canonical_email_is_idempotent() -> None: pass\n"
    )
    patch = """
diff --git a/server/tests/unit/test_emails.py b/server/tests/unit/test_emails.py
+++ b/server/tests/unit/test_emails.py
@@ -37,0 +38 @@
+def test_canonical_email_is_idempotent() -> None:
diff --git a/server/tests/unit/test_deps.py b/server/tests/unit/test_deps.py
+++ b/server/tests/unit/test_deps.py
@@ -6,0 +7 @@
+def test_serialize_transactions_chunks_split_lookup() -> None:
diff --git a/web/src/b.test.tsx b/web/src/b.test.tsx
+++ b/web/src/b.test.tsx
@@ -10,0 +11 @@
+    it("b", () => {})
diff --git a/web/src/a.test.tsx b/web/src/a.test.tsx
+++ b/web/src/a.test.tsx
@@ -10,0 +11 @@
+    it("a", () => {})
diff --git a/web/e2e/theme.spec.ts b/web/e2e/theme.spec.ts
+++ b/web/e2e/theme.spec.ts
@@ -2,0 +3 @@
+test("theme", async () => {})
"""

    class CollectingExecutor:
        def __init__(self) -> None:
            self.calls: list[tuple[tuple[str, ...], str, float]] = []
            self.collection: Path | None = None

        def run(
            self,
            command: tuple[str, ...],
            cwd: str,
            timeout_seconds: float,
        ) -> ProcessResult:
            self.calls.append((command, cwd, timeout_seconds))
            if command[0] == "git":
                return ProcessResult(0, patch, 0.1)
            if command[0] == "uv":
                deps = "server/tests/unit/test_deps.py"
                emails = "server/tests/unit/test_emails.py"
                deps_test = "test_serialize_transactions_chunks_split_lookup"
                emails_test = "test_canonical_email_is_idempotent"
                output = f"{deps}::{deps_test}\n{emails}::{emails_test}"
                return ProcessResult(0, output, 0.1)
            if "vitest" in command[0]:
                self.collection = Path(command[command.index("--json") + 1])
                self.collection.write_text(
                    json.dumps(
                        [
                            {
                                "name": "a",
                                "file": "/repo/web/src/a.test.tsx",
                                "location": {"line": 11, "column": 1},
                            },
                            {
                                "name": "b",
                                "file": "/repo/web/src/b.test.tsx",
                                "location": {"line": 11, "column": 1},
                            },
                        ]
                    )
                )
                return ProcessResult(0, "", 0.1)
            return ProcessResult(
                0,
                json.dumps(
                    {
                        "suites": [
                            {
                                "title": "theme.spec.ts",
                                "specs": [
                                    {
                                        "title": "theme",
                                        "id": "theme-id",
                                        "file": "theme.spec.ts",
                                        "line": 3,
                                    }
                                ],
                            }
                        ]
                    }
                ),
                0.1,
            )

    executor = CollectingExecutor()
    tests = discover_repository("main", executor)
    assert [test.path for test in tests] == [
        "server/tests/unit/test_deps.py",
        "server/tests/unit/test_emails.py",
        "web/src/a.test.tsx",
        "web/src/b.test.tsx",
        "web/e2e/theme.spec.ts",
    ]
    pytest_command, pytest_cwd, pytest_timeout = executor.calls[1]
    vitest_command, vitest_cwd, vitest_timeout = executor.calls[2]
    playwright_command, playwright_cwd, playwright_timeout = executor.calls[3]
    assert pytest_command == (
        "uv",
        "run",
        "--locked",
        "--group",
        "test",
        "pytest",
        "--collect-only",
        "-q",
        "server/tests/unit/test_deps.py",
        "server/tests/unit/test_emails.py",
    )
    assert pytest_cwd == "."
    assert pytest_timeout == 120
    assert vitest_command[0] == "./node_modules/.bin/vitest"
    assert vitest_command[1:4] == ("list", "src/a.test.tsx", "src/b.test.tsx")
    assert vitest_command[4] == "--json"
    assert vitest_command[6] == "--includeTaskLocation"
    assert vitest_cwd == "web"
    assert vitest_timeout == 120
    assert playwright_command == (
        "./node_modules/.bin/playwright",
        "test",
        "e2e/theme.spec.ts",
        "--list",
        "--reporter=json",
        "--retries=0",
    )
    assert playwright_cwd == "web"
    assert playwright_timeout == 120
    assert executor.collection is not None
    assert executor.collection.name.startswith("vitest-collection-")
    assert not executor.collection.exists()


def test_failed_collection_names_its_runner() -> None:
    requests = {
        "pytest": (
            """
diff --git a/server/tests/unit/test_emails.py b/server/tests/unit/test_emails.py
+++ b/server/tests/unit/test_emails.py
@@ -37,0 +38 @@
+def test_canonical_email_is_idempotent() -> None:
""",
            "pytest",
        ),
        "Vitest": (
            """
diff --git a/web/src/a.test.tsx b/web/src/a.test.tsx
+++ b/web/src/a.test.tsx
@@ -10,0 +11 @@
+    it("a", () => {})
""",
            "Vitest",
        ),
        "Playwright": (
            """
diff --git a/web/e2e/theme.spec.ts b/web/e2e/theme.spec.ts
+++ b/web/e2e/theme.spec.ts
@@ -2,0 +3 @@
+test("theme", async () => {})
""",
            "Playwright",
        ),
    }

    class Failing:
        def __init__(self, patch: str) -> None:
            self.patch = patch

        def run(
            self,
            command: tuple[str, ...],
            _cwd: str,
            _timeout_seconds: float,
        ) -> ProcessResult:
            if command[0] == "git":
                return ProcessResult(0, self.patch, 0.1)
            if "vitest" in command[0]:
                Path(command[command.index("--json") + 1]).write_text("[]")
            return ProcessResult(1, "failed", 0.1)

    for patch, name in requests.values():
        with pytest.raises(RuntimeError, match=f"{name} collection failed"):
            discover_repository("main", Failing(patch))


def test_manifest_round_trip_and_invalid_shapes(tmp_path: Path) -> None:
    test = CollectedTest(RunnerStack.VITEST, Lane.MEDIUM, "web/src/a.test.tsx", 9, "id", "name")
    manifest = tmp_path / "nested" / "manifest.json"
    write_manifest(manifest, [test])
    assert read_manifest(manifest) == (test,)
    assert manifest.read_text().endswith("\n")
    manifest.write_text("{}")
    with pytest.raises(TypeError, match="manifest must be an array"):
        read_manifest(manifest)
    manifest.write_text("[null]")
    with pytest.raises(TypeError, match="manifest entry must be an object"):
        read_manifest(manifest)


@pytest.mark.parametrize("base", ["-main", "main;echo", "", "a b"])
def test_invalid_base_is_rejected_before_git(base: str) -> None:
    executor = FakeExecutor(ProcessResult(0, "", 0))
    with pytest.raises(ValueError, match="Invalid base ref"):
        patch_for_base(base, executor)
    assert not executor.calls


def test_diff_command_and_failure() -> None:
    executor = FakeExecutor(ProcessResult(0, "patch", 0.1))
    assert patch_for_base("origin/feature-1", executor) == "patch"
    assert executor.calls == [
        (
            (
                "git",
                "diff",
                "--unified=0",
                "--no-ext-diff",
                "--diff-filter=ACMR",
                "origin/feature-1...HEAD",
                "--",
            ),
            ".",
            60,
        )
    ]
    with pytest.raises(RuntimeError, match="Cannot read pull-request diff: broken"):
        patch_for_base("main", FakeExecutor(ProcessResult(2, "broken", 0.1)))


def test_duplicate_selected_identities_are_rejected() -> None:
    patch = (
        "diff --git a/web/e2e/a.spec.ts b/web/e2e/a.spec.ts\n"
        "+++ b/web/e2e/a.spec.ts\n@@ -0,0 +3 @@\n+test\n"
    )
    spec = {"title": "same", "id": "one", "file": "a.spec.ts", "line": 3}

    class DuplicateExecutor:
        def run(
            self, command: tuple[str, ...], _cwd: str, _timeout_seconds: float
        ) -> ProcessResult:
            if command[0] == "git":
                return ProcessResult(0, patch, 0)
            return ProcessResult(
                0, json.dumps({"suites": [{"specs": [spec, {**spec, "id": "two"}]}]}), 0
            )

    with pytest.raises(RuntimeError, match="Ambiguous expanded test identity"):
        discover_repository("main", DuplicateExecutor())


def test_discovery_preserves_full_patch_but_attempts_keep_only_the_tail() -> None:
    patch = PATCH + "+" + "x" * MAX_ATTEMPT_OUTPUT
    result = SubprocessExecutor().run(
        (sys.executable, "-c", f"import sys; sys.stdout.write({patch!r})"), ".", 10
    )
    assert result.output == patch
    assert "server/tests/test_budget.py" in added_test_lines(result.output)
    case = CollectedTest(
        RunnerStack.PYTEST,
        Lane.FAST,
        "server/tests/test_budget.py",
        11,
        "server/tests/test_budget.py::test_new_budget",
        "test_new_budget",
    )
    attempt = PytestRunner(FakeExecutor(result)).run(case, 1)
    assert attempt.output == "x" * MAX_ATTEMPT_OUTPUT


def test_playwright_collection_preserves_large_json_without_stderr() -> None:
    result = SubprocessExecutor().run(
        (
            sys.executable,
            "-c",
            "import sys; print(' ' * 5000 + '{\"suites\": []}'); sys.stderr.write('warning')",
            "--list",
            "--reporter=json",
        ),
        ".",
        10,
    )
    assert result.output == " " * 5000 + '{"suites": []}\n'


def test_subprocess_executor_bounds_output_and_reports_timeout() -> None:
    executor = SubprocessExecutor()
    result = executor.run(
        (
            sys.executable,
            "-c",
            "import sys; sys.stdout.write('a'*4100); sys.stderr.write('END'); sys.exit(2)",
        ),
        ".",
        10,
    )
    assert result.returncode == 2
    assert result.output == "a" * (MAX_ATTEMPT_OUTPUT - 3) + "END"
    assert not result.timed_out
    assert result.duration_seconds >= 0
    result = executor.run((sys.executable, "-c", "import time; time.sleep(2)"), ".", 0.05)
    assert result.returncode is None
    assert result.timed_out
    assert result.output == "Attempt timed out"


@pytest.mark.parametrize("slow", [False, True])
def test_main_writes_manifest_and_appends_github_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    slow: bool,
) -> None:
    test = CollectedTest(RunnerStack.PLAYWRIGHT, Lane.SLOW, "web/e2e/a.spec.ts", 3, "id", "name")
    tests = (test,) if slow else ()
    monkeypatch.setattr(
        flaky_tests, "discover_repository", lambda base, _executor: tests if base == "main" else ()
    )
    manifest = tmp_path / "manifest.json"
    output = tmp_path / "output"
    output.write_text("previous=1\n")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "flaky_tests",
            "--base",
            "main",
            "--manifest",
            str(manifest),
            "--github-output",
            str(output),
        ],
    )
    assert flaky_tests.main() == 0
    assert flaky_tests.read_manifest(manifest) == tests
    assert (
        output.read_text() == f"previous=1\nhas_slow={str(slow).lower()}\ntest_count={len(tests)}\n"
    )
    assert capsys.readouterr().out == f"Discovered {len(tests)} newly added test cases\n"


def test_parallel_attempts_preserve_order_and_failure() -> None:
    pair = Barrier(2, timeout=5)

    class PairedRunner:
        def run(self, test: CollectedTest, attempt: int) -> AttemptResult:
            assert test.stack is RunnerStack.PYTEST
            pair.wait()
            status = AttemptStatus.FAILED if attempt == 2 else AttemptStatus.PASSED
            return AttemptResult(attempt, status, 0.0)

    case = CollectedTest(RunnerStack.PYTEST, Lane.FAST, "server/tests/a.py", 3, "a", "a")
    (result,) = repeat_tests((case,), {RunnerStack.PYTEST: PairedRunner()}, workers=2)
    assert [attempt.number for attempt in result.attempts] == list(range(1, 11))
    assert result.unstable


def test_manifest_logs_failed_attempt_and_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    case = CollectedTest(RunnerStack.PLAYWRIGHT, Lane.SLOW, "web/e2e/a.spec.ts", 4, "id", "demo")
    manifest = tmp_path / "manifest.json"
    write_manifest(manifest, (case,))

    def run(_self: PlaywrightRunner, test: CollectedTest, attempt: int) -> AttemptResult:
        assert test == case
        if attempt == 3:
            return AttemptResult(attempt, AttemptStatus.FAILED, 0.1, "offline\n::error::detail")
        return AttemptResult(attempt, AttemptStatus.PASSED, 0.1, "noisy success")

    summary = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr(PlaywrightRunner, "run", run)
    (result,) = execute_manifest(manifest)
    assert result.unstable
    log = capsys.readouterr().out
    assert "web/e2e/a.spec.ts:4 'demo' attempt 3/10: failed" in log
    assert "| offline\n| ::error::detail" in log
    assert "[10/10]" in log
    assert "noisy success" not in log
    assert "failed: 1" in summary.read_text()
    assert "offline" not in summary.read_text()


def test_cost_order_preserves_manifest_and_rejects_bad_attempts() -> None:
    seen: list[CollectedTest] = []

    class Recorder:
        def run(self, test: CollectedTest, attempt: int) -> AttemptResult:
            seen.append(test)
            status = AttemptStatus.FAILED if attempt == 7 else AttemptStatus.PASSED
            return AttemptResult(attempt, status, 0.1)

    fast = CollectedTest(RunnerStack.PYTEST, Lane.FAST, "a.py", 1, "a", "a")
    medium = CollectedTest(RunnerStack.PYTEST, Lane.MEDIUM, "b.py", 2, "b", "b")
    first, second = repeat_tests((fast, medium), {RunnerStack.PYTEST: Recorder()})
    assert seen == [medium] * 10 + [fast] * 10
    assert first.test == fast
    assert second.test == medium
    assert first.unstable
    assert type(first)(fast, first.attempts[:6]).unstable
    assert type(first)(fast, first.attempts[:1] * 10).unstable


def test_vitest_requires_exact_evidence(tmp_path: Path) -> None:
    report = tmp_path / "result.json"
    source = tmp_path / "a.test.ts"
    pattern = r"^group\ >\ 雪\ \[x\]$"
    assert not vitest_attempt.matched(report, source, pattern)
    report.write_text("{")
    assert not vitest_attempt.matched(report, source, pattern)
    case = {"ancestorTitles": ["group"], "title": "雪 [x]", "status": "passed"}
    for count in (0, 1, 2):
        suite = {"name": str(source), "assertionResults": [case] * count}
        report.write_text(
            json.dumps({"success": True, "numPassedTests": 1, "testResults": [suite]})
        )
        assert vitest_attempt.matched(report, source, pattern) == (count == 1)
        assert not vitest_attempt.matched(report, source, "^wrong$")
        assert not vitest_attempt.matched(report, report, pattern)
