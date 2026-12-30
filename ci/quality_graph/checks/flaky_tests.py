# Copyright (c) 2026
"""Execute the flaky-test manifest produced by Monori discovery."""

import os
import sys
from pathlib import Path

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


def execute_manifest(path: Path) -> tuple[RepetitionResult, ...]:
    """Run every discovered test through its native isolated adapter."""
    executor = SubprocessExecutor()
    runners = {
        RunnerStack.PYTEST: PytestRunner(executor),
        RunnerStack.VITEST: VitestRunner(executor),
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
                # Prefix runner output so it cannot be interpreted as workflow commands.
                for line in result.output.splitlines():
                    sys.stdout.write(f"| {line}\n")
            sys.stdout.flush()

    return repeat_tests(tests, runners, workers=workers, progress=progress)


if __name__ == "__main__":
    raise SystemExit(any(result.unstable for result in execute_manifest(Path(sys.argv[1]))))
