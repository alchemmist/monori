# Copyright (c) 2026
"""Fail closed on stale evidence, cancellation, timer drift or a replaced slot."""

import json
import os
import sys
import time
import urllib.error
from pathlib import Path

from candidate import main as verify_manifest
from candidate import render
from deployment import healthy
from observe_stage import collect
from compatibility import check_compatibility
from train import (
    API,
    DEPLOYMENTS,
    REPO,
    VALUES,
    api,
    current_deployment,
    gitops,
    leases,
    production,
    raw,
    require,
)

STAGE = Path("deploy/monori/stages/prestable.yaml")
TIMER = "production-soak"


def check_timer():
    path = f"repos/{REPO}/environments/{TIMER}"
    environment = api(path)
    rules = environment["protection_rules"]
    require(
        any(rule.get("wait_timer") == 60 and rule["type"] == "wait_timer" for rule in rules),
        "Missing 60 minute soak",
    )
    require(environment["can_admins_bypass"] is True, "Timer shortcut unavailable")
    policy = api(path + "/deployment-branch-policies")
    require(policy["total_count"] == 1, "Unexpected timer policy")
    [branch] = policy["branch_policies"]
    require(branch["type"] == "branch" and branch["name"] == "main", "Unsafe timer branch")


def check_run(release, *, committing=False):
    run = api(f"{API}/runs/{release['publisher']}")
    require(
        run["status"] == "in_progress" and run["conclusion"] is None, "Release no longer running"
    )
    require(
        str(run["run_attempt"]) == os.environ["GITHUB_RUN_ATTEMPT"] == release["attempt"]
        and release["attempt"] in {"1", "2", "3"},
        "Start a fresh candidate after cancellation",
    )
    require(
        run["event"] in ("workflow_dispatch", "issues", "repository_dispatch", "schedule")
        and run["head_sha"] == release["revision"]
        and str(run["id"]) == release["publisher"]
        and run["path"] == ".github/workflows/github-release.yml",
        "Unexpected workflow",
    )
    require(run["head_branch"] == "main", "Untrusted release branch")
    require(run["display_title"] == f"Release {run['head_sha']}", "Not a full release")
    lease = next(leases(), None)
    require(
        lease
        and lease["id"] == run["id"]
        and lease["run_attempt"] == run["run_attempt"]
        and lease["status"] == "in_progress"
        and lease["head_sha"] == run["head_sha"],
        "Lost release lease",
    )
    require(
        os.environ["APPROVED_PAIR"] == f"{release['base']}:{release['revision']}",
        "Missing predecessor compatibility approval",
    )
    check_compatibility(release)
    check_timer()
    record = current_deployment()
    require(record is not None, "Missing production observer")
    local = gitops(Path(VALUES).read_text())
    if committing:
        require(str(record["id"]) == os.environ["PRODUCTION_ID"], "Lost production slot")
        require(
            record["payload"]["run"] == release["publisher"]
            and record["sha"] == release["revision"],
            "Production run mismatch",
        )
        require(
            local == (release["revision"], release["images"]),
            "Prepared GitOps pins differ from the verified candidate",
        )
        sha, images = gitops(raw("alchemmist/homelab", VALUES, "main"))
    else:
        require(production() == release["base"], "Predecessor changed")
        sha, images = local
    require(
        sha == release["base"] and healthy(images),
        "Production is not healthy at the reviewed revision",
    )


def check_slot(release, deployment_id):
    [record] = api(f"{DEPLOYMENTS}?environment=prestable&task=monori-prestable&per_page=1")
    require(
        str(record["id"]) == deployment_id and record["sha"] == release["revision"],
        "Slot superseded",
    )
    require(record["creator"]["login"] == "github-actions[bot]", "Unexpected slot owner")
    require(record["payload"]["manifest"] == os.environ["MANIFEST_ID"], "Changed manifest")
    require(str(record["payload"]["runId"]) == release["publisher"], "Wrong slot run")
    [status] = api(f"{DEPLOYMENTS}/{deployment_id}/statuses?per_page=1")
    require(
        status["state"] == "success" and status["creator"]["login"] == "github-actions[bot]",
        "Slot stopped",
    )


def observe(release):
    return collect("prestable", release, STAGE.read_text())


def prepare_stage(release):
    """Use the same reviewed plan before migration and for the final atomic GitOps write."""
    require(STAGE.is_file() and not STAGE.is_symlink(), "Unexpected Prestable values path")
    values = STAGE.read_text()
    switches = [line for line in values.splitlines() if line.strip().startswith("internalOnly:")]
    require(
        switches in (["internalOnly: true"], ["internalOnly: false"]), "Invalid Prestable state"
    )
    result = render("prestable", values, release)
    if switches == ["internalOnly: true"]:
        evidence = check_compatibility(release)
        require(evidence.get("commission_prestable") is True, "Missing first activation approval")
        require(result != values, "Refusing to activate the parked image set")
        result = result.replace("\ninternalOnly: true\n", "\ninternalOnly: false\n", 1)
    require("\ninternalOnly: false\n" in result, "Prestable remains parked")
    return result


def confirm(release, *, committing):
    """Discard partial observations and recheck all guards after transient network failures."""
    for delay in (0, 3, 10):
        if delay:
            print(f"Retrying complete promotion observation in {delay}s", flush=True)
            time.sleep(delay)
        try:
            check_run(release, committing=committing)
            check_slot(release, os.environ["SLOT_ID"])
            require(
                observe(release)["generation"] == os.environ["SLOT_GENERATION"],
                "Prestable changed during soak",
            )
            return
        except urllib.error.HTTPError as error:
            if error.code not in (502, 503, 504) or delay == 10:
                raise
        except (TimeoutError, ConnectionError, urllib.error.URLError) as error:
            cause = getattr(error, "reason", error)
            if not isinstance(cause, (TimeoutError, ConnectionError)) or delay == 10:
                raise


def run(action, folder):
    verify_manifest("verify", folder)
    release = json.loads((folder / "release.json").read_bytes())
    if action in ("confirm", "commit"):
        confirm(release, committing=action == "commit")
        return
    check_run(release)
    if action == "prepare":
        STAGE.write_text(prepare_stage(release))
        return
    if action == "smoke":
        for _ in range(45):
            try:
                sample = observe(release)
            except (SystemExit, OSError, KeyError, ValueError):
                time.sleep(15)
                continue
            check_run(release)
            with open(os.environ["GITHUB_OUTPUT"], "a") as output:
                print(f"generation={sample['generation']}", file=output)
            return
        raise SystemExit("No verified Prestable rollout")
    raise SystemExit("Unknown soak command")


if __name__ == "__main__":
    run(sys.argv[1], Path(sys.argv[2]))
