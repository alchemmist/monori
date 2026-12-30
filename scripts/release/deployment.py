# Copyright (c) 2026
"""Record immutable production image sets, not workflow_run's moving branch tip."""

import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from train import (
    DEPLOYMENTS,
    REPO,
    VALUES,
    api,
    current_deployment,
    gitops,
    raw,
    require,
    production,
    leases,
)

APP = "https://monori.alchemmist.xyz/"
ARGO = "https://argocd.socrat.alchemmist.xyz/api/v1/applications/monori?project=default"
REGISTRY = "harbor.socrat.alchemmist.xyz/monori/monori@"
SCHEMA_REQUEST = Path("charts/monori/files/release-schema.json")


def valid_set(sha, images):
    require(re.fullmatch(r"[0-9a-f]{40}", sha), "Invalid source SHA")
    require(set(images) == {"front", "back", "sync"}, "Missing component")
    require(all(re.fullmatch(r"sha256:[0-9a-f]{64}", d) for d in images.values()), "Invalid digest")
    return sha, images


def synced(app, images):
    status = app["status"]
    deployments = {
        r["name"]
        for r in status.get("resources", [])
        if r["kind"] == "Deployment"
        and r.get("namespace") == "monori"
        and r.get("status") == "Synced"
    }
    return (
        app["metadata"]["name"] == "monori"
        and app["spec"]["project"] == "default"
        and status.get("sync", {}).get("status") == "Synced"
        and status.get("health", {}).get("status") == "Healthy"
        and deployments == {"monori", "monori-back", "monori-sync"}
        and set(status.get("summary", {}).get("images", []))
        == {REGISTRY + d for d in images.values()}
    )


def serving_images(tree, summary):
    """Exclude retained PreSync pods, never stale or unhealthy serving pods."""
    live = set()
    hooks = set()
    for node in tree["nodes"]:
        if node["kind"] != "Pod":
            continue
        parents = node.get("parentRefs", [])
        if node.get("namespace") != "monori" or len(parents) != 1:
            return set()
        parent = parents[0]
        if parent["kind"] == "Job" and parent["name"] in {
            "monori-schema", "monori-sync-image-cache"
        }:
            hooks.update(node.get("images", []))
            continue
        if (
            parent["kind"] != "ReplicaSet"
            or node.get("health", {}).get("status") != "Healthy"
            or not node.get("images")
        ):
            return set()
        live.update(node["images"])
    return live if live | hooks == set(summary) else set()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def healthy(images):
    token = os.environ.get("ARGOCD_MONORI_TOKEN")
    require(token, "Missing read-only Argo CD token")
    client = urllib.request.build_opener(NoRedirect())
    request = urllib.request.Request(ARGO, headers={"Authorization": f"Bearer {token}"})
    with client.open(request, timeout=12) as response:
        app = json.load(response)
        status = app["status"]
        summary = status.get("summary", {}).get("images", [])
        expected = {REGISTRY + digest for digest in images.values()}
        if status.get("sync", {}).get("status") == "Synced" and expected < set(summary):
            tree_url = ARGO.replace("?project=", "/resource-tree?project=")
            tree_request = urllib.request.Request(tree_url, headers=request.headers)
            with client.open(tree_request, timeout=12) as tree_response:
                live = serving_images(json.load(tree_response), summary)
            if live == expected:
                app = {**app, "status": {**status, "summary": {"images": sorted(live)}}}
        if not synced(app, images):
            operation = status.get("operationState") or {}
            live = set(status.get("summary", {}).get("images", []))
            missing = [role for role, digest in images.items() if REGISTRY + digest not in live]
            hooks = [
                item.get("name")
                for item in (operation.get("syncResult") or {}).get("resources", [])
                if item.get("hookType") and item.get("hookPhase") in ("Running", "Pending")
            ]
            print(
                "Waiting for Argo CD:",
                json.dumps(
                    {
                        "sync": status.get("sync", {}).get("status"),
                        "health": status.get("health", {}).get("status"),
                        "phase": operation.get("phase"),
                        "hooks": hooks,
                        "missing_images": missing,
                    }
                ),
                flush=True,
            )
            return False
    with client.open(APP, timeout=12) as response:
        ready = response.status == 200 and b"kernel-preload" in response.read(65536)
        if not ready:
            print("Waiting for public application readiness", flush=True)
        return ready


