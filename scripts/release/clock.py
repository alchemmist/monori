# Copyright (c) 2026
"""Validate the n8n clock's narrow request without checking out the target run."""

import json
import os
import subprocess
from pathlib import Path


REPO = "alchemmist/monori"
API = f"repos/{REPO}/actions"
FAILED = {"failure", "timed_out", "startup_failure", "action_required", "stale"}


def get(path):
    return json.loads(subprocess.check_output(["gh", "api", f"{API}/{path}"]))


def target(request, run, jobs):
    if not (
        run["path"] == ".github/workflows/github-release.yml"
        and run["head_branch"] == "main"
        and run["head_repository"]["full_name"] == REPO
        and run["event"] in ("workflow_dispatch", "repository_dispatch")
        and run["id"] == request["run"]
        and run["run_attempt"] == request["attempt"]
        and run["head_sha"] == request["sha"]
    ):
        return None
    outcomes = {job["name"]: job["conclusion"] for job in jobs}
    failures = [
        job
        for job in jobs
        if job["conclusion"] in FAILED
        and job["name"]
        not in {"Visual regression (advisory)", "Frontend absolute budgets (advisory)"}
    ]
    if not failures or outcomes.get("Admission: admitted") != "success":
        return None
    if request["operation"] == "cancel":
        if (
            run["run_attempt"] == 1
            and run["status"] == "in_progress"
            and outcomes.get("qg-verified") != "success"
            and all(outcomes.get(name, "skipped") == "skipped" for name in ("candidate", "publish"))
        ):
            return f"runs/{run['id']}/cancel"
    elif (
        request["operation"] == "retry-publish"
        and run["status"] == "completed"
        and run["conclusion"] == "failure"
        and 1 <= run["run_attempt"] < 3
        and outcomes.get("qg-verified") == outcomes.get("candidate") == "success"
        and len(failures) == 1
        and failures[0]["name"] == "publish"
        and failures[0]["conclusion"] in {"failure", "timed_out"}
        and failures[0]["run_attempt"] == run["run_attempt"]
    ):
        return f"jobs/{failures[0]['id']}/rerun"
    return None


def main(request):
    rid = request["run"]
    if type(rid) is not int or rid <= 0:
        raise SystemExit("Invalid Release run")
    pages = json.loads(
        subprocess.check_output(
            [
                "gh",
                "api",
                "--paginate",
                "--slurp",
                f"{API}/runs/{rid}/jobs?per_page=100",
            ]
        )
    )
    jobs = [job for page in pages for job in page["jobs"]]
    if not pages or any(page["total_count"] != len(jobs) for page in pages):
        raise SystemExit("Incomplete jobs")
    latest = get("workflows/github-release.yml/runs?branch=main&per_page=1")["workflow_runs"]
    if latest and (path := target(request, latest[0], jobs)):
        subprocess.run(["gh", "api", "--method", "POST", f"{API}/{path}"], check=True)


if __name__ == "__main__":
    main(json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())["client_payload"])
