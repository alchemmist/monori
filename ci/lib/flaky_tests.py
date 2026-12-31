# Copyright (c) 2026
"""
Discover and repeatedly execute newly added product tests.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, override

import anyio

from monori.ci.lib.flaky_discovery import (
    CollectedTest,
    Lane,
    PytestDefinitionCollector,
    RunnerStack,
    added_test_lines,
    collected_test_from_json,
    collected_test_json,
    eligible_test_path,
    parse_playwright_collection,
    parse_pytest_collection,
    parse_vitest_collection,
    read_manifest,
    repository_path,
    select_added_tests,
    write_manifest,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping


__all__ = [
    "BASE_RE",
    "LANE_TIMEOUT_SECONDS",
    "MAX_ATTEMPT_OUTPUT",
    "REPETITIONS",
    "AttemptResult",
    "AttemptRunner",
    "AttemptStatus",
    "CollectedTest",
    "CommandAttemptRunner",
    "Lane",
    "PlaywrightRunner",
    "ProcessExecutor",
    "ProcessResult",
    "PytestDefinitionCollector",
    "PytestRunner",
    "RepetitionResult",
    "RunnerStack",
    "SubprocessExecutor",
    "VitestRunner",
    "added_test_lines",
    "collected_test_from_json",
    "collected_test_json",
    "discover_repository",
    "eligible_test_path",
    "main",
    "parse_playwright_collection",
    "parse_pytest_collection",
    "parse_vitest_collection",
    "patch_for_base",
    "read_manifest",
    "repeat_tests",
    "repository_path",
    "select_added_tests",
    "validated_base",
    "write_manifest",
]

BASE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_./-]*$")
REPETITIONS = 10
MAX_ATTEMPT_OUTPUT = 4_000


LANE_TIMEOUT_SECONDS = {Lane.FAST: 60.0, Lane.MEDIUM: 120.0, Lane.SLOW: 180.0}


class AttemptStatus(StrEnum):
    """
    Classify one isolated runner invocation.
    """

    PASSED = "passed"
    FAILED = "failed"
    TIMED_OUT = "timed out"
    RUNNER_ERROR = "runner error"


@dataclass(frozen=True)
class AttemptResult:
    """
    Record one isolated attempt of one canonical test case.
    """

    number: int
    status: AttemptStatus
    duration_seconds: float
    output: str = ""


@dataclass(frozen=True)
class RepetitionResult:
    """
    Group every repetition of one discovered test case.
    """

    test: CollectedTest
    attempts: tuple[AttemptResult, ...]

    @property
    def unstable(self) -> bool:
        """
        Return whether any attempt did not pass.
        """
        return len(self.attempts) != REPETITIONS or any(
            attempt.number != number or attempt.status is not AttemptStatus.PASSED
            for number, attempt in enumerate(self.attempts, 1)
        )


class AttemptRunner(Protocol):
    """
    Execute one canonical test case in an isolated process.
    """

    def run(self, test: CollectedTest, attempt: int) -> AttemptResult:
        """
        Return one typed attempt outcome.
        """
        ...


@dataclass(frozen=True)
class ProcessResult:
    """
    Capture one bounded child-process outcome.
    """

    returncode: int | None
    output: str
    duration_seconds: float
    timed_out: bool = False


class ProcessExecutor(Protocol):
    """
    Execute trusted argv for one runner adapter.
    """

    def run(self, command: tuple[str, ...], cwd: str, timeout_seconds: float) -> ProcessResult:
        """
        Return a bounded process outcome.
        """
        ...


class SubprocessExecutor:
    """
    Execute one attempt without shell expansion.
    """

    def run(self, command: tuple[str, ...], cwd: str, timeout_seconds: float) -> ProcessResult:
        """
        Run one command in a fresh subprocess.
        """
        return anyio.run(self._run, command, cwd, timeout_seconds)

    async def _run(
        self,
        command: tuple[str, ...],
        cwd: str,
        timeout_seconds: float,
    ) -> ProcessResult:
        started = time.monotonic()
        try:
            with anyio.fail_after(timeout_seconds):
                completed = await anyio.run_process(command, cwd=cwd, check=False)
        except TimeoutError:
            return ProcessResult(
                None,
                "Attempt timed out",
                time.monotonic() - started,
                timed_out=True,
            )
        if completed.returncode == 0 and "--list" in command and "--reporter=json" in command:
            output = completed.stdout.decode()
        else:
            output = (completed.stdout + completed.stderr).decode(errors="replace")
        return ProcessResult(
            completed.returncode,
            output if completed.returncode == 0 else output[-MAX_ATTEMPT_OUTPUT:],
            time.monotonic() - started,
        )


@dataclass(frozen=True)
class CommandAttemptRunner:
    """
    Map trusted runner commands into typed attempt outcomes.
    """

    executor: ProcessExecutor

    def command(self, test: CollectedTest) -> tuple[tuple[str, ...], str]:
        """
        Return runner argv and working directory for one case.
        """
        raise NotImplementedError

    def run(self, test: CollectedTest, attempt: int) -> AttemptResult:
        """
        Execute and classify one isolated attempt.
        """
        command, cwd = self.command(test)
        process = self.executor.run(command, cwd, LANE_TIMEOUT_SECONDS[test.lane])
        if process.timed_out:
            status = AttemptStatus.TIMED_OUT
        elif process.returncode == 0:
            status = AttemptStatus.PASSED
        elif process.returncode == 1:
            status = AttemptStatus.FAILED
        else:
            status = AttemptStatus.RUNNER_ERROR
        return AttemptResult(
            attempt, status, process.duration_seconds, process.output[-MAX_ATTEMPT_OUTPUT:]
        )


class PytestRunner(CommandAttemptRunner):
    """
    Select one pytest node ID.
    """

    @override
    def command(self, test: CollectedTest) -> tuple[tuple[str, ...], str]:
        """
        Build the isolated pytest command.
        """
        return (
            (
                "uv",
                "run",
                "--locked",
                "--group",
                "test",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "-p",
                "monori.ci.lib.single_case",
                test.runner_id,
            ),
            ".",
        )


class VitestRunner(CommandAttemptRunner):
    """
    Select one Vitest case by file and full expanded name.
    """

    @override
    def command(self, test: CollectedTest) -> tuple[tuple[str, ...], str]:
        """
        Build the isolated Vitest command with retries disabled.
        """
        return (
            (
                "./node_modules/.bin/vitest",
                "run",
                test.path.removeprefix("web/"),
                "--testNamePattern",
                f"^{re.escape(test.name)}$",
                "--retry=0",
                "--maxWorkers=1",
                "--no-file-parallelism",
            ),
            "web",
        )


class PlaywrightRunner(CommandAttemptRunner):
    """
    Select one Playwright case by definition line and expanded title.
    """

    @override
    def command(self, test: CollectedTest) -> tuple[tuple[str, ...], str]:
        """
        Build the isolated Playwright command with retries disabled.
        """
        title = test.name.rsplit(" > ", 1)[-1]
        return (
            (
                "./node_modules/.bin/playwright",
                "test",
                f"{test.path.removeprefix('web/')}:{test.line}",
                "--grep",
                f"{re.escape(title)}$",
                "--retries=0",
                "--workers=1",
                "--reporter=line",
            ),
            "web",
        )


def repeat_tests(
    tests: Iterable[CollectedTest],
    runners: Mapping[RunnerStack, AttemptRunner],
    *,
    workers: int = 1,
    progress: Callable[[CollectedTest, AttemptResult], None] | None = None,
) -> tuple[RepetitionResult, ...]:
    """
    Schedule individual attempts but return results in manifest and attempt order.

    Playwright cleans a shared output directory, so serialize its invocations.
    """
    with ThreadPoolExecutor(workers) as pool, ThreadPoolExecutor(1) as browser:
        manifest = tuple(tests)
        pending = []
        for index, test in sorted(
            enumerate(manifest), key=lambda item: -LANE_TIMEOUT_SECONDS[item[1].lane]
        ):
            executor = browser if test.stack is RunnerStack.PLAYWRIGHT else pool
            attempts = [
                executor.submit(runners[test.stack].run, test, number)
                for number in range(1, REPETITIONS + 1)
            ]
            pending.append((index, test, attempts))
        pending.sort(key=lambda item: item[0])
        if progress is not None:
            owners = {future: test for _, test, attempts in pending for future in attempts}
            for future in as_completed(owners):
                progress(owners[future], future.result())
        return tuple(
            RepetitionResult(test, tuple(attempt.result() for attempt in attempts))
            for _, test, attempts in pending
        )


def validated_base(value: str) -> str:
    """
    Return a safe Git base revision.
    """
    if not BASE_RE.fullmatch(value):
        message = f"Invalid base ref: {value}"
        raise ValueError(message)
    return value


def patch_for_base(base: str, executor: ProcessExecutor) -> str:
    """
    Read the pull-request patch through the shared process seam.
    """
    result = executor.run(
        (
            "git",
            "diff",
            "--unified=0",
            "--no-ext-diff",
            "--diff-filter=ACMR",
            f"{validated_base(base)}...HEAD",
            "--",
        ),
        ".",
        60,
    )
    if result.returncode != 0:
        message = f"Cannot read pull-request diff: {result.output}"
        raise RuntimeError(message)
    return result.output


def discover_repository(base: str, executor: ProcessExecutor) -> tuple[CollectedTest, ...]:
    """
    Collect native runner identities and select definitions added by the diff.
    """
    changed = added_test_lines(patch_for_base(base, executor))
    collected: list[CollectedTest] = []
    pytest_paths = sorted(path for path in changed if path.startswith("server/tests/"))
    if pytest_paths:
        result = executor.run(
            (
                "uv",
                "run",
                "--locked",
                "--group",
                "test",
                "pytest",
                "--collect-only",
                "-q",
                *pytest_paths,
            ),
            ".",
            120,
        )
        _require_collection("pytest", result)
        sources = {path: Path(path).read_text() for path in pytest_paths}
        collected.extend(parse_pytest_collection(result.output, sources))
    vitest_paths = sorted(path for path in changed if path.startswith("web/src/"))
    if vitest_paths:
        descriptor, collection_path = tempfile.mkstemp(
            prefix="vitest-collection-",
            suffix=".json",
        )
        os.close(descriptor)
        try:
            result = executor.run(
                (
                    "./node_modules/.bin/vitest",
                    "list",
                    *(path.removeprefix("web/") for path in vitest_paths),
                    "--json",
                    collection_path,
                    "--includeTaskLocation",
                ),
                "web",
                120,
            )
            _require_collection("Vitest", result)
            payload = Path(collection_path).read_text()
        finally:
            Path(collection_path).unlink()
        collected.extend(parse_vitest_collection(payload))
    playwright_paths = sorted(path for path in changed if path.startswith("web/e2e/"))
    if playwright_paths:
        result = executor.run(
            (
                "./node_modules/.bin/playwright",
                "test",
                *(path.removeprefix("web/") for path in playwright_paths),
                "--list",
                "--reporter=json",
                "--retries=0",
            ),
            "web",
            120,
        )
        _require_collection("Playwright", result)
        collected.extend(parse_playwright_collection(result.output))
    selected = select_added_tests(collected, changed)
    _validate_selectors(selected)
    return selected


def _require_collection(name: str, result: ProcessResult) -> None:
    if result.returncode != 0:
        message = f"{name} collection failed: {result.output}"
        raise RuntimeError(message)


def _validate_selectors(tests: Iterable[CollectedTest]) -> None:
    selectors: set[tuple[RunnerStack, str, int, str]] = set()
    for test in tests:
        selector = (test.stack, test.path, test.line, test.name)
        if selector in selectors:
            message = f"Ambiguous expanded test identity: {test.path}:{test.line} {test.name}"
            raise RuntimeError(message)
        selectors.add(selector)


def main() -> int:
    """
    Discover selected tests for the standalone Quality Graph action.
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--github-output", type=Path)
    args = parser.parse_args()
    tests = discover_repository(args.base, SubprocessExecutor())
    write_manifest(args.manifest, tests)
    if args.github_output is not None:
        with args.github_output.open("a") as output:
            output.write(
                f"has_slow={'true' if any(test.lane is Lane.SLOW for test in tests) else 'false'}\n"
            )
            output.write(f"test_count={len(tests)}\n")
    sys.stdout.write(f"Discovered {len(tests)} newly added test cases\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
