# Copyright (c) 2026
"""Read-only GitHub release train coordinator. Run admission under the shared job mutex."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = "alchemmist/monori"
DEPLOYMENTS = f"repos/{REPO}/deployments"
API = f"repos/{REPO}/actions"
TRAIN = ".github/workflows/github-release.yml"
VALUES = "deploy/monori/values.yaml"
ADVISORY = {"Visual regression (advisory)", "Frontend absolute budgets (advisory)"}


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def api(path):
    return json.loads(subprocess.check_output(["gh", "api", path]))


def raw(repository, path, sha):
    return subprocess.check_output(
        [
            "gh",
            "api",
            f"repos/{repository}/contents/{path}?ref={sha}",
            "-H",
            "Accept: application/vnd.github.raw+json",
        ],
        text=True,
    )


def gitops(text):
    block = re.search(r"^images:\n((?: +[^\n]*\n)+)", text, re.M)
    require(block, "Missing GitOps image set")
    entries = re.findall(
        r"^  (front|back|sync):\n    repository: harbor\.socrat\.alchemmist\.xyz/monori/monori\n"
        r'    tag: ["\']?([0-9a-f]{40})["\']?\n    digest: ["\']?(sha256:[0-9a-f]{64})["\']?$',
        block[1],
        re.M,
    )
    images = {name: digest for name, _, digest in entries}
    require(
        len(entries) == 3 and set(images) == {"front", "back", "sync"},
        "Incomplete GitOps image set",
    )
    require(len({sha for _, sha, _ in entries}) == 1, "Mixed GitOps revisions")
    return entries[0][1], images


def current_deployment():
    records = api(f"{DEPLOYMENTS}?environment=production&task=monori-rollout&per_page=1")
    if not records:
        return None
    record = records[0]
    require(
        record["task"] == "monori-rollout"
        and record["environment"] == "production"
        and record["creator"]["login"] == "github-actions[bot]",
        "Unexpected deployment source",
    )
    return record


def production(*, allow_rollback=False):
    desired = gitops(raw("alchemmist/homelab", VALUES, "main"))
    record = current_deployment()
    if record is None:
        return desired[0]
    [status] = api(f"{DEPLOYMENTS}/{record['id']}/statuses?per_page=1")
    require(
        status["creator"]["login"] == "github-actions[bot]" and status["state"] == "success",
        "Production rollout is not confirmed; reconcile before releasing",
    )
    require(
        (record["sha"], record["payload"]["images"]) == desired,
        "GitOps differs from confirmed production",
    )
    require(
        allow_rollback or record["payload"]["mode"] != "rollback",
        "Release train held after rollback; reconcile to resume",
    )
    return record["sha"]


def trusted(run):
    return (
        run["path"] == TRAIN
        and run["head_branch"] == "main"
        and run["head_repository"]["full_name"] == REPO
        and run["event"] in ("schedule", "issues", "repository_dispatch", "workflow_dispatch")
    )


def leases():
    """GitHub artifact IDs are not chronological across storage shards."""
    path = f"{API}/artifacts?name=monori-train-lease-v1&per_page=100"
    first = api(path)
    total = first["total_count"]
    items = list(first["artifacts"])
    for number in range(2, (total + 99) // 100 + 1):
        page = api(f"{path}&page={number}")
        require(page["total_count"] == total, "Release history changed during pagination")
        items.extend(page["artifacts"])
    require(len(items) == len({row["id"] for row in items}) == total, "Incomplete lease history")
    previous = previous_run = None
    for item in sorted(items, key=lambda x: x["created_at"], reverse=True):
        source = item["workflow_run"]
        if (
            source["head_branch"] != "main"
            or source["head_repository_id"] != source["repository_id"]
        ):
            continue
        run = api(f"{API}/runs/{source['id']}")
        if trusted(run):
            if previous is not None:
                require(previous["created_at"] != item["created_at"], "Ambiguous lease order")
                yield previous_run
            previous, previous_run = item, run
    if previous is not None:
        yield previous_run


def dev_only(run):
    return (
        run.get("event") == "workflow_dispatch"
        and run.get("display_title") == f"Dev only {run['head_sha']}"
    )


def reason(request, base, history, reviewed_lease=None, *, clock=False):
    head = request["head_sha"]
    retries = 0
    for run in history:
        if run["status"] != "completed":
            return "busy"
        if run["conclusion"] == "success":
            if dev_only(run):
                jobs = attempt_jobs(f"{API}/runs/{run['id']}", run["run_attempt"])
                results = {job["name"]: job["conclusion"] for job in jobs}
                require(
                    results.get("dev / accept") == "success"
                    and results.get("downstream") == "skipped"
                    and results.get("production-maintenance") == "skipped"
                    and not any(name.startswith("downstream / ") for name in results),
                    "Ambiguous Dev-only lease",
                )
                continue
            if run["head_sha"] != base and (not reviewed_lease or run["id"] != reviewed_lease):
                return "busy"
            break
        if run["head_sha"] != head or (request["trigger"] == "workflow_dispatch" and not clock):
            break
        if clock or run["conclusion"] not in ("timed_out", "startup_failure", "stale"):
            return "quality-failed"
        retries += 1
        if retries >= 3:
            return "retry-exhausted"
    return "unchanged" if head == base else "admitted"


def graph_base(deployed):
    """Use the tree-identical #913 merge after the December metadata rewrite."""
    if deployed != "98a80e3f04d27d0f47c8087377ed97d34176bda0":
        return deployed
    equivalent = "278beb5311bb3bef55cbd80d8b1a4d151e0cdea3"
    for commit in (deployed, equivalent):
        record = api(f"repos/{REPO}/git/commits/{commit}")
        require(
            record["sha"] == commit
            and record["tree"]["sha"] == "ec443e6bd0b28ecb21a5b26362326d8628edfa4a",
            "Unexpected production history boundary",
        )
    return equivalent


