# Copyright (c) 2026
"""Read-only operator check of Production traffic targets, including non-Argo pods."""

import json
import subprocess
import sys
from pathlib import Path

from deployment import REGISTRY, valid_set
from train import require

SERVICES = {"monori": "front", "back": "back", "monori-sync": "sync"}


def audit(resources, images):
    pods = {
        item["metadata"]["uid"]: item
        for item in resources
        if item["kind"] == "Pod" and item["metadata"]["namespace"] == "monori"
    }
    targets = {role: set() for role in SERVICES.values()}
    for item in resources:
        if item["kind"] != "EndpointSlice" or item["metadata"]["namespace"] != "monori":
            continue
        service = item["metadata"]["labels"].get("kubernetes.io/service-name")
        if service not in SERVICES:
            continue
        role = SERVICES[service]
        for endpoint in item["endpoints"]:
            require(endpoint["conditions"].get("ready") is True, f"Unready {role} endpoint")
            ref = endpoint["targetRef"]
            require(ref["kind"] == "Pod" and ref["namespace"] == "monori", "Wrong target")
            pod = pods[ref["uid"]]
            require(not pod["metadata"].get("deletionTimestamp"), "Pod turnover")
            [container] = pod["status"]["containerStatuses"]
            require(container["name"] == role and container["ready"] is True, "Wrong container")
            digest = container["imageID"].removeprefix("docker-pullable://")
            require(digest == REGISTRY + images[role], f"Unexpected {role} digest")
            targets[role].add(ref["uid"])
    require(all(targets.values()), "Missing service endpoints")
    require(len(targets["sync"]) == 1, "Multiple sync targets")
    return {role: len(uids) for role, uids in targets.items()}


if __name__ == "__main__":
    release = json.loads(Path(sys.argv[1]).read_bytes())
    sha, expected = valid_set(release["sha"], release["payload"]["images"])
    data = subprocess.check_output(
        ["kubectl", "--context", "Socrat", "-n", "monori", "get", "pods,endpointslices", "-ojson"]
    )
    print(sha, audit(json.loads(data)["items"], expected))