def public_revision(sha):
    client = urllib.request.build_opener(NoRedirect())
    url = f"{APP}revision.txt?sample={time.time_ns()}"
    with client.open(url, timeout=12) as response:
        return response.status == 200 and response.read(64) == (sha + "\n").encode()


def wait_for_rollout(sha, images, *, check_revision=False):
    deadline = time.monotonic() + 36 * 60
    while True:
        final_probe = time.monotonic() >= deadline
        try:
            if healthy(images) and (not check_revision or public_revision(sha)):
                require(
                    gitops(raw("alchemmist/homelab", VALUES, "main")) == (sha, images),
                    "GitOps changed",
                )
                return
        except urllib.error.HTTPError as error:
            if error.code in (401, 403):
                raise
            print(f"Rollout probe HTTP {error.code}", flush=True)
        except (OSError, ValueError) as error:
            print(f"Rollout probe failed: {type(error).__name__}", flush=True)
        if final_probe:
            raise SystemExit("No matching healthy rollout within 36 minutes")
        time.sleep(min(10, max(0, deadline - time.monotonic())))


def post(path, body):
    output = subprocess.check_output(
        ["gh", "api", path, "--input", "-"], input=json.dumps(body).encode()
    )
    return json.loads(output)


def report(number, state):
    post(
        f"{DEPLOYMENTS}/{number}/statuses",
        {
            "state": state,
            "environment_url": APP,
            "log_url": f"https://github.com/{REPO}/actions/runs/{os.environ['GITHUB_RUN_ID']}",
            "auto_inactive": state == "success",
            "description": "Argo CD synced, healthy and serving Monori"
            if state == "success"
            else "Monori rollout: " + state,
        },
    )


def rollback(number):
    require(number.isdecimal(), "Deployment ID required")
    record = api(f"{DEPLOYMENTS}/{number}")
    require(
        record["task"] == "monori-rollout"
        and record["environment"] == "production"
        and record["creator"]["login"] == "github-actions[bot]",
        "Not a trusted production rollout",
    )
    statuses = api(f"{DEPLOYMENTS}/{number}/statuses?per_page=100")
    require(
        any(
            s["state"] == "success" and s["creator"]["login"] == "github-actions[bot]"
            for s in statuses
        ),
        "Deployment was never confirmed",
    )
    return valid_set(record["sha"], record["payload"]["images"])


def promote(base, sha, images):
    env = dict(os.environ, IMAGE_SET=json.dumps(images))
    env.pop("ARGOCD_MONORI_TOKEN", None)
    env.pop("GH_TOKEN", None)
    env.pop("STAGE_ARGO_TOKEN", None)
    for _ in range(3):
        subprocess.run(["git", "fetch", "origin", "main"], check=True)
        subprocess.run(["git", "reset", "--hard", "FETCH_HEAD"], check=True)
        current = gitops(Path(VALUES).read_text())
        if current == (sha, images):
            return
        require(current[0] == base, "Stale GitOps baseline")
        subprocess.run(
            ["python3", "../deploy/deploy.py", ".", "monori", "", sha], env=env, check=True
        )
        require(gitops(Path(VALUES).read_text()) == (sha, images), "Invalid rendered images")
        if SCHEMA_REQUEST.exists():
            subprocess.run(["git", "rm", "--", str(SCHEMA_REQUEST)], check=True)
        subprocess.run(["git", "add", VALUES, "charts/monori/values.yaml"], check=True)
        subprocess.run(
            [
                "git",
                "-c",
                "user.name=socrat-releaser",
                "-c",
                "user.email=41898282+socrat-releaser@users.noreply.github.com",
                "commit",
                "-m",
                f"deploy monori {sha}",
            ],
            check=True,
        )
        if os.environ.get("MONORI_STAGED") == "enabled":
            subprocess.run(
                [
                    "python3",
                    "../source/scripts/release/soak.py",
                    "commit",
                    os.environ["MANIFEST_DIR"],
                ],
                check=True,
            )
        if subprocess.run(["git", "push", "origin", "HEAD:main"]).returncode == 0:
            require(
                gitops(raw("alchemmist/homelab", VALUES, "main")) == (sha, images),
                "GitOps confirmation failed",
            )
            return
    raise SystemExit("GitOps push failed")


