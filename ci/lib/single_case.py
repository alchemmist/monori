# Copyright (c) 2026
"""Require one actual call in each isolated flaky pytest process."""

import pytest

_CALLS: list[str] = []


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    """Exclude setup, teardown, skipped cases and expected failures."""
    if report.when == "call" and report.passed and not hasattr(report, "wasxfail"):
        _CALLS.append(report.nodeid)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Never promote an unsuccessful process or silently accept skipped tests."""
    if not exitstatus and (session.testscollected != 1 or session.config.args != _CALLS):
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
