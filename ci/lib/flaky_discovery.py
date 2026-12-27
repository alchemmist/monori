# Copyright (c) 2026
"""Map native runner collections and added lines to stable, repeatable test cases."""

from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, override

from monori.ci.lib.findings import stable_finding_id

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from monori.common import JsonValue

HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


class RunnerStack(StrEnum):
    """
    Name a supported test runner.
    """

    PYTEST = "pytest"
    VITEST = "vitest"
    PLAYWRIGHT = "playwright"


class Lane(StrEnum):
    """
    Name the regular Quality Graph test lane owning a test.
    """

    FAST = "fast"
    MEDIUM = "medium"
    SLOW = "slow"


@dataclass(frozen=True)
class CollectedTest:
    """
    Describe one canonical test case reported by its native runner.
    """

    stack: RunnerStack
    lane: Lane
    path: str
    line: int
    runner_id: str
    name: str

    @property
    def finding_id(self) -> str:
        """
        Return a stable identity for approvals and sticky evidence.
        """
        return stable_finding_id(f"{self.stack}:{self.path}:{self.runner_id}")


def eligible_test_path(path: str) -> bool:
    """
    Return whether a repository path contains product tests in scope.
    """
    lowered = path.lower()
    return (
        (lowered.startswith("server/tests/") and lowered.endswith(".py"))
        or (lowered.startswith("web/src/") and lowered.endswith((".test.ts", ".test.tsx")))
        or (lowered.startswith("web/e2e/") and lowered.endswith((".spec.ts", ".spec.tsx")))
    )


def added_test_lines(patch: str) -> dict[str, frozenset[int]]:
    """
    Extract added destination lines for test files in scope.
    """
    path: str | None = None
    line_number: int | None = None
    result: dict[str, set[int]] = {}
    for line in patch.splitlines():
        if line.startswith("diff --git "):
            path = None
            line_number = None
            continue
        if line_number is None and line.startswith("+++ b/"):
            candidate = line[6:]
            path = candidate if eligible_test_path(candidate) else None
            if path is not None:
                result.setdefault(path, set())
            continue
        if match := HUNK_RE.match(line):
            line_number = int(match.group(1))
            continue
        if path is None or line_number is None or line.startswith("\\ No newline"):
            continue
        if line.startswith("+"):
            result[path].add(line_number)
            line_number += 1
        elif not line.startswith("-"):
            line_number += 1
    return {path: frozenset(lines) for path, lines in result.items() if lines}


def select_added_tests(
    collected: Iterable[CollectedTest],
    changed_lines: Mapping[str, frozenset[int]],
) -> tuple[CollectedTest, ...]:
    """
    Select native test cases whose source definition line was added.
    """
    selected = (
        test for test in collected if test.line in changed_lines.get(test.path, frozenset())
    )
    return tuple(
        sorted(selected, key=lambda test: (test.lane, test.path, test.line, test.runner_id))
    )


def repository_path(value: str) -> str:
    """
    Normalize an absolute collected path into a repository-relative path.
    """
    path = Path(value)
    parts = path.parts
    for root in ("server", "web"):
        if root in parts:
            return Path(*parts[parts.index(root) :]).as_posix()
    return path.as_posix().removeprefix("./")


class PytestDefinitionCollector(ast.NodeVisitor):
    """
    Index pytest function definitions by their node-id path.
    """

    def __init__(self) -> None:
        """
        Initialize an empty definition index.
        """
        self.classes: list[str] = []
        self.lines: dict[tuple[str, ...], int] = {}

    @override
    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        """
        Track nested test classes while visiting their methods.
        """
        self.classes.append(node.name)
        self.generic_visit(node)
        self.classes.pop()

    @override
    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        """
        Record pytest-compatible function and method definitions.
        """
        if node.name.startswith("test_"):
            self.lines[(*self.classes, node.name)] = node.lineno

    @override
    def generic_visit(self, node: ast.AST) -> None:
        """
        Record async tests through the generic visitor dispatch.
        """
        if isinstance(node, ast.AsyncFunctionDef) and node.name.startswith("test_"):
            self.lines[(*self.classes, node.name)] = node.lineno
        super().generic_visit(node)


