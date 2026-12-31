# Copyright (c) 2026
"""Exercise attempt-specific Actions interval accounting."""

import pytest

from scripts.ci_timings import snapshot


def test_attempt_pages() -> None:
    """Keep repeated steps, partial jobs and cancellations without inventing timestamps."""
    run = {"run_attempt": 2}
    job = dict(
        run,
        runner_id=9,
        started_at="2026-01-01T10:00:00Z",
        completed_at="2026-01-01T10:00:03Z",
        conclusion="cancelled",
        steps=[{"name": "same"}] * 2,
    )
    pages = [{"jobs": [job]}, {"jobs": [job, run]}]
    result = snapshot(run, pages)
    assert result["runner_seconds"] == 6
    assert result["peak"] == 2
    assert len(result["jobs"][0]["steps"]) == 2
    assert result["jobs"][2]["started_at"] is None
    with pytest.raises(ValueError, match="attempt"):
        snapshot({"run_attempt": 1}, pages)
