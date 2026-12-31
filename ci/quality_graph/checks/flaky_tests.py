# Copyright (c) 2026
"""Execute the flaky-test manifest produced by Monori discovery."""

import os
import sys
from collections import Counter
from html import escape
from pathlib import Path
from statistics import median, quantiles

from monori.ci.lib.flaky_tests import (
    REPETITIONS,
    AttemptResult,
    AttemptStatus,
    CollectedTest,
    PlaywrightRunner,
    PytestRunner,
    RepetitionResult,
    RunnerStack,
    SubprocessExecutor,
    VitestRunner,
    read_manifest,
    repeat_tests,
)
from monori.ci.lib.vitest_attempt import VitestAttemptExecutor

MIN_TAIL_SAMPLE = 30


def write_summary(results: tuple[RepetitionResult, ...], path: Path) -> None:
    """Report subprocess elapsed seconds, not parallel wall time."""
    groups: dict[str, list[float]] = {}
    counts: Counter[str] = Counter()
    attempts = []
    with path.open("a") as out:
        out.write("### Flaky subprocess durations\n\n")
        for result in results:
            test = result.test
            key = f"{test.stack.value}/{test.lane.value}"
            for attempt in result.attempts:
                groups.setdefault(key, []).append(attempt.duration_seconds)
                counts[attempt.status.value] += 1
                attempts.append((attempt.duration_seconds, test.runner_id, attempt.number))
        for key, times in sorted(groups.items()):
            tail = (
                f", p90 {quantiles(times, n=10, method='inclusive')[8]:.2f}s"
                if len(times) >= MIN_TAIL_SAMPLE
                else ""
            )
            out.write(f"- {key}: n={len(times)}, median {median(times):.2f}s{tail}\n")
        for status, count in sorted(counts.items()):
            out.write(f"- {status}: {count}\n")
        out.write("\nSlowest attempts:<pre>")
        for seconds, name, number in sorted(attempts, reverse=True)[:20]:
            out.write(f"{seconds:.2f}s #{number} {escape(ascii(name)[:300])}\n")
        out.write("</pre>\n")


def execute_manifest(path: Path) -> tuple[RepetitionResult, ...]:
    """Run every discovered test through its native isolated adapter."""
    executor = SubprocessExecutor()
    runners = {
        RunnerStack.PYTEST: PytestRunner(executor),
        RunnerStack.VITEST: VitestRunner(VitestAttemptExecutor()),
        RunnerStack.PLAYWRIGHT: PlaywrightRunner(executor),
    }
    workers = min(4, os.cpu_count() or 1)
    tests = read_manifest(path)
    total = len(tests) * REPETITIONS
    completed = 0

    def progress(test: CollectedTest, result: AttemptResult) -> None:
        nonlocal completed
        completed += 1
        failed = result.status is not AttemptStatus.PASSED
        if failed or completed % 10 == 0 or completed == 1:
            sys.stdout.write(
                f"[{completed}/{total}] {test.path}:{test.line} {test.name!r} "
                f"attempt {result.number}/{REPETITIONS}: {result.status.value} "
                f"({result.duration_seconds:.2f}s)\n"
            )
            if failed:
                for line in result.output.splitlines():
                    sys.stdout.write(f"| {line}\n")
            sys.stdout.flush()

    results = repeat_tests(tests, runners, workers=workers, progress=progress)
    if summary := os.getenv("GITHUB_STEP_SUMMARY"):
        write_summary(results, Path(summary))
    return results


if __name__ == "__main__":
    raise SystemExit(any(result.unstable for result in execute_manifest(Path(sys.argv[1]))))
