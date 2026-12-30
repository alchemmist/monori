# Copyright (c) 2026
"""Serialized watchdog for the protected main branch. One dedicated issue is the journal."""

import json
import os
import re
import subprocess

ROOT = "repos/alchemmist/monori/"
TRAIN = "quality-graph-train.yml"
RELEASE = "github-release.yml"
FAILED = {"failure", "timed_out", "startup_failure", "action_required", "stale"}


def api(path, method="GET", **body):
    out = subprocess.check_output(
        ["gh", "api", ROOT + path, "-X", method, *(["--input", "-"] if body else [])],
        input=json.dumps(body).encode() if body else b"",
    )
    return json.loads(out or b"null")


def runs(name):
    rows = api(f"actions/workflows/{name}/runs?branch=main&per_page=100")["workflow_runs"]
    return [r for r in rows if r["head_repository"]["full_name"] == "alchemmist/monori"]


def decision(trains, releases, head, live, enrolled=None, reviewed=None):
    for r in releases:
        if r["status"] != "completed" and r["event"] == "workflow_dispatch":
            return "maintenance", r
    for r in trains + releases:
        if r["status"] != "completed":
            return "inspect", r
    train = next((r for r in trains if r["conclusion"] not in {"cancelled", "skipped"}), None)
    release = next(
        (
            r
            for r in releases
            if r["event"] == "workflow_run" and r["conclusion"] not in {"cancelled", "skipped"}
        ),
        None,
    )
    if (
        release
        and release["conclusion"] in FAILED
        and (not train or release["created_at"] >= train["created_at"])
    ):
        return "failure", release
    if head == live:
        return "wait", None
    if train and train["conclusion"] == "success" and train["head_sha"] != live:
        if reviewed is not None and reviewed == train.get("id"):
            return "dispatch", None
        return "hold", train
    if train and train["conclusion"] in FAILED:
        if train["head_sha"] == head or (enrolled and train["created_at"] >= enrolled):
            return "failure", train
    return "dispatch", None


def save(state):
    api("issues/" + str(int(os.environ["JOURNAL"])), "PATCH", body=json.dumps(state))


def incident(state):
    """Only the Socrat consumer may acknowledge a queued delivery."""
    if state["phase"] in {"fix", "review", "link"}:
        return
    branch = f"release-fix-{int(state['run'])}"
    if state["phase"] == "authoring":
        prs = api("pulls?state=all&base=main&head=alchemmist:" + branch)
        if not prs:
            return
        [pr] = prs
        if pr["head"]["repo"]["full_name"] != "alchemmist/monori":
            raise RuntimeError("Wrong repair repository")
        save(dict(state, pr=pr["number"], phase="review" if pr["state"] == "open" else "link"))
        return
    if state["phase"] != "reviewing":
        raise RuntimeError("Invalid incident phase")
    pr = api("pulls/" + str(int(state["pr"])))
    if pr["merged"] and pr["base"]["ref"] == "main" and pr["head"]["ref"] == branch:
        save({"resolved": state["run"]})
    elif pr["state"] == "closed":
        raise RuntimeError("Repair closed unmerged; operator intervention required")


def failed_jobs(run):
    page = 1
    while True:
        result = api(f"actions/runs/{run['id']}/jobs?per_page=100&page={page}")
        if any(j["conclusion"] in FAILED for j in result["jobs"]):
            return True
        if page * 100 >= result["total_count"]:
            return False
        page += 1


def journal():
    issue = api("issues/" + str(int(os.environ["JOURNAL"])))
    if issue["title"] != "Release watchdog journal" or issue["state"] != "open":
        raise RuntimeError("Invalid journal")
    state = json.loads(issue["body"])
    return state, issue["created_at"]


def main():
    integrated = os.environ.get("RELEASE_WATCH") == "true"
    state, enrolled = journal() if integrated else ({}, None)
    if "run" in state:
        return incident(state)
    trains, releases = runs(TRAIN), runs(RELEASE)
    head = api("commits/main")["sha"]
    deployment = api("deployments?environment=production&task=monori-rollout&per_page=1")[0]
    payload = deployment.get("payload") or {}
    reviewed = None
    if (
        payload.get("mode") == "reconcile"
        and deployment["creator"]["login"] == "github-actions[bot]"
    ):
        reviewed = payload.get("reviewed_lease")
    action, run = decision(trains, releases, head, deployment["sha"], enrolled, reviewed)
    print(f"Candidate {head}: {action}; integrated repair: {integrated}", flush=True)
    if action == "maintenance":
        print(f"Manual Release run {run['id']} active; deferring automated repair and dispatch")
        return
    if action == "hold":
        message = (
            f"Verified train {run['id']} ({run['head_sha']}) has not reached production. "
            "Check Release delivery, Dev and Prestable enrollment before admitting another train. "
            "If the event was lost, recover-images restores immutable images only."
        )
        print(f"::warning::{message}")
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as out:
                print(message, file=out)
        return
    if action == "inspect" and integrated:
        if failed_jobs(run):
            action = "failure"
    if action == "failure" and not integrated:
        print(f"::warning::Release held after failed run {run['id']}; repair integration offline")
        return
    if action == "failure" and run["id"] != state.get("resolved"):
        return save({"run": run["id"], "phase": "fix", "started": run["created_at"]})
    if action == "dispatch" or (action == "failure" and run["status"] == "completed"):
        if any(item["status"] != "completed" for item in runs("hotfix.yml")):
            print("Production hotfix active; deferring train dispatch")
            return
        statuses = api(f"deployments/{deployment['id']}/statuses?per_page=1")
        if (
            not statuses
            or statuses[0]["state"] != "success"
            or deployment["payload"]["mode"] == "rollback"
        ):
            status = statuses[0]["state"] if statuses else "missing"
            raise RuntimeError(
                f"Production requires reconciliation: deployment {deployment['id']} "
                f"SHA {deployment['sha']} mode {payload.get('mode')} status {status}; "
                f"inspect Actions run {payload.get('run')} and live GitOps before recovery"
            )
        if not re.fullmatch("[a-f0-9]{40}", head):
            raise RuntimeError("Invalid main revision")
        api(f"actions/workflows/{TRAIN}/dispatches", "POST", ref="main")


if __name__ == "__main__":
    main()