def run(mode):
    if mode == "release":
        require(os.environ.get("MONORI_STAGED") == "enabled", "Staged release required")
    current = gitops(raw("alchemmist/homelab", VALUES, "main"))
    latest = current_deployment()
    reviewed_lease = None
    if mode in ("release", "hotfix"):
        base = os.environ["BASE_SHA"]
        sha, images = valid_set(os.environ["SOURCE_SHA"], json.loads(Path(sys.argv[2]).read_text()))
        if mode == "hotfix":
            require(
                os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch",
                "Manual dispatch required",
            )
            require(latest and str(latest["id"]) == os.environ["PREVIOUS"], "Stale approval")
            require(current[0] == base, "Unexpected hotfix baseline")
        elif latest:
            require(latest["payload"]["mode"] != "hotfix", "Reconcile after merging the hotfix")
        require(current[0] == base or current == (sha, images), "Stale deployment base")
        require(latest is not None, "Missing production observer")
        fast = mode == "hotfix"
        require(
            fast or latest["payload"]["mode"] != "rollback", "Release train held after rollback"
        )
        if current != (sha, images):
            require(
                latest["sha"] == base and latest["payload"]["images"] == current[1],
                "Baseline changed",
            )
            require(production(allow_rollback=fast) == base, "Deployment superseded or paused")
            if not fast:
                require(healthy(current[1]), "Current Argo application is not healthy")
    else:
        base = os.environ["BASE_SHA"]
        require(current[0] == base, "Expected current GitOps SHA changed")
        if mode == "rollback":
            sha, images = rollback(os.environ["TARGET_ID"])
            require((sha, images) != current, "Already at target")
        else:
            require(mode == "reconcile", "Invalid mode")
            sha, images = current
            require(healthy(images), "Current GitOps revision is not healthy")
            previous = next(leases(), None)
            if (
                previous
                and previous["status"] == "completed"
                and previous["conclusion"] == "success"
            ):
                reviewed_lease = previous["id"]
    require(os.environ.get("ARGOCD_MONORI_TOKEN"), "No observer configured")
    deployment = post(
        DEPLOYMENTS,
        {
            "ref": sha,
            "task": "monori-rollout",
            "environment": "production",
            "production_environment": True,
            "auto_merge": False,
            "required_contexts": [],
            "description": f"Monori {mode} {sha[:12]}",
            "payload": {
                "images": images,
                "base": base,
                "mode": mode,
                "reviewed_lease": reviewed_lease,
                "run": os.environ["GITHUB_RUN_ID"],
            },
        },
    )
    number = deployment["id"]
    try:
        require(deployment["sha"] == sha, "Unexpected deployment SHA")
        report(number, "in_progress")
        if mode == "release":
            os.environ["PRODUCTION_ID"] = str(number)
        if mode != "reconcile":
            promote(base, sha, images)
        wait_for_rollout(sha, images, check_revision=mode == "release")
    except (Exception, SystemExit):
        report(number, "failure")
        if (
            mode == "hotfix"
            and current != (sha, images)
            and gitops(raw("alchemmist/homelab", VALUES, "main")) == (sha, images)
        ):
            require(current_deployment()["id"] == number, "Superseded; inspect production")
            previous_schema = raw(REPO, "server/postgres/revision", base).strip()
            candidate_schema = raw(REPO, "server/postgres/revision", sha).strip()
            require(
                re.fullmatch(r"[0-9]{4}", previous_schema) and previous_schema == candidate_schema,
                "Automatic rollback blocked: verify live schema and recover production manually",
            )
            os.environ.update(BASE_SHA=sha, TARGET_ID=os.environ["PREVIOUS"])
            run("rollback")
        raise
    report(number, "success")


if __name__ == "__main__":
    run(sys.argv[1])
