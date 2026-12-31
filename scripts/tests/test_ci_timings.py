# Copyright (c) 2026
"""Exercise attempt-specific Actions interval accounting."""

import pytest

from scripts import ci_path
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


def test_last_finisher_of_reusable_matrix(monkeypatch: pytest.MonkeyPatch) -> None:
    """The later browser gates acceptance; parallel durations are not summed."""
    nested = ".github/workflows/stage.yml"
    definitions = {
        "root": {"dev": {"uses": "./" + nested}},
        nested: {"browser": {}, "accept": {"needs": "browser"}},
    }
    monkeypatch.setattr(ci_path, "workflow", lambda _, path: definitions[path])
    start = "2026-01-01T10:00:00Z"
    run = {
        "path": "root",
        "head_sha": "test",
        "created_at": start,
        "jobs": [
            {
                "runner_id": 1,
                "name": "dev / " + name,
                "started_at": f"2026-01-01T10:00:0{begin}Z",
                "completed_at": f"2026-01-01T10:00:0{end}Z",
            }
            for name, begin, end in [("browser (1)", 0, 4), ("browser (2)", 0, 6), ("accept", 7, 9)]
        ],
    }
    browser, accept = ci_path.trace(run, "dev / accept")
    assert browser["wall"] == 6
    assert accept["gap"] == 1
    assert accept["last_lead"] == 2
