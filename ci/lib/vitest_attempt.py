# Copyright (c) 2026
"""Prevent Vitest's successful zero-match exit from satisfying a flaky attempt."""

import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import override

from monori.ci.lib.flaky_tests import ProcessResult, SubprocessExecutor


def matched(report: Path, source: Path, pattern: str) -> bool:
    """Verify the one actual pass, allowing unrelated skipped assertions."""
    try:
        data = json.loads(report.read_bytes())
        if data["success"] is not True or data["numPassedTests"] != 1:
            return False
        passed = [
            (Path(suite["name"]).resolve(), " > ".join([*case["ancestorTitles"], case["title"]]))
            for suite in data["testResults"]
            for case in suite["assertionResults"]
            if case["status"] == "passed"
        ]
        return (
            len(passed) == 1
            and passed[0][0] == source.resolve()
            and pattern == f"^{re.escape(passed[0][1])}$"
        )
    except (OSError, ValueError, TypeError, KeyError):
        return False


class VitestAttemptExecutor(SubprocessExecutor):
    """Use a fresh JSON reporter alongside normal failure diagnostics."""

    @override
    def run(self, command: tuple[str, ...], cwd: str, timeout_seconds: float) -> ProcessResult:
        """Only accept evidence produced by this invocation."""
        with TemporaryDirectory() as work:
            report = Path(work) / "result.json"
            args = (
                *command,
                "--reporter=default",
                "--reporter=json",
                f"--outputFile.json={report}",
            )
            result = super().run(args, cwd, timeout_seconds)
            if result.returncode == 0 and not matched(
                report, Path(cwd) / command[2], command[command.index("--testNamePattern") + 1]
            ):
                return ProcessResult(
                    2, "Expected one matching Vitest pass", result.duration_seconds
                )
            return result
