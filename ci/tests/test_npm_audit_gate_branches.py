# Copyright (c) 2026
"""
Exercise npm audit gate branches the plain exit-code matrix leaves unprobed.

The shared matrix in ``test_cli_gates`` only asserts the integer returned by
``npm_audit_gate.main``. Several branches return that integer no matter how
their diagnostics are rendered, so they survive mutation until a test reads the
guard truth-table or the logged messages directly. These cases close those
gaps so the gate's failure reporting cannot silently regress.
"""

from __future__ import annotations

import io
import sys
from typing import TYPE_CHECKING

from monori.ci.lib import npm_audit_gate

if TYPE_CHECKING:
    import pytest


def _run(payload: str) -> int:
    """Feed ``payload`` to the gate's stdin and return its exit code."""
    previous = sys.stdin
    sys.stdin = io.StringIO(payload)
    try:
        return int(npm_audit_gate.main())
    finally:
        sys.stdin = previous


def test_error_branch_reports_code_and_summary(caplog: pytest.LogCaptureFixture) -> None:
    """Log the audit error code and summary when npm audit did not run."""
    caplog.set_level("INFO")
    assert _run('{"error": {"code": "EAUDIT", "summary": "registry offline"}}') == 1
    assert caplog.records[-1].getMessage() == (
        "npm-audit-gate [FAIL]: npm audit did not run — EAUDIT: registry offline"
    )


def test_error_defaults_when_payload_error_is_empty(caplog: pytest.LogCaptureFixture) -> None:
    """Fall back to the audit error dataclass defaults when fields are absent."""
    caplog.set_level("INFO")
    assert _run('{"error": {}}') == 1
    assert caplog.records[-1].getMessage() == (
        "npm-audit-gate [FAIL]: npm audit did not run — unknown: "
    )


def test_guard_fails_when_neither_error_nor_vulnerabilities(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Treat a payload with no error and no vulnerabilities as a failed run."""
    caplog.set_level("INFO")
    assert _run('{"error": null, "vulnerabilities": null}') == 1
    assert caplog.records[-1].getMessage() == (
        "npm-audit-gate [FAIL]: npm audit did not run — unknown: missing vulnerabilities"
    )


def test_allow_list_does_not_skip_later_blocking_advisory(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Keep scanning after an allow-listed advisory so later blockers fail."""
    caplog.set_level("INFO")
    payload = (
        '{"vulnerabilities": {"pkg": {"via": ['
        '"transitive", '
        '{"severity": "high", "url": "https://github.com/advisories/'
        'GHSA-qwww-vcr4-c8h2", "title": "allowed"}, '
        '{"severity": "critical", "url": "https://github.com/advisories/'
        'GHSA-keepme", "title": "must block"}]}}}'
    )
    assert _run(payload) == 1
    assert (
        "npm-audit-gate: allowing GHSA-qwww-vcr4-c8h2 (pkg) — "
        "react-router RSC-only; N/A to our SPA, no fix released"
    ) in caplog.messages
    assert "must block" in caplog.text


def test_low_severity_does_not_stop_scan_before_blocker(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Skip a non-blocking advisory without ending the scan early."""
    caplog.set_level("INFO")
    payload = (
        '{"vulnerabilities": {"pkg": {"via": ['
        '{"severity": "low", "url": "https://github.com/advisories/'
        'GHSA-harmless", "title": "low one"}, '
        '{"severity": "high", "url": "https://github.com/advisories/'
        'GHSA-blockme", "title": "high one"}]}}}'
    )
    assert _run(payload) == 1
    assert "high one" in caplog.text


def test_blocking_line_reports_severity_name_title_and_url(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Render each blocking advisory line with its severity, package and title."""
    caplog.set_level("INFO")
    payload = (
        '{"vulnerabilities": {"left-pad": {"via": ['
        '{"severity": "critical", "url": "https://github.com/advisories/'
        'GHSA-abc123", "title": "Prototype pollution"}]}}}'
    )
    assert _run(payload) == 1
    assert "npm-audit-gate [FAIL]: blocking advisories:" in caplog.messages
    assert "  critical: left-pad — Prototype pollution" in caplog.text
    assert "GHSA-abc123" in caplog.text


def test_blocking_advisories_are_rendered_in_sorted_order(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """
    Emit distinct blocking advisories sorted, not in first-seen append order.

    The gate collects blocking lines while walking packages and their ``via``
    entries, then reports ``sorted(set(blocking))``. Appending the heavier
    package second would, without the sort, list it second; pinning the
    lexicographic order kills a mutant that drops the sort.
    """
    caplog.set_level("INFO")
    payload = (
        '{"vulnerabilities": {'
        '"zpkg": {"via": [{"severity": "high", "url": '
        '"https://github.com/advisories/GHSA-zzz", "title": "zebra"}]}, '
        '"apkg": {"via": [{"severity": "high", "url": '
        '"https://github.com/advisories/GHSA-aaa", "title": "alpha"}]}}}'
    )
    assert _run(payload) == 1
    lines = [m for m in caplog.messages if m.startswith("  ")]
    assert lines == [
        "  high: apkg — alpha (https://github.com/advisories/GHSA-aaa)",
        "  high: zpkg — zebra (https://github.com/advisories/GHSA-zzz)",
    ]


def test_duplicate_blocking_advisory_is_deduplicated(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """
    Collapse identical blocking advisories into one reported line.

    Two ``via`` entries that render the exact same blocking line must surface a
    single report line; this pins the ``set`` de-duplication so a mutant that
    reports the raw list cannot pass.
    """
    caplog.set_level("INFO")
    payload = (
        '{"vulnerabilities": {"pkg": {"via": ['
        '{"severity": "high", "url": "https://github.com/advisories/'
        'GHSA-dup", "title": "same"}, '
        '{"severity": "high", "url": "https://github.com/advisories/'
        'GHSA-dup", "title": "same"}]}}}'
    )
    assert _run(payload) == 1
    lines = [m for m in caplog.messages if m.startswith("  ")]
    assert lines == ["  high: pkg — same (https://github.com/advisories/GHSA-dup)"]