def resolve(request):
    busy = any(
        run["status"] != "completed"
        for run in api(f"{API}/workflows/hotfix.yml/runs?branch=main&per_page=100")["workflow_runs"]
    )
    base = gitops(raw("alchemmist/homelab", VALUES, "main"))[0] if busy else production()
    record = None if busy else current_deployment()
    reviewed = (
        record["payload"].get("reviewed_lease")
        if record and record["payload"]["mode"] == "reconcile"
        else None
    )
    result = (
        "busy"
        if busy
        else reason(request, base, leases(), reviewed, clock=bool(os.environ.get("MAIN_SHA")))
    )
    return {"request": request, "reason": result, "base_sha": graph_base(base), "deployed": base}


def verify(run, receipt, digest, artifact, base, *, current=False, attempt=1):
    require(
        trusted(run)
        and run["run_attempt"] == attempt
        and (
            (run["status"] == "in_progress" and run["conclusion"] is None)
            if current
            else run["conclusion"] == "success"
        ),
        "Untrusted run",
    )
    require(
        not artifact["expired"] and artifact["name"] == f"images-{run['id']}-1", "Invalid bundle"
    )
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", artifact["digest"]), "Missing digest")
    require(
        receipt
        == {
            "repository": REPO,
            "flow": "release",
            "trigger": run["event"],
            "base_ref": "refs/heads/main",
            "base_sha": graph_base(base),
            "head_sha": run["head_sha"],
            "graph_digest": digest,
            "run_id": str(run["id"]),
            "attempt": "1",
            "artifact": {k: artifact[k] for k in ("name", "id", "digest")},
        },
        "Candidate does not match the live GitOps baseline, graph or artifact",
    )


def recovery_run(run_id):
    require(re.fullmatch(r"[1-9][0-9]{0,18}", run_id), "Invalid recovery run ID")
    run = api(f"{API}/runs/{run_id}")
    require(
        trusted(run)
        and not dev_only(run)
        and str(run["id"]) == run_id
        and run["repository"]["full_name"] == REPO
        and run["run_attempt"] == 1
        and run["status"] == "completed"
        and run["conclusion"] == "success"
        and re.fullmatch("[0-9a-f]{40}", run["head_sha"]),
        "Recovery requires an original successful main train",
    )
    return run


