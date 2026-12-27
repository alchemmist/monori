# Copyright (c) 2026
"""Correlate public revision and all serving workload identities without following redirects."""

import hashlib
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

from deployment import NoRedirect, REGISTRY, valid_set
from train import gitops, require

ROLES = {"monori": "front", "monori-back": "back", "monori-sync": "sync"}
ARGO = "https://argocd.socrat.alchemmist.xyz/api/v1/applications/"


def observation(stage, release, app, pods, public, values, sample):
    require(stage in ("dev", "prestable"), "No browser or stage observer on production")
    namespace = f"monori-{stage}"
    sha, images = valid_set(release["revision"], release["images"])
    require(public == (sha + "\n").encode(), "Public route is stale")
    require(gitops(values) == (sha, images), "Unexpected GitOps pins")
    require(app["metadata"]["name"] == namespace, "Wrong application")
    require(app["spec"]["destination"]["namespace"] == namespace, "Wrong destination")
    status = app["status"]
    require(status["sync"]["status"] == "Synced", "Stage is not synced")
    require(status["health"]["status"] == "Healthy", "Stage is not healthy")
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


def collect(stage, release, values):
    require(stage in ("dev", "prestable"), "Unsupported stage")
    namespace = f"monori-{stage}"
    client = urllib.request.build_opener(NoRedirect())

    def argo(suffix):
        request = urllib.request.Request(
            ARGO + namespace + suffix,
            headers={"Authorization": "Bearer " + os.environ["STAGE_ARGO_TOKEN"]},
        )
        with client.open(request, timeout=12) as result:
            return json.load(result)

    sample = time.time_ns() // 1_000_000
    app = argo("?project=default&refresh=normal")
    nodes = argo("/resource-tree?project=default")["nodes"]
    pods = []
    for node in nodes:
        if node["kind"] != "Pod" or node.get("namespace") != namespace:
            continue
        query = urllib.parse.urlencode(
            {
                "project": "default",
                "namespace": namespace,
                "resourceName": node["name"],
                "version": "v1",
                "kind": "Pod",
                "group": "",
            }
        )
        pods.append(json.loads(argo("/resource?" + query)["manifest"]))
    url = f"https://{stage}.monori.alchemmist.xyz/revision.txt?sample={sample}"
    with client.open(url, timeout=12) as response:
        public = response.read(64)
    return observation(stage, release, app, pods, public, values, sample)


if __name__ == "__main__":
    target, manifest = sys.argv[1:]
    require(target in ("dev", "prestable"), "Unsupported stage")
    pins = Path(f"deploy/monori/stages/{target}.yaml").read_text()
    print(json.dumps(collect(target, json.loads(Path(manifest).read_bytes()), pins)))
