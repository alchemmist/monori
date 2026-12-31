# Copyright (c) 2026
"""Request a transaction in production via GitOps, without giving CI a database login."""

import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from candidate import main as verify_manifest
from deployment import ARGO, REGISTRY, SCHEMA_REQUEST, NoRedirect, synced, valid_set
from observe_stage import ARGO as STAGE_API
from soak import check_run, prepare_stage
from train import VALUES, current_deployment, gitops, require


def application(url, key):
    token = os.environ.get(key)
    require(token, f"Missing {key}")
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=15) as result:
        return json.load(result)


def confirmed(app, commit, digest, serving):
    status = app["status"]
    operation = status.get("operationState") or {}
    result = operation.get("syncResult") or {}
    if result.get("revision") != commit:
        return False
    require(operation.get("phase") not in ("Error", "Failed"), "Schema sync failed; inspect Argo")
    if operation.get("phase") != "Succeeded":
        return False
    hooks = [
        resource
        for resource in result["resources"]
        if resource.get("kind") == "Job"
        and resource.get("name") == "monori-schema"
        and resource.get("namespace") == "monori"
    ]
    require(
        len(hooks) == 1
        and hooks[0].get("hookPhase") == "Succeeded"
        and hooks[0].get("hookType") == "PreSync"
        and hooks[0].get("images") == [REGISTRY + digest],
        "No matching production schema hook receipt",
    )
    return synced(app, serving)


def submit(release):
    revision, images = valid_set(release["revision"], release["images"])
    require(re.fullmatch(r"[1-9][0-9]*", release["publisher"]), "Invalid publisher")
    require(re.fullmatch("[0-9a-f]{40}", release["base"]), "Invalid production SHA")
    require(not SCHEMA_REQUEST.is_symlink(), "Unsafe migration path")
    require(not SCHEMA_REQUEST.exists(), "Reconcile the existing schema request before retrying")
    check_run(release)
    request = dict(
        base=release["base"], candidate=revision, digest=images["back"], run=release["publisher"]
    )
    SCHEMA_REQUEST.write_text(json.dumps(request, sort_keys=True) + "\n")
    subprocess.run(["git", "add", "--", str(SCHEMA_REQUEST)], check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=monori-migrator",
            "-c",
            "user.email=41898282+github-actions[bot]@users.noreply.github.com",
            "commit",
            "-m",
            f"Migrate Monori before Prestable {revision}",
            "--",
            str(SCHEMA_REQUEST),
        ],
        check=True,
    )
    check_run(release)
    subprocess.run(["git", "push", "origin", "HEAD:main"], check=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()


def migrate(folder):
    verify_manifest("verify", folder)
    release = json.loads((folder / "release.json").read_bytes())
    check_run(release)
    record = current_deployment()
    require(
        record and record["payload"]["mode"] in ("release", "reconcile"),
        "Reconcile production before migration",
    )
    prepare_stage(release)
    stage = application(STAGE_API + "monori-prestable?project=default", "STAGE_ARGO_TOKEN")
    require(
        stage["metadata"]["name"] == "monori-prestable"
        and stage["spec"]["destination"]["namespace"] == "monori-prestable",
        "Prestable not enrolled",
    )
    _, serving = gitops(Path(VALUES).read_text())
    started = time.monotonic()
    commit = submit(release)
    print(f"Waiting for monori-schema at Homelab {commit}", flush=True)
    for _ in range(90):
        app = application(ARGO + "&refresh=normal", "ARGOCD_MONORI_TOKEN")
        if confirmed(app, commit, release["images"]["back"], serving):
            check_run(release)
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as out:
                print(
                    f"Verified production migration for {release['revision']} via Homelab {commit} "
                    f"after {time.monotonic() - started:.1f}s (hook receipt, not a row count).",
                    file=out,
                )
            return
        time.sleep(15)
    raise SystemExit("No matching migration receipt; inspect Argo and the schema before retrying")


if __name__ == "__main__":
    migrate(Path(sys.argv[1]))
