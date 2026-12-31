# Copyright (c) 2026
"""Export allowlisted Actions timing metadata, one JSON record per attempt."""

import json
import sys
from datetime import datetime
from shutil import which

import anyio


def api(path: str) -> list[dict]:
    """Keep page boundaries until jobs have been extracted."""
    gh = which("gh")
    if not gh:
        msg = "gh"
        raise FileNotFoundError(msg)
    return json.loads(
        anyio.run(
            anyio.run_process,
            [gh, "api", "--paginate", "--slurp", f"repos/alchemmist/monori/actions/{path}"],
        ).stdout
    )


def fields(data: dict, keys: str) -> dict:
    """Exclude event payloads, outputs and URLs."""
    return {key: data.get(key) for key in keys.split()}


def snapshot(run: dict, pages: list[dict]) -> dict:
    """Count only closed, allocated intervals; preserve incomplete jobs."""
    result = fields(
        run,
        "id run_attempt event path head_sha created_at run_started_at updated_at status conclusion",
    )
    jobs = []
    events = []
    seconds = peak = active = 0
    failures = []
    common = "name status conclusion started_at completed_at"
    for page in pages:
        for raw in page["jobs"]:
            if raw["run_attempt"] != run["run_attempt"]:
                msg = "Unexpected run attempt"
                raise ValueError(msg)
            job = fields(raw, common + " id runner_id labels created_at")
            job["steps"] = [fields(step, common + " number") for step in raw.get("steps") or []]
            jobs.append(job)
            if job["conclusion"] == "failure" and job["completed_at"]:
                failures.append(job["completed_at"])
            if job["runner_id"] and job["started_at"] and job["completed_at"]:
                start, end = map(datetime.fromisoformat, (job["started_at"], job["completed_at"]))
                if end > start:
                    events.extend([(start, 1), (end, -1)])
                    seconds += (end - start).total_seconds()
    for _, change in sorted(events):
        active += change
        peak = max(active, peak)
    return dict(
        result,
        jobs=jobs,
        runner_seconds=seconds,
        peak=peak,
        first_failed_job_end=min(failures, default=None),
    )


def collect(run_id: int) -> None:
    """Fetch every attempt, including superseded attempts."""
    path = f"runs/{run_id}"
    latest = api(path)[0]
    for number in range(1, latest["run_attempt"] + 1):
        prefix = f"{path}/attempts/{number}"
        run = latest if number == latest["run_attempt"] else api(prefix)[0]
        if run["run_attempt"] != number:
            msg = "Unexpected metadata attempt"
            raise ValueError(msg)
        sys.stdout.write(json.dumps(snapshot(run, api(f"{prefix}/jobs?per_page=100"))) + "\n")


if __name__ == "__main__":
    for value in sys.argv[1:]:
        collect(int(value))
