# Copyright (c) 2026
"""Correlate public revision and all serving workload identities without following redirects."""

import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

from deployment import NoRedirect, REGISTRY, valid_set
from train import gitops, require

ROLES = {"monori": "front", "monori-back": "back", "monori-sync": "sync"}
ARGO = "https://argocd.socrat.alchemmist.xyz/api/v1/applications/"


def verify_status(app):
    status = app["status"]
    require(status["sync"]["status"] == "Synced", "Stage is not synced")
    require(status["health"]["status"] == "Healthy", "Stage is not healthy")


def observation(stage, release, app, pods, public, values, sample):
    require(stage in ("dev", "prestable"), "No browser or stage observer on production")
    namespace = f"monori-{stage}"
    sha, images = valid_set(release["revision"], release["images"])
    require(public == (sha + "\n").encode(), "Public route is stale")
    require(gitops(values) == (sha, images), "Unexpected GitOps pins")
    require(app["metadata"]["name"] == namespace, "Wrong application")
    require(app["spec"]["destination"]["namespace"] == namespace, "Wrong destination")
    verify_status(app)
    identities = []
    observed = {}
    for pod in pods:
        meta = pod["metadata"]
        name = meta.get("labels", {}).get("app")
        if name not in ROLES:
            continue
        role = ROLES[name]
        require(
            meta["namespace"] == namespace and not meta.get("deletionTimestamp"), "Pod turnover"
        )
        require(
            any(
                c["type"] == "Ready" and c["status"] == "True" for c in pod["status"]["conditions"]
            ),
            "Pod unready",
        )
        [container] = pod["status"]["containerStatuses"]
        require(container["name"] == role and container["ready"] is True, "Wrong container")
        image = container["imageID"].removeprefix("docker-pullable://")
        require(image == REGISTRY + images[role], "Runtime digest mismatch")
        observed[role] = image.removeprefix(REGISTRY)
        identities.append((role, meta["uid"], container["containerID"]))
    require(observed == images, "Missing workload")
    require(sum(identity[0] == "sync" for identity in identities) == 1, "Duplicate sync replicas")
    version = json.dumps([app["metadata"]["uid"], sorted(identities)])
    return {
        "origin": f"https://{stage}.monori.alchemmist.xyz",
        "revision": sha,
        "generation": hashlib.sha256(version.encode()).hexdigest(),
        "sample": sample,
        "images": observed,
        "ready": True,
    }


def verify_source(stage, app, values):
    namespace = f"monori-{stage}"
    path = f"deploy/monori/stages/{stage}.yaml"
    source = app["spec"]["source"]
    require(
        source["repoURL"] == "https://github.com/alchemmist/homelab.git"
        and source["targetRevision"] == "main"
        and source["path"] == "charts/monori"
        and source["helm"]["releaseName"] == namespace
        and source["helm"]["valueFiles"] == ["../../" + path]
        and not set(source["helm"]) - {"releaseName", "valueFiles", "parameters"}
        and not source["helm"].get("parameters"),
        "Unexpected stage GitOps source or Helm overrides",
    )
    revision = app["status"]["sync"]["revision"]
    require(re.fullmatch(r"[a-f0-9]{40}", revision), "Invalid Argo GitOps revision")
    url = f"https://raw.githubusercontent.com/alchemmist/homelab/{revision}/{path}"
    with urllib.request.build_opener(NoRedirect()).open(url, timeout=12) as result:
        require(result.read(len(values.encode()) + 1) == values.encode(), "Stale Argo stage values")
    print(f"Verified {stage} GitOps revision {revision}", file=sys.stderr)


def verify_replicas(namespace, deployments, pods):
    require(len({p["metadata"]["uid"] for p in pods}) == len(pods), "Duplicate pod UID")
    counts = Counter(p["metadata"].get("labels", {}).get("app") for p in pods)
    require(set(deployments) == set(ROLES), "Incomplete stage deployments")
    for name, deployment in deployments.items():
        meta = deployment["metadata"]
        status = deployment["status"]
        desired = deployment["spec"]["replicas"]
        require(
            meta["name"] == name
            and meta["namespace"] == namespace
            and status["observedGeneration"] == meta["generation"]
            and desired > 0
            and counts[name] == desired
            and all(
                status.get(key) == desired
                for key in ("replicas", "updatedReplicas", "readyReplicas", "availableReplicas")
            ),
            f"Incomplete or changing replica set: {name}",
        )


def collect(stage, release, values):
    require(stage in ("dev", "prestable"), "Unsupported stage")
    namespace = f"monori-{stage}"
    client = urllib.request.build_opener(NoRedirect())

    def argo(suffix):
        request = urllib.request.Request(
            ARGO + namespace + suffix,
            headers={"Authorization": "Bearer " + os.environ["STAGE_ARGO_TOKEN"]},
        )
        with client.open(request, timeout=45 if "refresh=normal" in suffix else 12) as result:
            return json.load(result)

    sample = time.time_ns() // 1_000_000
    app = argo("?project=default&refresh=normal")
    verify_status(app)
    verify_source(stage, app, values)
    nodes = argo("/resource-tree?project=default")["nodes"]
    deployments = {}
    pods = []
    for node in nodes:
        kind = node["kind"]
        if kind not in ("Pod", "Deployment") or node.get("namespace") != namespace:
            continue
        query = urllib.parse.urlencode(
            {
                "project": "default",
                "namespace": namespace,
                "resourceName": node["name"],
                "version": "v1",
                "kind": kind,
                "group": "apps" if kind == "Deployment" else "",
            }
        )
        resource = json.loads(argo("/resource?" + query)["manifest"])
        require(resource["metadata"]["uid"] == node["uid"], "Argo resource replaced during sample")
        if kind == "Deployment":
            deployments[node["name"]] = resource
        else:
            pods.append(resource)
    verify_replicas(namespace, deployments, pods)
    url = f"https://{stage}.monori.alchemmist.xyz/revision.txt?sample={sample}"
    with client.open(url, timeout=12) as response:
        public = response.read(64)
    return observation(stage, release, app, pods, public, values, sample)


def verified_sample(target, release, pins):
    """Restart a read-only CLI sample, never a deployment or individual stale read."""
    for delay in (0, 3, 10):
        if delay:
            print(f"Retrying complete {target} sample in {delay}s", file=sys.stderr, flush=True)
            time.sleep(delay)
        try:
            return collect(target, release, pins)
        except urllib.error.HTTPError as error:
            if error.code not in (502, 503, 504) or delay == 10:
                raise
        except (TimeoutError, ConnectionError, urllib.error.URLError) as error:
            cause = getattr(error, "reason", error)
            if not isinstance(cause, (TimeoutError, ConnectionError)) or delay == 10:
                raise


if __name__ == "__main__":
    target, manifest = sys.argv[1:]
    require(target in ("dev", "prestable"), "Unsupported stage")
    pins = Path(f"deploy/monori/stages/{target}.yaml").read_text()
    print(json.dumps(verified_sample(target, json.loads(Path(manifest).read_bytes()), pins)))
