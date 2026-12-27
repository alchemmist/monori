# Copyright (c) 2026
"""Serialized watchdog for the protected main branch. One dedicated issue is the journal."""

import json
import os
import re
import subprocess
import urllib.request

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


def decision(trains, releases, head, live):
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
        return "wait", None
    if train and train["head_sha"] == head and train["conclusion"] in FAILED:
        return "failure", train
    return "dispatch", None


def save(state):
    api("issues/" + str(int(os.environ["JOURNAL"])), "PATCH", body=json.dumps(state))


def event(state, phase):
    payload = dict(state, phase=phase)
    request = urllib.request.Request(
        os.environ["WATCH_URL"],
        json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "X-Release-Key": os.environ["WATCH_KEY"]},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        if json.load(response).get("accepted") is not True:
            raise RuntimeError("Unconfirmed webhook; inspect before retry")


def incident(state):
    if state["phase"] == "pending":
        state["phase"] = "sending"
        save(state)
        event(state, "fix")
        state["phase"] = "authoring"
        save(state)
    if state["phase"] == "sending":
        raise RuntimeError("Ambiguous delivery; inspect n8n and repair the journal")
    if state["phase"] == "authoring":
        branch = f"release-fix-{int(state['run'])}"
        prs = api("pulls?state=all&base=main&head=alchemmist:" + branch)
        if not prs:
            return
        [pr] = prs
        state.update(pr=pr["number"], phase="sending")
        save(state)
        event(state, "review" if pr["state"] == "open" else "link")
        state["phase"] = "reviewing"
        save(state)
    if state["phase"] != "reviewing":
        raise RuntimeError("Invalid incident phase")
    pr = api("pulls/" + str(int(state["pr"])))
    if pr["merged"] and pr["base"]["ref"] == "main":
        save({"resolved": state["run"]})
    elif pr["state"] == "closed":
        raise RuntimeError("Repair closed unmerged; operator intervention required")


def journal():
    issue = api("issues/" + str(int(os.environ["JOURNAL"])))
    if issue["title"] != "Release watchdog journal" or issue["state"] != "open":
        raise RuntimeError("Invalid journal")
    state = json.loads(issue["body"])
    return state


def main():
    integrated = os.environ.get("RELEASE_WATCH") == "true"
    state = journal() if integrated else {}
    if "run" in state:
        return incident(state)
    trains, releases = runs(TRAIN), runs(RELEASE)
    head = api("commits/main")["sha"]
    deployment = api("deployments?environment=production&task=monori-rollout&per_page=1")[0]
    action, run = decision(trains, releases, head, deployment["sha"])
    print(f"Candidate {head}: {action}; integrated repair: {integrated}", flush=True)
    if action == "inspect" and integrated:
        jobs = api(f"actions/runs/{run['id']}/jobs?per_page=100")["jobs"]
        if any(j["conclusion"] in FAILED for j in jobs):
            action = "failure"
    if action == "failure" and not integrated:
        print(f"::warning::Release held after failed run {run['id']}; repair integration offline")
        return
    if action == "failure" and run["id"] != state.get("resolved"):
        return incident({"run": run["id"], "phase": "pending", "started": run["created_at"]})
    if action == "dispatch" or (action == "failure" and run["status"] == "completed"):
        statuses = api(f"deployments/{deployment['id']}/statuses?per_page=1")
        if (
            not statuses
            or statuses[0]["state"] != "success"
            or deployment["payload"]["mode"] == "rollback"
        ):
            raise RuntimeError("Production requires reconciliation")
        if not re.fullmatch("[a-f0-9]{40}", head):
            raise RuntimeError("Invalid main revision")
        api(f"actions/workflows/{TRAIN}/dispatches", "POST", ref="main")


if __name__ == "__main__":
    main()