def attempt_jobs(path, attempt):
    url = f"{path}/attempts/{attempt}/jobs?per_page=100"
    first = api(url)
    jobs = list(first["jobs"])
    total = first["total_count"]
    for number in range(2, (total + 99) // 100 + 1):
        page = api(f"{url}&page={number}")
        require(page["total_count"] == total, "Job graph changed during verification")
        jobs.extend(page["jobs"])
    require(len(jobs) == total, "Incomplete verification evidence")
    if total > 100:
        require(len({job["id"] for job in jobs}) == total, "Duplicate job evidence")
    return jobs


def require_failed_publish(jobs, *, clock=False):
    [publish] = [job for job in jobs if job["name"] == "publish"]
    require(publish["conclusion"] in ("failure", "timed_out"), "No failed publication")
    if clock:
        require(
            publish["conclusion"] == "failure"
            and any(
                step["name"] == "Transient registry failure" and step["conclusion"] == "failure"
                for step in publish.get("steps", [])
            ),
            "No confirmed transient registry failure",
        )
    for job in jobs:
        require(
            not job["name"].startswith(("dev / ", "downstream / ")), "Deployment already started"
        )
        if job["name"] in {"dev", "downstream", "production-maintenance"}:
            require(job["conclusion"] == "skipped", "Deployment already started")
        elif job["name"] != "publish" and job["name"] not in ADVISORY:
            require(job["conclusion"] == "success", "Unexpected failure before publication")


def claim(event, *, publishing=False):
    run = event["workflow_run"]
    require(trusted(run), "Unexpected source workflow")
    rid = run["id"]
    path = f"{API}/runs/{rid}"
    attempt = int(os.environ["GITHUB_RUN_ATTEMPT"]) if publishing else 1
    require(1 <= attempt <= 3 and run["run_attempt"] == attempt, "Invalid release attempt")
    jobs = attempt_jobs(path, 1)
    [verified] = [j for j in jobs if j["name"] == "qg-verified"]
    require(verified["conclusion"] == "success", "Incomplete graph")
    require(
        str(rid) == os.environ["GITHUB_RUN_ID"] and run["head_sha"] == os.environ["GITHUB_SHA"],
        "Wrong Release",
    )
    if attempt > 1:
        clock = bool(os.environ.get("MAIN_SHA"))
        require_failed_publish(jobs, clock=clock)
        for previous in range(2, attempt):
            require_failed_publish(attempt_jobs(path, previous), clock=clock)
        if clock:
            main = api(f"repos/{REPO}/branches/main")
            require(
                main["protected"] is True and main["commit"]["sha"] == run["head_sha"],
                "Protected main moved before the publication retry",
            )
    else:
        require(
            all(
                j["conclusion"] == "success"
                for j in jobs
                if j["name"] not in {"candidate", "production-maintenance"}
                and j["name"] not in ADVISORY
                and j["status"] == "completed"
            ),
            "Incomplete train",
        )
    live = next(leases(), None)
    require(live and live["id"] == rid and live["run_attempt"] == attempt, "Stale lease")
    subprocess.run(
        ["gh", "run", "download", str(rid), "-R", REPO, "-n", "qg-candidate-1"], check=True
    )
    receipt = json.loads(Path("candidate.json").read_text())
    manifest = json.loads(raw(REPO, ".quality-graph/manifest.json", run["head_sha"]))
    [artifact] = api(f"{path}/artifacts?name=images-{rid}-1")["artifacts"]
    base = production()
    verify(run, receipt, manifest["graphDigest"], artifact, base, current=True, attempt=attempt)
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print(
            f"train={rid}\nrevision={run['head_sha']}\n"
            f"base={base}\nartifact={artifact['id']}\ndigest={artifact['digest']}\nready=true",
            file=out,
        )


if __name__ == "__main__":
    if sys.argv[1] == "resolve":
        print(json.dumps(resolve(json.loads(Path("request.json").read_text()))))
    elif sys.argv[1] in ("claim", "publish"):
        claim(
            {"workflow_run": api(f"{API}/runs/{os.environ['GITHUB_RUN_ID']}")},
            publishing=sys.argv[1] == "publish",
        )
    elif sys.argv[1] == "check-production":
        require(production() == sys.argv[2], "Revision is not current production")
    elif sys.argv[1] == "check-base":
        require(gitops(Path(VALUES).read_text())[0] == sys.argv[2], "Stale deployment base")
    elif sys.argv[1] == "confirm":
        require(
            gitops(Path(VALUES).read_text()) == (sys.argv[2], json.loads(os.environ["IMAGE_SET"])),
            "GitOps confirmation failed",
        )
    else:
        raise SystemExit("Unknown train command")