def parse_pytest_collection(
    output: str,
    sources: Mapping[str, str],
) -> tuple[CollectedTest, ...]:
    """
    Convert pytest collection node IDs into canonical test cases.
    """
    definitions: dict[str, dict[tuple[str, ...], int]] = {}
    for path, source in sources.items():
        collector = PytestDefinitionCollector()
        collector.visit(ast.parse(source, filename=path))
        definitions[path] = collector.lines
    tests: list[CollectedTest] = []
    for raw in output.splitlines():
        node_id = raw.strip()
        if "::" not in node_id:
            continue
        path, *parts = node_id.split("::")
        function = parts[-1].split("[", 1)[0]
        definition = (*parts[:-1], function)
        line = definitions.get(path, {}).get(definition)
        if line is None:
            continue
        lane = Lane.MEDIUM if "/integration/" in path else Lane.FAST
        tests.append(
            CollectedTest(RunnerStack.PYTEST, lane, path, line, node_id, " > ".join(parts))
        )
    return tuple(tests)


def parse_vitest_collection(payload: str) -> tuple[CollectedTest, ...]:
    """
    Convert Vitest list JSON into canonical test cases.
    """
    raw_items = json.loads(payload)
    if not isinstance(raw_items, list):
        message = "Vitest collection must be a JSON array"
        raise TypeError(message)
    tests: list[CollectedTest] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        name = raw.get("name")
        file = raw.get("file")
        location = raw.get("location")
        if not isinstance(name, str) or not isinstance(file, str) or not isinstance(location, dict):
            continue
        line = location.get("line")
        if not isinstance(line, int):
            continue
        path = repository_path(file)
        lane = Lane.MEDIUM if path.endswith(".test.tsx") else Lane.FAST
        tests.append(CollectedTest(RunnerStack.VITEST, lane, path, line, name, name))
    return tuple(tests)


def parse_playwright_collection(payload: str) -> tuple[CollectedTest, ...]:
    """
    Convert Playwright list JSON into canonical end-to-end cases.
    """
    data = json.loads(payload)
    if not isinstance(data, dict) or not isinstance(data.get("suites"), list):
        message = "Playwright collection must contain suites"
        raise TypeError(message)
    tests: list[CollectedTest] = []
    for suite in data["suites"]:
        _append_playwright_suite(tests, suite, ())
    return tuple(tests)


def _append_playwright_suite(
    tests: list[CollectedTest],
    value: JsonValue,
    parents: tuple[str, ...],
) -> None:
    if not isinstance(value, dict):
        return
    title = value.get("title")
    current = parents
    if isinstance(title, str) and not title.endswith((".spec.ts", ".spec.tsx")):
        current = (*parents, title)
    specs = value.get("specs", [])
    if isinstance(specs, list):
        for spec in specs:
            if not isinstance(spec, dict):
                continue
            spec_title = spec.get("title")
            case_id = spec.get("id")
            file = spec.get("file")
            line = spec.get("line")
            if (
                not isinstance(spec_title, str)
                or not isinstance(case_id, str)
                or not isinstance(file, str)
                or not isinstance(line, int)
            ):
                continue
            path = f"web/e2e/{file.removeprefix('e2e/')}"
            name = " > ".join((*current, spec_title))
            tests.append(
                CollectedTest(RunnerStack.PLAYWRIGHT, Lane.SLOW, path, line, case_id, name)
            )
    suites = value.get("suites", [])
    if isinstance(suites, list):
        for suite in suites:
            _append_playwright_suite(tests, suite, current)


def collected_test_json(test: CollectedTest) -> dict[str, JsonValue]:
    """
    Serialize one selected case for the action phase boundary.
    """
    return {
        "stack": test.stack.value,
        "lane": test.lane.value,
        "path": test.path,
        "line": test.line,
        "runnerId": test.runner_id,
        "name": test.name,
    }


def collected_test_from_json(value: JsonValue) -> CollectedTest:
    """
    Deserialize one selected test manifest entry.
    """
    if not isinstance(value, dict):
        message = "Flaky-test manifest entry must be an object"
        raise TypeError(message)
    return CollectedTest(
        RunnerStack(str(value["stack"])),
        Lane(str(value["lane"])),
        str(value["path"]),
        int(str(value["line"])),
        str(value["runnerId"]),
        str(value["name"]),
    )


def write_manifest(path: Path, tests: Iterable[CollectedTest]) -> None:
    """
    Write selected cases in deterministic order.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps([collected_test_json(test) for test in tests], indent=2, sort_keys=True) + "\n"
    )


def read_manifest(path: Path) -> tuple[CollectedTest, ...]:
    """
    Read selected cases from the discovery phase.
    """
    value = json.loads(path.read_text())
    if not isinstance(value, list):
        message = "Flaky-test manifest must be an array"
        raise TypeError(message)
    return tuple(collected_test_from_json(item) for item in value)
